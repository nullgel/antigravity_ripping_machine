import pytest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from backend.api.main import app, job_store

client = TestClient(app)

@pytest.mark.asyncio
async def test_discard_staged_track(tmp_path: Path):
    # Setup test file
    staging_file = tmp_path / "staging" / "transcoded" / "test_track.mkv"
    staging_file.parent.mkdir(parents=True, exist_ok=True)
    staging_file.write_text("dummy video data")

    # Insert test job and track in DB
    await job_store.init_db()
    job_id = "job_discard_test"
    track_id = "track_discard_test"
    try:
        await job_store.create_job(job_id, "TEST_DISC", "DVD", "/dev/sr0")
        await job_store.add_track(
            track_id=track_id,
            job_id=job_id,
            track_index=0,
            duration_sec=2400,
            raw_filename="test.mkv",
            raw_path=str(staging_file)
        )
        await job_store.update_track(track_id, transcode_path=str(staging_file), status="staged")

        assert staging_file.exists()

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), patch("backend.api.main.emit_log", new=AsyncMock()):
            res = client.post("/api/staging/discard", json={"track_id": track_id})
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "discarded"
            assert data["track_id"] == track_id

        # Verify file unlinked
        assert not staging_file.exists()

        # Verify DB record deleted
        async with job_store.get_connection() as db:
            async with db.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)) as cur:
                row = await cur.fetchone()
                assert row is None
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            await db.commit()
