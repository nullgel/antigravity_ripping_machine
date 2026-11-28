import pytest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from backend.api.main import app, job_store, settings, media_analyzer

client = TestClient(app)

@pytest.mark.asyncio
async def test_extract_scrub_thumbnails(tmp_path: Path):
    video_file = tmp_path / "test_ep.mkv"
    video_file.write_bytes(b"dummy mkv stream")
    thumbs_dir = tmp_path / "thumbnails"

    with patch.object(media_analyzer, "get_duration", new=AsyncMock(return_value=1200)):
        with patch("asyncio.create_subprocess_exec") as mock_exec:
            # Mock subprocess creating files
            async def fake_exec(*args, **kwargs):
                out_path = Path(args[-1])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"fake jpeg data")
                proc = AsyncMock()
                proc.communicate = AsyncMock(return_value=(b"", b""))
                return proc

            mock_exec.side_effect = fake_exec

            urls = await media_analyzer.extract_scrub_thumbnails(
                video_path=video_file,
                output_dir=thumbs_dir,
                track_id="trk_scrub_01",
                duration_sec=1200,
                count=20
            )

            assert len(urls) == 20
            assert urls[0] == "/thumbnails/trk_scrub_01_0.jpg"
            assert urls[19] == "/thumbnails/trk_scrub_01_19.jpg"
            assert (thumbs_dir / "trk_scrub_01.jpg").exists()
            assert (thumbs_dir / "trk_scrub_01_0.jpg").exists()
            assert (thumbs_dir / "trk_scrub_01_19.jpg").exists()


@pytest.mark.asyncio
async def test_get_staging_thumbnails_endpoint(tmp_path: Path):
    await job_store.init_db()
    job_id = "job_scrub_api_test"
    track_id = "track_scrub_api_test"

    thumbs_dir = settings.staging_dir / "thumbnails"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    for i in range(20):
        (thumbs_dir / f"{track_id}_{i}.jpg").write_bytes(b"thumb")

    try:
        await job_store.create_job(job_id, "SCRUB_DISC", "DVD", "/dev/sr0")
        await job_store.add_track(
            track_id=track_id,
            job_id=job_id,
            track_index=0,
            duration_sec=1440,
            raw_filename="scrub_test.mkv",
            raw_path=str(tmp_path / "raw.mkv")
        )
        await job_store.update_track(track_id, status="staged")

        # Test GET /api/staging includes thumbnails array
        res = client.get("/api/staging")
        assert res.status_code == 200
        tracks = res.json()
        target = next((t for t in tracks if t["id"] == track_id), None)
        assert target is not None
        assert target["thumbnails"] is not None
        assert len(target["thumbnails"]) == 20
        assert target["thumbnails"][0] == f"/thumbnails/{track_id}_0.jpg"

        # Test GET /api/staging/{track_id}/thumbnails
        thumb_res = client.get(f"/api/staging/{track_id}/thumbnails")
        assert thumb_res.status_code == 200
        data = thumb_res.json()
        assert data["track_id"] == track_id
        assert len(data["thumbnails"]) == 20
    finally:
        # Cleanup
        for i in range(20):
            (thumbs_dir / f"{track_id}_{i}.jpg").unlink(missing_ok=True)
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()
