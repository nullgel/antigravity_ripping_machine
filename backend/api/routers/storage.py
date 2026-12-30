import asyncio
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from fastapi import APIRouter, HTTPException

from backend.api.schemas import (
    StorageCleanupRequest,
    StorageDeleteFileRequest,
    StorageFileItem,
    StorageFolderInfo,
    StorageOverviewResponse,
    StoragePurgeFolderRequest,
)

logger = logging.getLogger("agrm.api.storage")

router = APIRouter(tags=["storage"])

TERMINAL_TRACK_STATUSES = frozenset({"exported", "ignored", "split", "superseded", "failed", "cancelled"})
TERMINAL_JOB_STATUSES = frozenset({"completed", "failed", "cancelled"})
IN_PROGRESS_SUFFIXES = (".part", ".tmp", ".partial", ".download")
RECENT_FILE_GRACE_SECONDS = 300.0


def _api():
    from backend.api import main as api_main
    return api_main


def format_storage_bytes(size_bytes: int) -> str:
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(size_bytes) < 1024.0:
            return f"{size_bytes:.1f} {unit}" if unit in ['KB', 'MB', 'GB', 'TB'] else f"{size_bytes:.0f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} PB"


def _compile_id_regex(ids: set[str]) -> Optional[re.Pattern]:
    cleaned = [i for i in ids if i]
    if not cleaned:
        return None
    escaped = "|".join(re.escape(i) for i in sorted(cleaned, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{escaped})(?=[_./-]|$)")


async def collect_active_storage_state(api) -> dict:
    """Collects active and known job/track references from the database and in-memory state."""
    active_job_ids: set[str] = set()
    known_job_ids: set[str] = set()
    active_track_ids: set[str] = set()
    active_paths: set[str] = set()
    active_basenames: set[str] = set()
    file_to_job_ids: dict[str, set[str]] = {}
    path_to_job_ids: dict[str, set[str]] = {}

    mem_active = getattr(api, "active_jobs", None)
    if isinstance(mem_active, dict):
        for jid in mem_active.keys():
            if jid:
                active_job_ids.add(str(jid))
    elif isinstance(mem_active, (set, list, tuple)):
        for jid in mem_active:
            if jid:
                active_job_ids.add(str(jid))

    job_store = getattr(api, "job_store", None)
    if job_store is not None:
        try:
            async with job_store.get_connection() as db:
                try:
                    async with db.execute("SELECT id, status FROM jobs") as cur:
                        for row in await cur.fetchall():
                            jid = row[0]
                            st = (row[1] or "").lower()
                            if jid:
                                jid_str = str(jid)
                                known_job_ids.add(jid_str)
                                if st not in TERMINAL_JOB_STATUSES:
                                    active_job_ids.add(jid_str)
                except Exception as e:
                    logger.debug("Could not read jobs table for storage classification: %s", e)

                try:
                    async with db.execute(
                        "SELECT id, job_id, status, raw_path, transcode_path, thumbnail_path FROM tracks"
                    ) as cur:
                        for row in await cur.fetchall():
                            tid, jid, status, raw_path, transcode_path, thumb_path = row
                            jid_str = str(jid) if jid else ""
                            tid_str = str(tid) if tid else ""
                            st = (status or "").lower()
                            is_active = st not in TERMINAL_TRACK_STATUSES
                            if is_active:
                                if jid_str:
                                    active_job_ids.add(jid_str)
                                if tid_str:
                                    active_track_ids.add(tid_str)
                            for p_val in (raw_path, transcode_path, thumb_path):
                                if not p_val:
                                    continue
                                p_str = str(p_val)
                                base = os.path.basename(p_str)
                                if jid_str:
                                    path_to_job_ids.setdefault(p_str, set()).add(jid_str)
                                    try:
                                        path_to_job_ids.setdefault(str(Path(p_str).resolve()), set()).add(jid_str)
                                    except Exception:
                                        pass
                                if base and jid_str:
                                    file_to_job_ids.setdefault(base, set()).add(jid_str)
                                if is_active:
                                    active_paths.add(p_str)
                                    try:
                                        active_paths.add(str(Path(p_str).resolve()))
                                    except Exception:
                                        pass
                                    if base:
                                        active_basenames.add(base)
                except Exception as e:
                    logger.debug("Could not read tracks table for storage classification: %s", e)
        except Exception as e:
            logger.debug("Could not open job_store connection for storage classification: %s", e)

    return {
        "active_job_ids": active_job_ids,
        "known_job_ids": known_job_ids,
        "active_track_ids": active_track_ids,
        "active_paths": active_paths,
        "active_basenames": active_basenames,
        "file_to_job_ids": file_to_job_ids,
        "path_to_job_ids": path_to_job_ids,
        "active_job_re": _compile_id_regex(active_job_ids),
        "known_job_re": _compile_id_regex(known_job_ids),
    }


def classify_staging_file(
    folder_id: str,
    full_path: Path,
    rel_path: str,
    mtime: float,
    active_state: dict,
    now_ts: float,
    grace_seconds: float = RECENT_FILE_GRACE_SECONDS,
) -> tuple[bool, str]:
    """Classifies whether a staging file is safe to delete (completed/orphan) or must be kept."""
    if folder_id not in PURGEABLE_STORAGE_DIRS:
        return False, "protected"

    name = full_path.name
    if name.lower().endswith(IN_PROGRESS_SUFFIXES):
        return False, "active"

    active_paths = active_state.get("active_paths") or set()
    active_basenames = active_state.get("active_basenames") or set()
    full_str = str(full_path)
    try:
        resolved_str = str(full_path.resolve())
    except Exception:
        resolved_str = full_str
    if full_str in active_paths or resolved_str in active_paths:
        return False, "active"

    # Raw optical rips reuse generic basenames (e.g. title_t01.mkv) across different job
    # subdirectories, so only match by basename for non-raw folders.
    active_job_ids = active_state.get("active_job_ids") or set()
    path_to_job_ids = active_state.get("path_to_job_ids") or {}
    file_to_job_ids = active_state.get("file_to_job_ids") or {}
    linked_jobs = set(path_to_job_ids.get(full_str) or ()) | set(path_to_job_ids.get(resolved_str) or ())
    if folder_id != "raw":
        if name in active_basenames:
            return False, "active"
        linked_jobs |= set(file_to_job_ids.get(name) or ())
    if linked_jobs and (linked_jobs & active_job_ids):
        return False, "active"

    active_track_ids = active_state.get("active_track_ids") or set()
    for tid in active_track_ids:
        if name.startswith(f"{tid}.") or name.startswith(f"{tid}_"):
            return False, "active"

    rel_norm = rel_path.replace("\\", "/")
    active_job_re = active_state.get("active_job_re")
    if active_job_re is not None and active_job_re.search(rel_norm):
        return False, "active"

    if grace_seconds > 0 and (now_ts - mtime) < grace_seconds:
        return False, "recent"

    known_job_ids = active_state.get("known_job_ids") or set()
    known_job_re = active_state.get("known_job_re")
    if (linked_jobs and (linked_jobs & known_job_ids)) or (known_job_re is not None and known_job_re.search(rel_norm)):
        return True, "completed"
    return True, "orphan"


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


def scan_folder_with_cleanup(
    dir_path: Path,
    folder_id: str,
    active_state: Optional[dict],
    max_files: int = 150,
    grace_seconds: float = RECENT_FILE_GRACE_SECONDS,
) -> tuple[int, int, int, int, list[dict]]:
    """Scans a staging folder and computes total + safely cleanable file counts/sizes."""
    if not dir_path.exists():
        return 0, 0, 0, 0, []

    total_size = 0
    file_count = 0
    cleanable_size = 0
    cleanable_count = 0
    entries = []
    now_ts = time.time()
    classify = active_state is not None and folder_id in PURGEABLE_STORAGE_DIRS

    for root, _dirs, files in os.walk(dir_path):
        for f in files:
            file_count += 1
            full_path = Path(root) / f
            try:
                st = full_path.stat()
                total_size += st.st_size
                rel_str = str(full_path.relative_to(dir_path))
                mtime_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                is_cleanable = False
                cleanup_status = None
                if classify:
                    is_cleanable, cleanup_status = classify_staging_file(
                        folder_id, full_path, rel_str, st.st_mtime, active_state, now_ts, grace_seconds
                    )
                    if is_cleanable:
                        cleanable_count += 1
                        cleanable_size += st.st_size
                entries.append({
                    "name": f,
                    "relative_path": rel_str,
                    "size_bytes": st.st_size,
                    "size_formatted": format_storage_bytes(st.st_size),
                    "modified_at": mtime_str,
                    "is_dir": False,
                    "mtime": st.st_mtime,
                    "cleanup_status": cleanup_status,
                    "cleanable": is_cleanable,
                })
            except Exception:
                pass

    entries.sort(key=lambda x: x["mtime"], reverse=True)
    return total_size, file_count, cleanable_size, cleanable_count, entries[:max_files]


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

    active_state = await collect_active_storage_state(api)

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
        if purgeable:
            tot_size, f_count, clean_size, clean_count, f_items = await asyncio.to_thread(
                scan_folder_with_cleanup, p, fid, active_state
            )
        else:
            tot_size, f_count, f_items = await asyncio.to_thread(scan_folder_contents, p)
            clean_size, clean_count = 0, 0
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
            cleanable_file_count=clean_count,
            cleanable_size_bytes=clean_size,
            cleanable_size_formatted=format_storage_bytes(clean_size),
            files=[StorageFileItem(**item) for item in f_items],
        ))

    return StorageOverviewResponse(folders=folders)


