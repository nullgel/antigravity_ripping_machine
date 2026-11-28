import pytest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from backend.core.job_store import JobStore
from backend.api.main import app, file_organizer

client = TestClient(app)


@pytest.mark.asyncio
async def test_staging_movie_workflow(tmp_path: Path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    file_organizer.media_dir = media_dir

    staging_file = tmp_path / "staging" / "transcoded" / "movie_track.mkv"
    staging_file.parent.mkdir(parents=True, exist_ok=True)
    staging_file.write_text("movie video data")

    staging_extra = tmp_path / "staging" / "transcoded" / "movie_extra.mkv"
    staging_extra.write_text("extra video data")

    test_db = tmp_path / "test_jobs.db"
    test_job_store = JobStore(test_db)
    await test_job_store.init_db()

    job_id = "job_movie_test"
    track_main = "track_movie_main"
    track_extra = "track_movie_extra"

    with patch("backend.api.main.job_store", test_job_store):
        try:
            await test_job_store.create_job(job_id, "DEADPOOL_DISC", "BLURAY", "/dev/sr0")
            await test_job_store.add_track(
                track_id=track_main,
                job_id=job_id,
                track_index=0,
                duration_sec=6480,
                raw_filename="deadpool.mkv",
                raw_path=str(staging_file)
            )
            await test_job_store.update_track(track_main, transcode_path=str(staging_file), status="staged")

            await test_job_store.add_track(
                track_id=track_extra,
                job_id=job_id,
                track_index=1,
                duration_sec=300,
                raw_filename="extra.mkv",
                raw_path=str(staging_extra)
            )
            await test_job_store.update_track(track_extra, transcode_path=str(staging_extra), status="staged")

            with patch("backend.api.main.broadcast_ws", new=AsyncMock()), patch("backend.api.main.emit_log", new=AsyncMock()):
                # 1. Test /api/staging/bulk_assign as movie
                res_bulk = client.post("/api/staging/bulk_assign", json={
                    "disc_label": "DEADPOOL_DISC",
                    "media_type": "movie",
                    "show_title": "Deadpool",
                    "year": 2016
                })
                assert res_bulk.status_code == 200
                assert res_bulk.json()["updated_count"] == 2

                # Verify main track was assigned as feature film and extra as special feature
                async with test_job_store.get_connection() as db:
                    async with db.execute("SELECT * FROM tracks WHERE id = ?", (track_main,)) as cur:
                        main_row = dict(await cur.fetchone())
                        assert main_row["media_type"] == "movie"
                        assert main_row["canonical_show"] == "Deadpool"
                        assert main_row["year"] == 2016
                        assert main_row["canonical_episode"] is None

                    async with db.execute("SELECT * FROM tracks WHERE id = ?", (track_extra,)) as cur:
                        extra_row = dict(await cur.fetchone())
                        assert extra_row["media_type"] == "movie"
                        assert extra_row["canonical_show"] == "Deadpool"
                        assert extra_row["year"] == 2016
                        assert "Special Feature" in extra_row["canonical_title"]

                # 2. Test /api/staging/update to edit extra title
                res_update = client.post("/api/staging/update", json={
                    "track_id": track_extra,
                    "media_type": "movie",
                    "show_title": "Deadpool",
                    "year": 2016,
                    "episode_title": "Gag Reel"
                })
                assert res_update.status_code == 200

                # 3. Test /api/staging/approve for movie
                with patch.object(file_organizer, "trigger_plex_refresh", new=AsyncMock()):
                    res_approve = client.post("/api/staging/approve", json={"track_id": track_main})
                    assert res_approve.status_code == 200
                    dest = res_approve.json()["destination"]
                    assert dest.endswith("/media/Movies/Deadpool (2016).mkv")
                    assert Path(dest).exists()

                    # Approve extra
                    res_approve_extra = client.post("/api/staging/approve", json={"track_id": track_extra})
                    assert res_approve_extra.status_code == 200
                    dest_extra = res_approve_extra.json()["destination"]
                    assert dest_extra.endswith("/media/Movies/Deadpool (2016) - Gag Reel-featurette.mkv")
                    assert Path(dest_extra).exists()
        finally:
            async with test_job_store.get_connection() as db:
                await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
                await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
                await db.commit()


@pytest.mark.asyncio
async def test_multi_version_movie_bd_and_4k_no_supersede_or_collision(tmp_path: Path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    file_organizer.media_dir = media_dir

    staging_4k = tmp_path / "staging" / "transcoded" / "200de0fd_Oppenheimer_t00.mkv"
    staging_4k.parent.mkdir(parents=True, exist_ok=True)
    staging_4k.write_text("4k uhd remux data")

    staging_bd = tmp_path / "staging" / "transcoded" / "bc0f47b9_Oppenheimer_t00_h265.mkv"
    staging_bd.write_text("bluray encode data")

    test_db = tmp_path / "test_multi_version.db"
    test_job_store = JobStore(test_db)
    await test_job_store.init_db()

    job_4k = "200de0fd"
    job_bd = "bc0f47b9"
    track_4k = "200de0fd_t01"
    track_bd = "bc0f47b9_t01"

    with patch("backend.api.main.job_store", test_job_store):
        await test_job_store.create_job(job_4k, "OPPENHEIMER", "4K", "/dev/sr7")
        await test_job_store.add_track(
            track_id=track_4k,
            job_id=job_4k,
            track_index=0,
            duration_sec=10822,
            raw_filename="Oppenheimer_t00.mkv",
            raw_path=str(staging_4k),
        )
        await test_job_store.update_track(
            track_4k,
            transcode_path=str(staging_4k),
            status="staged",
            media_type="movie",
            canonical_show="Oppenheimer",
            canonical_title="Oppenheimer",
            year=2023,
        )

        await test_job_store.create_job(job_bd, "OPPENHEIMER", "BD", "/dev/sr6")
        await test_job_store.add_track(
            track_id=track_bd,
            job_id=job_bd,
            track_index=0,
            duration_sec=10822,
            raw_filename="Oppenheimer_t00.mkv",
            raw_path=str(staging_bd),
        )
        await test_job_store.update_track(
            track_bd,
            transcode_path=str(staging_bd),
            status="staged",
            media_type="movie",
            canonical_show="Oppenheimer",
            canonical_title="Oppenheimer",
            year=2023,
        )

        with (
            patch("backend.api.main.broadcast_ws", new=AsyncMock()),
            patch("backend.api.main.emit_log", new=AsyncMock()),
            patch.object(file_organizer, "trigger_plex_refresh", new=AsyncMock()),
        ):
            # 1. Export ONLY the Blu-ray disc first: 4K staged track & file must remain untouched
            res_bd = client.post("/api/staging/approve_all", json={
                "disc_label": "OPPENHEIMER",
                "job_id": job_bd,
                "track_ids": [track_bd],
            })
            assert res_bd.status_code == 200
            assert res_bd.json()["exported_count"] == 1
            assert (media_dir / "Movies" / "Oppenheimer (2023).mkv").exists()
            assert staging_4k.exists(), "Exporting Blu-ray must not delete staged 4K file"

            async with test_job_store.get_connection() as db:
                async with db.execute("SELECT status FROM tracks WHERE id = ?", (track_4k,)) as cur:
                    row_4k = await cur.fetchone()
                    assert row_4k["status"] == "staged"

            # 2. Now export the 4K disc: must write to '- 4K.mkv' without colliding with Blu-ray
            res_4k = client.post("/api/staging/approve_all", json={
                "disc_label": "OPPENHEIMER",
                "job_id": job_4k,
                "track_ids": [track_4k],
            })
            assert res_4k.status_code == 200
            assert res_4k.json()["exported_count"] == 1
            assert (media_dir / "Movies" / "Oppenheimer (2023).mkv").exists()
            assert (media_dir / "Movies" / "Oppenheimer (2023) - 4K.mkv").exists()


@pytest.mark.asyncio
async def test_approve_all_exports_both_4k_and_bd_multi_version_movies(tmp_path: Path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    file_organizer.media_dir = media_dir

    staging_4k = tmp_path / "staging" / "transcoded" / "job4k_Oppenheimer_t00.mkv"
    staging_4k.parent.mkdir(parents=True, exist_ok=True)
    staging_4k.write_text("4k uhd remux data")

    staging_bd = tmp_path / "staging" / "transcoded" / "jobbd_Oppenheimer_t00_h265.mkv"
    staging_bd.write_text("bluray encode data")

    test_db = tmp_path / "test_approve_all_multi.db"
    test_job_store = JobStore(test_db)
    await test_job_store.init_db()

    with patch("backend.api.main.job_store", test_job_store):
        await test_job_store.create_job("job4k", "OPPENHEIMER", "4K", "/dev/sr7")
        await test_job_store.add_track("job4k_t01", "job4k", 0, 10822, "Oppenheimer_t00.mkv", str(staging_4k))
        await test_job_store.update_track(
            "job4k_t01",
            transcode_path=str(staging_4k),
            status="staged",
            media_type="movie",
            canonical_show="Oppenheimer",
            canonical_title="Oppenheimer",
            year=2023,
        )

        await test_job_store.create_job("jobbd", "OPPENHEIMER", "BD", "/dev/sr6")
        await test_job_store.add_track("jobbd_t01", "jobbd", 0, 10822, "Oppenheimer_t00.mkv", str(staging_bd))
        await test_job_store.update_track(
            "jobbd_t01",
            transcode_path=str(staging_bd),
            status="staged",
            media_type="movie",
            canonical_show="Oppenheimer",
            canonical_title="Oppenheimer",
            year=2023,
        )

        with (
            patch("backend.api.main.broadcast_ws", new=AsyncMock()),
            patch("backend.api.main.emit_log", new=AsyncMock()),
            patch.object(file_organizer, "trigger_plex_refresh", new=AsyncMock()),
        ):
            res = client.post("/api/staging/approve_all", json={})
            assert res.status_code == 200
            assert res.json()["exported_count"] == 2
            assert (media_dir / "Movies" / "Oppenheimer (2023).mkv").read_text() == "bluray encode data"
            assert (media_dir / "Movies" / "Oppenheimer (2023) - 4K.mkv").read_text() == "4k uhd remux data"

