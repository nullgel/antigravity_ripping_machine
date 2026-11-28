import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.api.schemas import (
    StorageDeleteFileRequest,
    StorageFileItem,
    StorageFolderInfo,
    StorageOverviewResponse,
    StoragePurgeFolderRequest,
)

logger = logging.getLogger("agrm.api.storage")

router = APIRouter(tags=["storage"])


def _api():
    from backend.api import main as api_main
    return api_main


def format_storage_bytes(size_bytes: int) -> str:
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(size_bytes) < 1024.0:
            return f"{size_bytes:.1f} {unit}" if unit in ['KB', 'MB', 'GB', 'TB'] else f"{size_bytes:.0f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} PB"


def scan_folder_contents(dir_path: Path, max_files: int = 150) -> tuple[int, int, list[dict]]:
    if not dir_path.exists():
        return 0, 0, []

    total_size = 0
    file_count = 0
    entries = []

    for root, _dirs, files in os.walk(dir_path):
        for f in files:
            file_count += 1
            full_path = Path(root) / f
            try:
                st = full_path.stat()
                total_size += st.st_size
                rel = full_path.relative_to(dir_path)
                mtime_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                entries.append({
                    "name": f,
                    "relative_path": str(rel),
                    "size_bytes": st.st_size,
                    "size_formatted": format_storage_bytes(st.st_size),
                    "modified_at": mtime_str,
                    "is_dir": False,
                    "mtime": st.st_mtime,
                })
            except Exception:
                pass

    entries.sort(key=lambda x: x["mtime"], reverse=True)
    return total_size, file_count, entries[:max_files]


PURGEABLE_STORAGE_DIRS = {
    "raw": ("Raw Optical Rips", lambda: _api().settings.staging_dir / "raw"),
    "transcoded": ("Transcoded Media", lambda: _api().settings.staging_dir / "transcoded"),
    "thumbnails": ("Preview Thumbnails", lambda: _api().settings.staging_dir / "thumbnails"),
    "frames": ("AI Frame Captures", lambda: _api().settings.staging_dir / "frames"),
}


@router.get("/api/storage/directories", response_model=StorageOverviewResponse)
async def get_storage_directories():
    api = _api()
    raw_dir = api.settings.staging_dir / "raw"
    transcoded_dir = api.settings.staging_dir / "transcoded"
    thumbs_dir = api.settings.staging_dir / "thumbnails"
    frames_dir = api.settings.staging_dir / "frames"
    library_dir = api.settings.media_dir / "Television"
    config_dir = api.settings.config_dir

    targets = [
        ("raw", "Raw Optical Rips", "Raw video files extracted directly from optical discs", raw_dir, True),
        ("transcoded", "Transcoded Media", "HandBrake H.265 / HEVC encoded video files", transcoded_dir, True),
        ("thumbnails", "Preview Thumbnails", "Video frame previews displayed in the staging queue", thumbs_dir, True),
        ("frames", "AI Frame Captures", "Extracted title cards for Gemini AI identification", frames_dir, True),
        ("library", "Plex Media Library", "Exported Television episodes organized for Plex (Protected)", library_dir, False),
        ("config", "Config & Database", "SQLite database (agrm.db), settings, and MakeMKV keys (Protected)", config_dir, False),
    ]

    folders = []
    for fid, name, desc, p, purgeable in targets:
        tot_size, f_count, f_items = await asyncio.to_thread(scan_folder_contents, p)
        folders.append(StorageFolderInfo(
            id=fid,
            name=name,
            description=desc,
            path=str(p),
            exists=p.exists(),
            total_size_bytes=tot_size,
            total_size_formatted=format_storage_bytes(tot_size),
            file_count=f_count,
            purgeable=purgeable,
            files=[StorageFileItem(**item) for item in f_items],
        ))

    return StorageOverviewResponse(folders=folders)


