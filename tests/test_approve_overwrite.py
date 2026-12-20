import pytest
import httpx
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.file_organizer import FileOrganizer


async def _setup_test_env(tmp_path: Path):
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = tmp_path / "staging"
    staging_dir.mkdir(parents=True, exist_ok=True)

    job_store = JobStore(tmp_path / "test_overwrite.db")
    await job_store.init_db()
    organizer = FileOrganizer(media_dir=media_dir)
    return media_dir, staging_dir, job_store, organizer


@pytest.mark.asyncio
async def test_single_track_approve_detects_existing_and_allows_overwrite(tmp_path: Path):
    media_dir, staging_dir, job_store, organizer = await _setup_test_env(tmp_path)

    src = staging_dir / "s01e01.mkv"
    new_bytes = b"new-transcoded-episode-content-123456"
    src.write_bytes(new_bytes)

    job_id = "job_single_ow"
    track_id = "trk_single_ow"
    await job_store.create_job(job_id, "TEST_SHOW_D1", "DVD", "/dev/sr0")
    await job_store.add_track(
        track_id=track_id,
        job_id=job_id,
        track_index=0,
        duration_sec=680,
        raw_filename="s01e01.mkv",
        raw_path=str(src),
    )
    await job_store.update_track(
        track_id,
        transcode_path=str(src),
        status="staged",
        media_type="tv",
        canonical_show="Regular Show",
        canonical_season=1,
        canonical_episode=1,
        canonical_title="The Power",
    )

    dest = organizer.build_destination_path(
        show_title="Regular Show",
        season=1,
        episode=1,
        episode_title="The Power",
        media_type="tv",
        disc_type="DVD",
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    old_bytes = b"old-content"
    dest.write_bytes(old_bytes)

    with (
        patch.object(api_main, "job_store", job_store),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
        patch.object(api_main.settings, "plex_refresh_on_export", False),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_main.app),
            base_url="http://test",
        ) as client:
            res_conflict = await client.post("/api/staging/approve", json={"track_id": track_id})
            assert res_conflict.status_code == 409
            body = res_conflict.json()
            assert body["status"] == "overwrite_confirmation_required"
            assert body["total_tracks"] == 1
            assert body["non_conflicting_count"] == 0
            assert len(body["conflicts"]) == 1
            conflict = body["conflicts"][0]
            assert conflict["track_id"] == track_id
            assert conflict["disc_label"] == "TEST_SHOW_D1"
            assert conflict["existing_size_bytes"] == len(old_bytes)
            assert conflict["new_size_bytes"] == len(new_bytes)
            assert conflict["destination"] == "Television/Regular Show/Season 01/Regular Show - S01E01 - The Power.mkv"

            # Existing destination untouched and track remains staged
            assert dest.read_bytes() == old_bytes
            assert src.exists()
            staged = await job_store.get_staged_tracks()
            assert [t["id"] for t in staged] == [track_id]

            # Explicit overwrite succeeds
            res_ok = await client.post(
                "/api/staging/approve",
                json={"track_id": track_id, "overwrite_existing": True},
            )
            assert res_ok.status_code == 200
            assert res_ok.json()["status"] == "exported"
            assert dest.read_bytes() == new_bytes
            assert await job_store.get_staged_tracks() == []


