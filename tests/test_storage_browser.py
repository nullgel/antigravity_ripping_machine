import pytest
from pathlib import Path
from backend.api.main import format_storage_bytes, scan_folder_contents


def test_format_storage_bytes():
    assert format_storage_bytes(500) == "500 B"
    assert format_storage_bytes(1024) == "1.0 KB"
    assert format_storage_bytes(1024 * 1024 * 25) == "25.0 MB"
    assert format_storage_bytes(1024 * 1024 * 1024 * 3) == "3.0 GB"


def test_scan_folder_contents(tmp_path: Path):
    test_dir = tmp_path / "test_storage"
    test_dir.mkdir()
    
    sub_dir = test_dir / "subfolder"
    sub_dir.mkdir()

    f1 = test_dir / "file1.mkv"
    f1.write_bytes(b"A" * 1000)

    f2 = sub_dir / "file2.jpg"
    f2.write_bytes(b"B" * 500)

    total_size, file_count, items = scan_folder_contents(test_dir)
    assert file_count == 2
    assert total_size == 1500
    assert len(items) == 2
    names = [i["name"] for i in items]
    assert "file1.mkv" in names
    assert "file2.jpg" in names


def test_scan_nonexistent_folder(tmp_path: Path):
    non_existent = tmp_path / "does_not_exist"
    total_size, file_count, items = scan_folder_contents(non_existent)
    assert total_size == 0
    assert file_count == 0
    assert items == []


def test_purge_protected_folder_forbidden():
    from fastapi.testclient import TestClient
    from backend.api.main import app

    client = TestClient(app)
    # Attempting to purge Plex library must return 403
    res_lib = client.post("/api/storage/purge-folder", json={"folder_id": "library"})
    assert res_lib.status_code == 403

    # Attempting to purge config/database must return 403
    res_cfg = client.post("/api/storage/purge-folder", json={"folder_id": "config"})
    assert res_cfg.status_code == 403

    # Attempting to delete file in protected folder must return 403
    res_del = client.post("/api/storage/delete-file", json={"folder_id": "library", "relative_path": "Show/S01E01.mkv"})
    assert res_del.status_code == 403