@router.post("/api/storage/purge-folder")
async def purge_storage_folder(req: StoragePurgeFolderRequest):
    api = _api()
    purgeable_dirs = api.PURGEABLE_STORAGE_DIRS
    if req.folder_id not in purgeable_dirs:
        raise HTTPException(
            status_code=403,
            detail=f"Directory '{req.folder_id}' is protected and cannot be deleted or purged.",
        )

    name, get_dir = purgeable_dirs[req.folder_id]
    target_dir = get_dir().resolve()

    media_res = api.settings.media_dir.resolve()
    config_res = api.settings.config_dir.resolve()
    staging_res = api.settings.staging_dir.resolve()

    if media_res in target_dir.parents or target_dir == media_res:
        raise HTTPException(status_code=403, detail="Plex Media Library is protected and cannot be purged.")
    if config_res in target_dir.parents or target_dir == config_res:
        raise HTTPException(status_code=403, detail="Config and database directory is protected and cannot be purged.")
    if staging_res not in target_dir.parents and target_dir != staging_res:
        raise HTTPException(status_code=403, detail="Access denied: Directory outside staging storage.")

    if not target_dir.exists():
        return {"success": True, "files_deleted": 0, "bytes_freed": 0, "size_formatted": "0 B"}

    def _purge():
        count = 0
        freed = 0
        for item in target_dir.iterdir():
            if item.is_file() or item.is_symlink():
                try:
                    freed += item.stat().st_size
                    item.unlink(missing_ok=True)
                    count += 1
                except Exception as e:
                    logger.warning("Error deleting file %s: %s", item, e)
            elif item.is_dir():
                for root, dirs, files in os.walk(str(item), topdown=False):
                    for f in files:
                        fp = Path(root) / f
                        try:
                            freed += fp.stat().st_size
                            fp.unlink(missing_ok=True)
                            count += 1
                        except Exception as e:
                            logger.warning("Error deleting subfile %s: %s", fp, e)
                    for sub in dirs:
                        try:
                            (Path(root) / sub).rmdir()
                        except Exception:
                            pass
                try:
                    item.rmdir()
                except Exception:
                    pass
        return count, freed

    deleted_count, freed_bytes = await asyncio.to_thread(_purge)
    await api.emit_log(f"[Storage] Purged {deleted_count} files ({format_storage_bytes(freed_bytes)}) from {name}.", "warning")
    return {
        "success": True,
        "folder_id": req.folder_id,
        "files_deleted": deleted_count,
        "bytes_freed": freed_bytes,
        "size_formatted": format_storage_bytes(freed_bytes),
    }


@router.post("/api/storage/delete-file")
async def delete_storage_file(req: StorageDeleteFileRequest):
    api = _api()
    purgeable_dirs = api.PURGEABLE_STORAGE_DIRS
    if req.folder_id not in purgeable_dirs:
        raise HTTPException(
            status_code=403,
            detail=f"Directory '{req.folder_id}' is protected and files within it cannot be deleted.",
        )

    name, get_dir = purgeable_dirs[req.folder_id]
    base_dir = get_dir().resolve()

    target_path = (base_dir / req.relative_path).resolve()
    try:
        target_path.relative_to(base_dir)
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid file path outside base directory.")

    media_res = api.settings.media_dir.resolve()
    config_res = api.settings.config_dir.resolve()
    if media_res in target_path.parents or target_path == media_res:
        raise HTTPException(status_code=403, detail="Plex Media Library is protected and cannot be deleted.")
    if config_res in target_path.parents or target_path == config_res:
        raise HTTPException(status_code=403, detail="Config and database directory is protected and cannot be deleted.")

    if not target_path.exists() or not target_path.is_file():
        raise HTTPException(status_code=404, detail="File not found or is a directory.")

    file_size = target_path.stat().st_size
    target_path.unlink(missing_ok=True)

    parent = target_path.parent
    while parent != base_dir and parent.exists():
        try:
            if not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
            else:
                break
        except Exception:
            break

    await api.emit_log(f"[Storage] Deleted '{req.relative_path}' ({format_storage_bytes(file_size)}) from {name}.", "info")
    return {
        "success": True,
        "folder_id": req.folder_id,
        "relative_path": req.relative_path,
        "bytes_freed": file_size,
        "size_formatted": format_storage_bytes(file_size),
    }