@pytest.mark.asyncio
async def test_bulk_approve_conflict_selective_and_accept_all(tmp_path: Path):
    media_dir, staging_dir, job_store, organizer = await _setup_test_env(tmp_path)

    job_id = "job_bulk_ow"
    await job_store.create_job(job_id, "TEST_SHOW_D2", "DVD", "/dev/sr0")

    specs = [
        ("trk_1", 0, 1, "Ep One", b"new-ep1-data", True, b"old-ep1"),
        ("trk_2", 1, 2, "Ep Two", b"new-ep2-data", True, b"old-ep2"),
        ("trk_3", 2, 3, "Ep Three", b"new-ep3-data", False, None),
    ]
    dests = {}
    srcs = {}

    for tid, idx, ep, title, new_bytes, preexist, old_bytes in specs:
        src = staging_dir / f"{tid}.mkv"
        src.write_bytes(new_bytes)
        srcs[tid] = src
        await job_store.add_track(
            track_id=tid,
            job_id=job_id,
            track_index=idx,
            duration_sec=680,
            raw_filename=f"{tid}.mkv",
            raw_path=str(src),
        )
        await job_store.update_track(
            tid,
            transcode_path=str(src),
            status="staged",
            media_type="tv",
            canonical_show="Regular Show",
            canonical_season=2,
            canonical_episode=ep,
            canonical_title=title,
        )
        dest = organizer.build_destination_path(
            show_title="Regular Show",
            season=2,
            episode=ep,
            episode_title=title,
            media_type="tv",
            disc_type="DVD",
        )
        dests[tid] = dest
        if preexist:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(old_bytes)

    with (
        patch.object(api_main, "job_store", job_store),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
        patch.object(api_main.settings, "plex_refresh_on_export", False),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_main.app),
            base_url="http://test",
        ) as client:
            # 1. Initial bulk approve returns 409 without moving ANY files (including trk_3)
            res_409 = await client.post("/api/staging/approve_all", json={"job_id": job_id})
            assert res_409.status_code == 409
            body = res_409.json()
            assert body["status"] == "overwrite_confirmation_required"
            assert body["total_tracks"] == 3
            assert body["non_conflicting_count"] == 1
            assert {c["track_id"] for c in body["conflicts"]} == {"trk_1", "trk_2"}
            assert not dests["trk_3"].exists()
            assert dests["trk_1"].read_bytes() == b"old-ep1"
            assert dests["trk_2"].read_bytes() == b"old-ep2"

            # 2. Selective overwrite: overwrite trk_1 + export non-conflicting trk_3, skip trk_2
            res_sel = await client.post(
                "/api/staging/approve_all",
                json={
                    "job_id": job_id,
                    "overwrite_track_ids": ["trk_1"],
                    "skip_existing": True,
                },
            )
            assert res_sel.status_code == 200
            sel_body = res_sel.json()
            assert sel_body["status"] == "completed"
            assert sel_body["exported_count"] == 2
            assert sel_body["skipped_existing_count"] == 1
            assert dests["trk_1"].read_bytes() == b"new-ep1-data"
            assert dests["trk_3"].read_bytes() == b"new-ep3-data"
            assert dests["trk_2"].read_bytes() == b"old-ep2"
            staged = await job_store.get_staged_tracks()
            assert [t["id"] for t in staged] == ["trk_2"]

            # 3. Skip all existing leaves trk_2 untouched and returns skipped_existing
            res_skip = await client.post(
                "/api/staging/approve_all",
                json={
                    "job_id": job_id,
                    "overwrite_track_ids": [],
                    "skip_existing": True,
                },
            )
            assert res_skip.status_code == 200
            skip_body = res_skip.json()
            assert skip_body["status"] == "skipped_existing"
            assert skip_body["exported_count"] == 0
            assert skip_body["skipped_existing_count"] == 1
            assert dests["trk_2"].read_bytes() == b"old-ep2"
            assert [t["id"] for t in await job_store.get_staged_tracks()] == ["trk_2"]

            # 4. Accept all overwritesRemaining trk_2
            res_all = await client.post(
                "/api/staging/approve_all",
                json={"job_id": job_id, "overwrite_existing": True},
            )
            assert res_all.status_code == 200
            all_body = res_all.json()
            assert all_body["status"] == "completed"
            assert all_body["exported_count"] == 1
            assert dests["trk_2"].read_bytes() == b"new-ep2-data"
            assert await job_store.get_staged_tracks() == []


@pytest.mark.asyncio
async def test_movie_bd_rerip_triggers_overwrite_instead_of_bd_suffix(tmp_path: Path):
    media_dir, staging_dir, job_store, organizer = await _setup_test_env(tmp_path)

    movies_dir = media_dir / "Movies"
    movies_dir.mkdir(parents=True, exist_ok=True)
    existing_dest = movies_dir / "Apollo 13 (1995).mkv"
    old_bytes = b"old-apollo-13-content"
    existing_dest.write_bytes(old_bytes)
    bd_suffix_dest = movies_dir / "Apollo 13 (1995) - BD.mkv"

    src = staging_dir / "apollo13_rerip.mkv"
    new_bytes = b"new-apollo-13-rerip-content"
    src.write_bytes(new_bytes)

    job_id = "job_apollo_bd_ow"
    track_id = "trk_apollo_bd_ow"
    await job_store.create_job(job_id, "APOLLO_13", "BD", "/dev/sr6")
    await job_store.add_track(
        track_id=track_id,
        job_id=job_id,
        track_index=0,
        duration_sec=8400,
        raw_filename="apollo13_rerip.mkv",
        raw_path=str(src),
    )
    await job_store.update_track(
        track_id,
        transcode_path=str(src),
        status="staged",
        media_type="movie",
        canonical_show="Apollo 13",
        canonical_title="Apollo 13",
        year=1995,
    )

    with (
        patch.object(api_main, "job_store", job_store),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
        patch.object(api_main.settings, "plex_refresh_on_export", False),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_main.app),
            base_url="http://test",
        ) as client:
            res_single = await client.post("/api/staging/approve", json={"track_id": track_id})
            assert res_single.status_code == 409
            single_body = res_single.json()
            assert single_body["status"] == "overwrite_confirmation_required"
            assert single_body["conflicts"][0]["destination"] == "Movies/Apollo 13 (1995).mkv"
            assert not bd_suffix_dest.exists()
            assert existing_dest.read_bytes() == old_bytes

            res_bulk = await client.post("/api/staging/approve_all", json={"job_id": job_id})
            assert res_bulk.status_code == 409
            bulk_body = res_bulk.json()
            assert bulk_body["status"] == "overwrite_confirmation_required"
            assert bulk_body["conflicts"][0]["destination"] == "Movies/Apollo 13 (1995).mkv"
            assert not bd_suffix_dest.exists()

            res_ok = await client.post(
                "/api/staging/approve",
                json={"track_id": track_id, "overwrite_existing": True},
            )
            assert res_ok.status_code == 200
            assert res_ok.json()["status"] == "exported"
            assert existing_dest.read_bytes() == new_bytes
            assert not bd_suffix_dest.exists()
