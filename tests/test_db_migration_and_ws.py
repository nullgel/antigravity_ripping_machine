import asyncio
import sqlite3
import time
from unittest.mock import MagicMock

import pytest

from backend.core.job_store import SCHEMA_VERSION, JobStore


def _legacy_db(path):
    """A database as created by the very first release: no later columns, no indexes, version 0."""
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE jobs (id TEXT PRIMARY KEY, disc_label TEXT, disc_type TEXT, optical_device TEXT,
            status TEXT, progress REAL DEFAULT 0.0, eta_seconds INTEGER DEFAULT 0, started_at TEXT,
            finished_at TEXT, error_message TEXT);
        CREATE TABLE tracks (id TEXT PRIMARY KEY, job_id TEXT, track_index INTEGER, duration_seconds INTEGER,
            raw_filename TEXT, raw_path TEXT, transcode_path TEXT, export_path TEXT, status TEXT,
            canonical_show TEXT, canonical_season INTEGER, canonical_episode INTEGER, canonical_title TEXT,
            confidence REAL DEFAULT 0.0, reasoning TEXT, thumbnail_path TEXT, created_at TEXT);
        INSERT INTO jobs (id, disc_label, status) VALUES ('j1', 'OLD DISC', 'completed');
        INSERT INTO tracks (id, job_id, track_index, status, canonical_show)
            VALUES ('j1_t01', 'j1', 0, 'exported', 'Old Show');
    """)
    c.commit()
    c.close()


def _cols(path, table):
    c = sqlite3.connect(path)
    try:
        return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    finally:
        c.close()


@pytest.mark.asyncio
async def test_migration_upgrades_legacy_db_and_preserves_data(tmp_path):
    db = tmp_path / "legacy.db"
    _legacy_db(db)
    store = JobStore(db)
    await store.init_db()

    assert {"is_cleared"} <= _cols(db, "jobs")
    assert {"second_episode", "second_title", "media_type", "year", "is_salvaged", "ai_matched"} <= _cols(db, "tracks")
    c = sqlite3.connect(db)
    assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_tracks_job_id_index", "idx_tracks_status", "idx_jobs_status", "idx_jobs_disc_label"} <= names
    # existing rows survive and pick up column defaults
    assert c.execute("SELECT canonical_show, media_type, is_salvaged, ai_matched FROM tracks WHERE id='j1_t01'").fetchone() == ("Old Show", "tv", 0, 0)
    c.close()

    await store.add_track("j1_t02", "j1", 1, 1360, "salvaged_t01.mkv", "/staging/raw/j1/salvaged_t01.mkv", is_salvaged=True)
    saved_row = await store.get_track("j1_t02")
    assert saved_row is not None
    assert saved_row["is_salvaged"] == 1
    assert saved_row["ai_matched"] == 0

    from backend.api.schemas import TrackResponse
    assert TrackResponse(**saved_row).is_salvaged is True
    assert TrackResponse(**saved_row).ai_matched is False
    assert TrackResponse(**{**saved_row, "is_salvaged": None, "ai_matched": None}).is_salvaged is False
    assert TrackResponse(**{**saved_row, "ai_matched": 1}).ai_matched is True


@pytest.mark.asyncio
async def test_migration_is_idempotent(tmp_path):
    db = tmp_path / "x.db"
    store = JobStore(db)
    await store.init_db()
    await store.init_db()  # second run on an up-to-date DB must be a clean no-op
    c = sqlite3.connect(db)
    assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    c.close()


@pytest.mark.asyncio
async def test_hot_queries_use_indexes(tmp_path):
    db = tmp_path / "x.db"
    store = JobStore(db)
    await store.init_db()
    c = sqlite3.connect(db)
    plan = lambda q, a=(): " ".join(str(r[3]) for r in c.execute("EXPLAIN QUERY PLAN " + q, a))
    assert "idx_tracks_job_id_index" in plan("SELECT * FROM tracks WHERE job_id=? ORDER BY track_index", ("x",))
    assert "idx_tracks_status" in plan("SELECT * FROM tracks WHERE status IN ('staged','identified')")
    assert "idx_jobs_disc_label" in plan("SELECT * FROM jobs WHERE disc_label=?", ("x",))
    c.close()


# ---------- concurrent websocket broadcast ----------

class _FakeWS:
    def __init__(self, delay=0.0, fail=False):
        self.delay, self.fail, self.sent = delay, fail, []

    async def send_json(self, msg):
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("closed")
        self.sent.append(msg)


@pytest.mark.asyncio
async def test_broadcast_is_concurrent_and_prunes_dead_clients(monkeypatch):
    from backend.api import main

    fast, dead = _FakeWS(), _FakeWS(fail=True)
    stalled = [_FakeWS(delay=5) for _ in range(3)]  # each hits the 1s timeout
    clients = {fast, dead, *stalled}
    monkeypatch.setattr(main, "connected_clients", clients)

    t = time.perf_counter()
    await main.broadcast_ws("ping", {"n": 1})
    elapsed = time.perf_counter() - t

    assert fast.sent == [{"type": "ping", "data": {"n": 1}}]
    assert elapsed < 2.0, f"3 stalled clients should cost ~1s total, not 3s (took {elapsed:.1f}s)"
    assert dead not in clients and all(s not in clients for s in stalled)
    assert fast in clients


def test_probe_video_size(monkeypatch):
    from backend.api import main

    fake = MagicMock(stdout='{"streams":[{"width":1920,"height":1080}]}')
    monkeypatch.setattr(main.subprocess, "run", lambda *a, **k: fake)
    assert main._probe_video_size("/x.mkv") == (1920, 1080)
    fake.stdout = '{"streams":[]}'
    assert main._probe_video_size("/x.mkv") == (0, 0)