def _prune_empty_subdirs(base_dir: Path) -> None:
    if not base_dir.exists():
        return
    for root, dirs, _files in os.walk(str(base_dir), topdown=False):
        root_path = Path(root)
        if root_path == base_dir:
            continue
        if not dirs:
            try:
                if not any(root_path.iterdir()):
                    root_path.rmdir()
            except Exception:
                pass
        else:
            for d in dirs:
                dp = root_path / d
                try:
                    if dp.exists() and not any(dp.iterdir()):
                        dp.rmdir()
                except Exception:
                    pass
            try:
                if not any(root_path.iterdir()):
                    root_path.rmdir()
            except Exception:
                pass


@router.post("/api/storage/cleanup-completed")
async def cleanup_completed_storage(req: Optional[StorageCleanupRequest] = None):
    """Safely deletes staging files belonging to completed discs or orphans, preserving active work."""
    api = _api()
    purgeable_dirs = api.PURGEABLE_STORAGE_DIRS
    requested_id = (req.folder_id if req else None) or "all"

    if requested_id == "all":
        target_ids = list(purgeable_dirs.keys())
    else:
        if requested_id not in purgeable_dirs:
            raise HTTPException(
                status_code=403,
                detail=f"Directory '{requested_id}' is protected and cannot be cleaned.",
            )
        target_ids = [requested_id]

    media_res = api.settings.media_dir.resolve()
    config_res = api.settings.config_dir.resolve()
    staging_res = api.settings.staging_dir.resolve()

    resolved_targets: list[tuple[str, str, Path]] = []
    for fid in target_ids:
        name, get_dir = purgeable_dirs[fid]
        target_dir = get_dir().resolve()
        if media_res in target_dir.parents or target_dir == media_res:
            raise HTTPException(status_code=403, detail="Plex Media Library is protected and cannot be cleaned.")
        if config_res in target_dir.parents or target_dir == config_res:
            raise HTTPException(status_code=403, detail="Config and database directory is protected and cannot be cleaned.")
        if staging_res not in target_dir.parents and target_dir != staging_res:
            raise HTTPException(status_code=403, detail="Access denied: Directory outside staging storage.")
        resolved_targets.append((fid, name, target_dir))

    active_state = await collect_active_storage_state(api)
    now_ts = time.time()

    def _run_cleanup():
        total_deleted = 0
        total_freed = 0
        per_folder = {}
        for fid, _name, target_dir in resolved_targets:
            f_deleted = 0
            f_freed = 0
            if target_dir.exists():
                for root, _dirs, files in os.walk(str(target_dir), topdown=False):
                    for fn in files:
                        fp = Path(root) / fn
                        try:
                            st = fp.lstat()
                            rel_str = str(fp.relative_to(target_dir))
                            is_cleanable, _reason = classify_staging_file(
                                fid, fp, rel_str, st.st_mtime, active_state, now_ts
                            )
                            if not is_cleanable:
                                continue
                            fp_resolved = fp.resolve()
                            if media_res in fp_resolved.parents or config_res in fp_resolved.parents:
                                continue
                            if staging_res not in fp_resolved.parents and not fp.is_symlink():
                                continue
                            fp.unlink(missing_ok=True)
                            f_deleted += 1
                            f_freed += st.st_size
                        except Exception as e:
                            logger.warning("Error cleaning completed file %s: %s", fp, e)
                _prune_empty_subdirs(target_dir)
            per_folder[fid] = {
                "files_deleted": f_deleted,
                "bytes_freed": f_freed,
                "size_formatted": format_storage_bytes(f_freed),
            }
            total_deleted += f_deleted
            total_freed += f_freed
        return total_deleted, total_freed, per_folder

    total_deleted, total_freed, per_folder = await asyncio.to_thread(_run_cleanup)
    scope_label = "all staging folders" if requested_id == "all" else purgeable_dirs[requested_id][0]
    await api.emit_log(
        f"[Storage] Cleaned {total_deleted} completed/orphaned file(s) ({format_storage_bytes(total_freed)}) from {scope_label}.",
        "info",
    )
    return {
        "success": True,
        "folder_id": requested_id,
        "files_deleted": total_deleted,
        "bytes_freed": total_freed,
        "size_formatted": format_storage_bytes(total_freed),
        "per_folder": per_folder,
    }