def test_purge_and_delete_in_allowed_folder(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.api.main import app, settings, PURGEABLE_STORAGE_DIRS

    raw_dir = tmp_path / "staging" / "raw"
    raw_dir.mkdir(parents=True)
    f1 = raw_dir / "rip1.mkv"
    f1.write_bytes(b"DATA123")
    sub = raw_dir / "sub"
    sub.mkdir()
    f2 = sub / "rip2.mkv"
    f2.write_bytes(b"DATA456")

    monkeypatch.setattr(settings, "staging_dir", tmp_path / "staging")
    monkeypatch.setitem(PURGEABLE_STORAGE_DIRS, "raw", ("Raw Optical Rips", lambda: raw_dir))

    client = TestClient(app)

    # 1. Delete single file
    del_res = client.post("/api/storage/delete-file", json={"folder_id": "raw", "relative_path": "rip1.mkv"})
    assert del_res.status_code == 200
    assert not f1.exists()
    assert f2.exists()

    # 2. Path traversal check
    trav_res = client.post("/api/storage/delete-file", json={"folder_id": "raw", "relative_path": "../../etc/passwd"})
    assert trav_res.status_code == 403

    # 3. Purge folder
    purge_res = client.post("/api/storage/purge-folder", json={"folder_id": "raw"})
    assert purge_res.status_code == 200
    assert purge_res.json()["files_deleted"] >= 1
    assert not f2.exists()
    assert raw_dir.exists()


@pytest.mark.asyncio
async def test_cleanup_completed_storage_api_and_safety_guards(tmp_path: Path, monkeypatch):
    import os
    import time
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.core.job_store import JobStore

    staging = tmp_path / "staging"
    media = tmp_path / "media"
    config = tmp_path / "config"
    raw_dir = staging / "raw"
    tx_dir = staging / "transcoded"
    thumbs_dir = staging / "thumbnails"
    frames_dir = staging / "frames"
    for d in (raw_dir, tx_dir, thumbs_dir, frames_dir, media / "Television", config):
        d.mkdir(parents=True, exist_ok=True)

    # Set old mtime (> 10 minutes ago) so grace window applies cleanly
    old_ts = time.time() - 900.0

    def _write(path: Path, data: bytes = b"x" * 100, mtime: float = old_ts) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (mtime, mtime))
        return path

    store = JobStore(config / "agrm.db")
    await store.init_db()

    # Job 1: Completely finished -> leftovers MUST be cleaned
    await store.create_job("jobdone1", "DONE_DISC", "BD", "/dev/sr0")
    await store.update_job("jobdone1", status="completed")
    f_done_ignored = _write(tx_dir / "jobdone1_t01_h265.mkv", b"a" * 200)
    f_done_split = _write(tx_dir / "jobdone1_t02_h265.mkv", b"b" * 300)
    f_done_thumb = _write(thumbs_dir / "jobdone1_t01_0.jpg", b"t" * 50)
    f_done_frame = _write(frames_dir / "jobdone1_t01_f0.jpg", b"f" * 40)
    f_done_raw = _write(raw_dir / "jobdone1_DONE_DISC" / "title_t01.mkv", b"r" * 400)
    await store.add_track("jobdone1_t01", "jobdone1", 0, 1200, "title_t01.mkv", str(f_done_raw))
    await store.update_track(
        "jobdone1_t01", transcode_path=str(f_done_ignored),
        thumbnail_path=str(f_done_thumb), status="ignored",
    )
    await store.add_track("jobdone1_t02", "jobdone1", 1, 2400, "title_t02.mkv", "")
    await store.update_track("jobdone1_t02", transcode_path=str(f_done_split), status="split")

    # Orphan from no job -> MUST be cleaned
    f_orphan = _write(tx_dir / "unknown9_old_h265.mkv", b"o" * 150)

    # Job 2: Completed job status, BUT still has one staged track -> ENTIRE disc MUST be kept
    await store.create_job("jobstag2", "STAGED_DISC", "DVD", "/dev/sr1")
    await store.update_job("jobstag2", status="completed")
    f_stag_active = _write(tx_dir / "jobstag2_t01_h265.mkv", b"s" * 200)
    f_stag_ignored = _write(tx_dir / "jobstag2_t02_h265.mkv", b"i" * 200)
    f_stag_thumb = _write(thumbs_dir / "jobstag2_t02_0.jpg", b"u" * 50)
    await store.add_track("jobstag2_t01", "jobstag2", 0, 1200, "t01.mkv", "")
    await store.update_track("jobstag2_t01", transcode_path=str(f_stag_active), status="staged")
    await store.add_track("jobstag2_t02", "jobstag2", 1, 600, "t02.mkv", "")
    await store.update_track(
        "jobstag2_t02", transcode_path=str(f_stag_ignored), thumbnail_path=str(f_stag_thumb), status="ignored",
    )

    # Job 3: Active transcoding job + .part file -> MUST be kept
    await store.create_job("jobactv3", "ACTIVE_DISC", "BD", "/dev/sr2")
    await store.update_job("jobactv3", status="transcoding")
    f_actv_part = _write(tx_dir / "jobactv3_t01_h265.mkv.part", b"p" * 100)
    f_actv_raw = _write(raw_dir / "jobactv3_ACTIVE_DISC" / "title_t01.mkv", b"q" * 100)
    await store.add_track("jobactv3_t01", "jobactv3", 0, 1200, "title_t01.mkv", str(f_actv_raw))
    await store.update_track("jobactv3_t01", status="transcoding")

    # Recent file (<5m grace window) even though unreferenced -> MUST be kept
    f_recent = _write(tx_dir / "recent99_new_h265.mkv", b"n" * 120, mtime=time.time() - 30.0)

    # Protected Plex file
    f_plex = _write(media / "Television" / "Show" / "S01E01.mkv", b"x" * 500)

    monkeypatch.setattr(api_main.settings, "staging_dir", staging)
    monkeypatch.setattr(api_main.settings, "media_dir", media)
    monkeypatch.setattr(api_main.settings, "config_dir", config)
    monkeypatch.setattr(api_main, "job_store", store)
    monkeypatch.setitem(api_main.PURGEABLE_STORAGE_DIRS, "raw", ("Raw Optical Rips", lambda: raw_dir))
    monkeypatch.setitem(api_main.PURGEABLE_STORAGE_DIRS, "transcoded", ("Transcoded Media", lambda: tx_dir))
    monkeypatch.setitem(api_main.PURGEABLE_STORAGE_DIRS, "thumbnails", ("Preview Thumbnails", lambda: thumbs_dir))
    monkeypatch.setitem(api_main.PURGEABLE_STORAGE_DIRS, "frames", ("AI Frame Captures", lambda: frames_dir))

    client = TestClient(api_main.app)

    # Protected folders forbidden
    assert client.post("/api/storage/cleanup-completed", json={"folder_id": "library"}).status_code == 403
    assert client.post("/api/storage/cleanup-completed", json={"folder_id": "config"}).status_code == 403

    # Directory listing reports cleanable counts & statuses
    overview = client.get("/api/storage/directories").json()["folders"]
    by_id = {f["id"]: f for f in overview}
    assert by_id["transcoded"]["cleanable_file_count"] == 3  # done_ignored, done_split, orphan
    assert by_id["transcoded"]["cleanable_size_bytes"] == 650
    tx_files = {item["name"]: item for item in by_id["transcoded"]["files"]}
    assert tx_files["jobdone1_t01_h265.mkv"]["cleanup_status"] == "completed"
    assert tx_files["jobdone1_t01_h265.mkv"]["cleanable"] is True
    assert tx_files["unknown9_old_h265.mkv"]["cleanup_status"] == "orphan"
    assert tx_files["unknown9_old_h265.mkv"]["cleanable"] is True
    assert tx_files["jobstag2_t02_h265.mkv"]["cleanup_status"] == "active"
    assert tx_files["jobstag2_t02_h265.mkv"]["cleanable"] is False
    assert tx_files["jobactv3_t01_h265.mkv.part"]["cleanup_status"] == "active"
    assert tx_files["recent99_new_h265.mkv"]["cleanup_status"] == "recent"
    assert tx_files["recent99_new_h265.mkv"]["cleanable"] is False

    # Clean only transcoded folder first
    res_tx = client.post("/api/storage/cleanup-completed", json={"folder_id": "transcoded"})
    assert res_tx.status_code == 200
    assert res_tx.json()["files_deleted"] == 3
    assert res_tx.json()["bytes_freed"] == 650
    assert not f_done_ignored.exists()
    assert not f_done_split.exists()
    assert not f_orphan.exists()
    # Active/staged/recent untouched
    assert f_stag_active.exists()
    assert f_stag_ignored.exists()
    assert f_actv_part.exists()
    assert f_recent.exists()
    # Other folders untouched until "all"
    assert f_done_thumb.exists()
    assert f_done_frame.exists()
    assert f_done_raw.exists()

    # Clean all remaining staging folders
    res_all = client.post("/api/storage/cleanup-completed", json={"folder_id": "all"})
    assert res_all.status_code == 200
    assert res_all.json()["files_deleted"] == 3  # done_thumb, done_frame, done_raw
    assert not f_done_thumb.exists()
    assert not f_done_frame.exists()
    assert not f_done_raw.exists()
    assert not (raw_dir / "jobdone1_DONE_DISC").exists()
    # Active disc assets & Plex untouched
    assert f_stag_thumb.exists()
    assert f_actv_raw.exists()
    assert f_plex.exists()


