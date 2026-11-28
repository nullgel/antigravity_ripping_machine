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