async def cleanup_completed_job_staging_files(job_ids: Iterable[str]) -> dict:
    """
    Automatically removes leftover staging artifacts (ignored/split transcoded files,
    raw rips, thumbnails, AI frames) for any job that is completely finished (terminal job
    status and zero non-terminal tracks left). Safe to call after approve/approve_all/discard.
    """
    unique_ids = sorted({str(j) for j in (job_ids or ()) if j})
    if not unique_ids:
        return {"files_deleted": 0, "bytes_freed": 0}

    api = _api()
    job_store = getattr(api, "job_store", None)
    if job_store is None:
        return {"files_deleted": 0, "bytes_freed": 0}

    staging_res = api.settings.staging_dir.resolve()
    media_res = api.settings.media_dir.resolve()
    config_res = api.settings.config_dir.resolve()

    mem_active = getattr(api, "active_jobs", None)
    mem_active_ids: set[str] = set()
    if isinstance(mem_active, dict):
        mem_active_ids = {str(k) for k in mem_active.keys() if k}
    elif isinstance(mem_active, (set, list, tuple)):
        mem_active_ids = {str(k) for k in mem_active if k}

    placeholders = ",".join("?" for _ in TERMINAL_TRACK_STATUSES)
    term_params = tuple(TERMINAL_TRACK_STATUSES)

    eligible_jobs: list[tuple[str, list[str], list[str]]] = []
    other_active_paths: set[str] = set()

    try:
        async with job_store.get_connection() as db:
            for jid in unique_ids:
                if jid in mem_active_ids:
                    continue
                async with db.execute("SELECT status FROM jobs WHERE id = ?", (jid,)) as cur:
                    job_row = await cur.fetchone()
                if job_row and (job_row[0] or "").lower() not in TERMINAL_JOB_STATUSES:
                    continue
                async with db.execute(
                    f"SELECT COUNT(*) FROM tracks WHERE job_id = ? AND LOWER(COALESCE(status, '')) NOT IN ({placeholders})",
                    (jid, *term_params),
                ) as cur:
                    active_cnt_row = await cur.fetchone()
                if active_cnt_row and active_cnt_row[0] > 0:
                    continue
                async with db.execute(
                    "SELECT id, raw_path, transcode_path, thumbnail_path FROM tracks WHERE job_id = ?",
                    (jid,),
                ) as cur:
                    t_rows = await cur.fetchall()
                t_ids = [str(r[0]) for r in t_rows if r[0]]
                t_paths = [
                    str(p) for r in t_rows for p in (r[1], r[2], r[3]) if p
                ]
                eligible_jobs.append((jid, t_ids, t_paths))

            if not eligible_jobs:
                return {"files_deleted": 0, "bytes_freed": 0}

            async with db.execute(
                f"SELECT raw_path, transcode_path, thumbnail_path FROM tracks WHERE LOWER(COALESCE(status, '')) NOT IN ({placeholders})",
                term_params,
            ) as cur:
                for row in await cur.fetchall():
                    for p in row:
                        if p:
                            p_str = str(p)
                            other_active_paths.add(p_str)
                            try:
                                other_active_paths.add(str(Path(p_str).resolve()))
                            except Exception:
                                pass
    except Exception as e:
        logger.debug("Skipped post-completion cleanup check due to DB error: %s", e)
        return {"files_deleted": 0, "bytes_freed": 0}

    def _delete_job_leftovers() -> tuple[int, int, list[str]]:
        deleted = 0
        freed = 0
        cleaned_jobs: list[str] = []
        tx_dir = staging_res / "transcoded"
        thumbs_dir = staging_res / "thumbnails"
        frames_dir = staging_res / "frames"
        raw_dir = staging_res / "raw"

        for jid, t_ids, t_paths in eligible_jobs:
            candidates: set[Path] = set()
            for p_str in t_paths:
                candidates.add(Path(p_str))

            if tx_dir.exists():
                for fp in tx_dir.glob(f"{jid}_*"):
                    candidates.add(fp)
            if thumbs_dir.exists():
                for fp in thumbs_dir.glob(f"triage_{jid}_*"):
                    candidates.add(fp)
                for tid in t_ids:
                    for fp in thumbs_dir.glob(f"{tid}.*"):
                        candidates.add(fp)
                    for fp in thumbs_dir.glob(f"{tid}_*"):
                        candidates.add(fp)
            if frames_dir.exists():
                for fp in frames_dir.glob(f"{jid}_*"):
                    candidates.add(fp)
                for fp in frames_dir.glob(f"branch_{jid}_*"):
                    candidates.add(fp)
                for tid in t_ids:
                    for fp in frames_dir.glob(f"{tid}_*"):
                        candidates.add(fp)

            raw_job_dirs: list[Path] = []
            if raw_dir.exists():
                for entry in raw_dir.glob(f"{jid}_*"):
                    if entry.is_dir():
                        raw_job_dirs.append(entry)
                        for root, _dirs, files in os.walk(str(entry)):
                            for fn in files:
                                candidates.add(Path(root) / fn)
                    elif entry.is_file():
                        candidates.add(entry)

            j_deleted = 0
            for fp in candidates:
                try:
                    if not (fp.is_file() or fp.is_symlink()):
                        continue
                    if fp.name.lower().endswith(IN_PROGRESS_SUFFIXES):
                        continue
                    resolved = fp.resolve()
                    if media_res in resolved.parents or resolved == media_res:
                        continue
                    if config_res in resolved.parents or resolved == config_res:
                        continue
                    if staging_res not in resolved.parents:
                        continue
                    if str(fp) in other_active_paths or str(resolved) in other_active_paths:
                        continue
                    sz = fp.lstat().st_size
                    fp.unlink(missing_ok=True)
                    j_deleted += 1
                    freed += sz
                except Exception as e:
                    logger.warning("Failed to remove completed job leftover %s: %s", fp, e)

            for rdir in raw_job_dirs:
                _prune_empty_subdirs(rdir)
                try:
                    if rdir.exists() and not any(rdir.iterdir()):
                        rdir.rmdir()
                except Exception:
                    pass

            if j_deleted > 0:
                deleted += j_deleted
                cleaned_jobs.append(jid)

        return deleted, freed, cleaned_jobs

    try:
        deleted, freed, cleaned_jobs = await asyncio.to_thread(_delete_job_leftovers)
        if deleted > 0:
            await api.emit_log(
                f"[Cleanup] Cleaned {deleted} leftover staging file(s) ({format_storage_bytes(freed)}) for completed disc job(s): {', '.join(cleaned_jobs)}.",
                "info",
            )
        return {"files_deleted": deleted, "bytes_freed": freed}
    except Exception as e:
        logger.warning("Completed job staging cleanup failed: %s", e)
        return {"files_deleted": 0, "bytes_freed": 0}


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