@pytest.mark.asyncio
async def test_cleanup_completed_job_staging_files_auto_trigger(tmp_path: Path, monkeypatch):
    from backend.api import main as api_main
    from backend.api.routers.storage import cleanup_completed_job_staging_files
    from backend.core.job_store import JobStore

    staging = tmp_path / "staging"
    media = tmp_path / "media"
    config = tmp_path / "config"
    raw_job = staging / "raw" / "jobfin_DISC"
    tx_dir = staging / "transcoded"
    thumbs_dir = staging / "thumbnails"
    frames_dir = staging / "frames"
    for d in (raw_job, tx_dir, thumbs_dir, frames_dir, media / "Movies", config):
        d.mkdir(parents=True, exist_ok=True)

    store = JobStore(config / "agrm.db")
    await store.init_db()

    monkeypatch.setattr(api_main.settings, "staging_dir", staging)
    monkeypatch.setattr(api_main.settings, "media_dir", media)
    monkeypatch.setattr(api_main.settings, "config_dir", config)
    monkeypatch.setattr(api_main, "job_store", store)

    await store.create_job("jobfin", "DISC", "BD", "/dev/sr0")
    await store.update_job("jobfin", status="completed")

    f_main_tx = tx_dir / "jobfin_t01_h265.mkv"
    f_main_tx.write_bytes(b"main")
    f_extra_tx = tx_dir / "jobfin_t02_h265.mkv"
    f_extra_tx.write_bytes(b"extra")
    f_raw = raw_job / "title_t02.mkv"
    f_raw.write_bytes(b"raw")
    f_thumb = thumbs_dir / "jobfin_t02_0.jpg"
    f_thumb.write_bytes(b"thumb")
    f_triage_thumb = thumbs_dir / "triage_jobfin_0.jpg"
    f_triage_thumb.write_bytes(b"triage")
    f_frame = frames_dir / "jobfin_t01_f0.jpg"
    f_frame.write_bytes(b"frame")
    f_other_job = tx_dir / "other1_t01_h265.mkv"
    f_other_job.write_bytes(b"other")
    f_plex = media / "Movies" / "Movie (2020).mkv"
    f_plex.write_bytes(b"plex")

    await store.add_track("jobfin_t01", "jobfin", 0, 6000, "title_t01.mkv", "")
    await store.update_track("jobfin_t01", transcode_path=str(f_main_tx), status="staged")
    await store.add_track("jobfin_t02", "jobfin", 1, 900, "title_t02.mkv", str(f_raw))
    await store.update_track(
        "jobfin_t02", transcode_path=str(f_extra_tx),
        thumbnail_path=str(f_thumb), status="ignored",
    )

    # While t01 is still staged, auto-cleanup must NOT delete anything on jobfin
    res_skip = await cleanup_completed_job_staging_files(["jobfin"])
    assert res_skip["files_deleted"] == 0
    assert f_extra_tx.exists()
    assert f_raw.exists()
    assert f_thumb.exists()

    # Now mark t01 exported -> jobfin has zero remaining active tracks
    await store.update_track("jobfin_t01", status="exported")
    res_clean = await cleanup_completed_job_staging_files(["jobfin"])
    assert res_clean["files_deleted"] >= 5
    assert not f_extra_tx.exists()
    assert not f_raw.exists()
    assert not f_thumb.exists()
    assert not f_triage_thumb.exists()
    assert not f_frame.exists()
    assert not raw_job.exists()
    # Other job and Plex export stay untouched
    assert f_other_job.exists()
    assert f_plex.exists()

