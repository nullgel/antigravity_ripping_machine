from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api.main import app, job_store, settings

client = TestClient(app)


@pytest.mark.asyncio
async def test_staging_series_progress_tracks_staged_exported_library_and_missing(tmp_path: Path):
    await job_store.init_db()
    job_staged_1 = "job_sp_ab_1"
    job_staged_2 = "job_sp_ab_2"
    job_exported = "job_sp_ab_exp"
    job_movie = "job_sp_movie"

    fake_show = {
        "id": 1919,
        "title": "The Angry Beavers",
        "year": 1997,
        "episodes": [
            {"season": 1, "episode": 1, "title": "Born to Be Beavers", "runtime": 12},
            {"season": 1, "episode": 2, "title": "Up All Night", "runtime": 12},
            {"season": 1, "episode": 3, "title": "A Dam Too Far", "runtime": 12},
            {"season": 2, "episode": 1, "title": "Beaver Fever", "runtime": 12},
            {"season": 2, "episode": 2, "title": "Same Time Last Week", "runtime": 12},
        ],
    }

    # On-disk Plex library already has S01E01-E02
    lib_season1 = tmp_path / "Television" / "The Angry Beavers (1997)" / "Season 01"
    lib_season1.mkdir(parents=True, exist_ok=True)
    (lib_season1 / "The Angry Beavers - S01E01-E02 - Born to Be Beavers & Up All Night.mkv").write_bytes(b"0")

    try:
        await job_store.create_job(job_staged_1, "AB_D1", "DVD", "/dev/sr0")
        await job_store.create_job(job_staged_2, "AB_D2", "DVD", "/dev/sr0")
        await job_store.create_job(job_exported, "AB_EXP", "DVD", "/dev/sr0")
        await job_store.create_job(job_movie, "SOME_MOVIE", "BD", "/dev/sr0")

        # Staged S01E01+E02 (2-part: E01 overlaps Plex library; E03 duplicated twice; S02E01 exported in DB; S02E02 missing)
        for tid, jid, tidx, s_num, e_num, e2, title, status in [
            ("sp_t1", job_staged_1, 0, 1, 1, 2, "Born to Be Beavers", "staged"),
            ("sp_t2", job_staged_1, 1, 1, 3, None, "A Dam Too Far", "staged"),
            ("sp_t3", job_staged_2, 0, 1, 3, None, "A Dam Too Far", "staged"),
            ("sp_t4", job_exported, 0, 2, 1, None, "Beaver Fever", "exported"),
            ("sp_mov", job_movie, 0, 1, None, None, "Some Film", "staged"),
        ]:
            await job_store.add_track(
                track_id=tid,
                job_id=jid,
                track_index=tidx,
                duration_sec=1400,
                raw_filename=f"{tid}.mkv",
                raw_path=str(tmp_path / f"{tid}.mkv"),
            )
            await job_store.update_track(
                tid,
                canonical_show="Some Film" if tid == "sp_mov" else "The Angry Beavers",
                canonical_season=s_num,
                canonical_episode=e_num,
                second_episode=e2,
                canonical_title=title,
                media_type="movie" if tid == "sp_mov" else "tv",
                status=status,
            )

        staged_only = [
            await job_store.get_track("sp_t1"),
            await job_store.get_track("sp_t2"),
            await job_store.get_track("sp_t3"),
            await job_store.get_track("sp_mov"),
        ]
        staged_only[0]["disc_label"] = "AB_D1"
        staged_only[1]["disc_label"] = "AB_D1"
        staged_only[2]["disc_label"] = "AB_D2"
        staged_only[3]["disc_label"] = "SOME_MOVIE"

        async def _fake_search(q: str):
            if "beavers" in q.lower():
                return fake_show
            return None

        with patch.object(job_store, "get_staged_tracks", new=AsyncMock(return_value=staged_only)), \
             patch.object(settings, "media_dir", tmp_path), \
             patch("backend.api.main.metadata_fetcher.search_show", side_effect=_fake_search):
            res = client.get("/api/staging/series-progress")
            assert res.status_code == 200
            data = res.json()

        assert len(data) == 1
        ab = data[0]
        assert ab["show_title"] == "The Angry Beavers"
        assert ab["year"] == 1997
        assert ab["disc_count"] == 2
        assert ab["total_episodes"] == 5
        assert ab["staged_episodes"] == 3        # S01E01, S01E02, S01E03
        assert ab["library_episodes"] == 3       # S01E01, S01E02 (Plex dir) + S02E01 (DB exported)
        assert ab["library_only_episodes"] == 1  # S02E01 only
        assert ab["covered_episodes"] == 4       # S01E01..03 + S02E01 (no double-counting S01E01-E02!)
        assert ab["missing_episodes"] == 1       # S02E02
        assert ab["duplicate_episodes"] == 1     # S01E03 appears on AB_D1 and AB_D2

        s1, s2 = ab["seasons"]
        assert s1["season"] == 1
        assert [e["status"] for e in s1["episodes"]] == [
            "staged_and_library",
            "staged_and_library",
            "duplicate",
        ]
        assert s1["episodes"][2]["disc_labels"] == ["AB_D1", "AB_D2"]

        assert s2["season"] == 2
        assert [e["status"] for e in s2["episodes"]] == ["library", "missing"]
    finally:
        async with job_store.get_connection() as db:
            await db.execute(
                "DELETE FROM tracks WHERE job_id IN (?, ?, ?, ?)",
                (job_staged_1, job_staged_2, job_exported, job_movie),
            )
            await db.execute(
                "DELETE FROM jobs WHERE id IN (?, ?, ?, ?)",
                (job_staged_1, job_staged_2, job_exported, job_movie),
            )
            await db.execute(
                "DELETE FROM system_state WHERE key = 'series_progress_pinned_shows'"
            )
            await db.commit()


@pytest.mark.asyncio
async def test_staging_series_progress_empty_when_only_movies():
    await job_store.init_db()
    async with job_store.get_connection() as db:
        await db.execute("DELETE FROM system_state WHERE key = 'series_progress_pinned_shows'")
        await db.commit()
    with patch.object(
        job_store,
        "get_staged_tracks",
        new=AsyncMock(return_value=[{"id": "m1", "media_type": "movie", "canonical_show": "Heat"}]),
    ):
        res = client.get("/api/staging/series-progress")
        assert res.status_code == 200
        assert res.json() == []


@pytest.mark.asyncio
async def test_series_progress_auto_pins_and_dismiss_guard(tmp_path: Path):
    from backend.api import main as api_main
    from backend.core.job_store import JobStore

    store = JobStore(tmp_path / "pinned_tracker.db")
    await store.init_db()

    fake_show = {
        "id": 999,
        "title": "Futurama",
        "year": 1999,
        "episodes": [
            {"season": 1, "episode": 1, "title": "Space Pilot 3000", "runtime": 22},
            {"season": 1, "episode": 2, "title": "The Series Has Landed", "runtime": 22},
        ],
    }

    staged_track = {
        "id": "fut_t1",
        "job_id": "fut_j1",
        "track_index": 0,
        "canonical_show": "Futurama",
        "canonical_season": 1,
        "canonical_episode": 1,
        "media_type": "tv",
        "disc_label": "FUT_S1D1",
        "status": "staged",
    }

    async def _fake_search(q: str):
        return fake_show if "futurama" in q.lower() else None

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "media_dir", tmp_path),
        patch.object(api_main.metadata_fetcher, "search_show", side_effect=_fake_search),
    ):
        # 1. While staged: appears with can_dismiss=False and auto-pins itself
        with patch.object(store, "get_staged_tracks", new=AsyncMock(return_value=[staged_track])):
            res = client.get("/api/staging/series-progress")
            assert res.status_code == 200
            data = res.json()
            assert len(data) == 1
            assert data[0]["show_title"] == "Futurama"
            assert data[0]["staged_episodes"] == 1
            assert data[0]["can_dismiss"] is False

            # Dismiss while tracks are still staged must fail with 409
            d_blocked = client.post("/api/staging/series-progress/dismiss", json={"show_title": "Futurama"})
            assert d_blocked.status_code == 409

        # 2. Simulate all tracks approved into Plex (complete series, 0 staged)
        lib_dir = tmp_path / "Television" / "Futurama (1999)" / "Season 01"
        lib_dir.mkdir(parents=True, exist_ok=True)
        (lib_dir / "Futurama - S01E01 - Space Pilot 3000.mkv").write_bytes(b"0")
        (lib_dir / "Futurama - S01E02 - The Series Has Landed.mkv").write_bytes(b"0")

        with patch.object(store, "get_staged_tracks", new=AsyncMock(return_value=[])):
            res2 = client.get("/api/staging/series-progress")
            assert res2.status_code == 200
            data2 = res2.json()
            assert len(data2) == 1
            assert data2[0]["show_title"] == "Futurama"
            assert data2[0]["staged_episodes"] == 0
            assert data2[0]["library_episodes"] == 2
            assert data2[0]["missing_episodes"] == 0
            assert data2[0]["can_dismiss"] is True

            # 3. Manual dismiss now succeeds and removes the card
            d_ok = client.post("/api/staging/series-progress/dismiss", json={"show_title": "Futurama"})
            assert d_ok.status_code == 200

            res3 = client.get("/api/staging/series-progress")
            assert res3.status_code == 200
            assert res3.json() == []


@pytest.mark.asyncio
async def test_library_shows_and_manual_track_endpoint(tmp_path: Path):
    from backend.api import main as api_main
    from backend.core.job_store import JobStore
    from backend.intelligence.file_organizer import FileOrganizer

    store = JobStore(tmp_path / "lib_shows.db")
    await store.init_db()
    await store.create_job("job_exp_db", "SEINFELD_S1", "DVD", "/dev/sr0")
    await store.add_track("trk_exp_db", "job_exp_db", 0, 1300, "s01e01.mkv", str(tmp_path / "s01e01.mkv"))
    await store.update_track(
        "trk_exp_db",
        canonical_show="Seinfeld",
        canonical_season=1,
        canonical_episode=1,
        canonical_title="The Seinfeld Chronicles",
        media_type="tv",
        year=1989,
        status="exported",
    )

    (tmp_path / "Television" / "Community (2009)").mkdir(parents=True, exist_ok=True)

    fake_plex_shows = [
        {"title": "Parks and Recreation", "year": 2009, "section_title": "TV Shows", "rating_key": "7806"},
        {"title": "Community", "year": 2009, "section_title": "TV Shows", "rating_key": "11085"},
    ]

    fake_parks = {
        "id": 8592,
        "title": "Parks and Recreation",
        "year": 2009,
        "episodes": [{"season": 1, "episode": 1, "title": "Pilot", "runtime": 22}],
    }

    fake_plex_svc = AsyncMock()
    fake_plex_svc.list_tv_shows = AsyncMock(return_value=fake_plex_shows)
    fake_plex_svc.check_shows_ordering = AsyncMock(return_value={})
    organizer = FileOrganizer(media_dir=tmp_path, plex_url="http://plex.local:32400", plex_token="tok")

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "media_dir", tmp_path),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "plex_ordering_service", fake_plex_svc),
        patch.object(api_main.metadata_fetcher, "search_show", new=AsyncMock(return_value=fake_parks)),
    ):
        res_list = client.get("/api/staging/series-progress/library-shows")
        assert res_list.status_code == 200
        items = res_list.json()
        assert [i["title"] for i in items] == ["Community", "Parks and Recreation", "Seinfeld"]
        assert all(i["already_tracked"] is False for i in items)

        res_track = client.post(
            "/api/staging/series-progress/track",
            json={"show_title": "Parks and Recreation", "year": 2009},
        )
        assert res_track.status_code == 200
        assert res_track.json()["show_title"] == "Parks and Recreation"

        res_list2 = client.get("/api/staging/series-progress/library-shows")
        by_title = {i["title"]: i for i in res_list2.json()}
        assert by_title["Parks and Recreation"]["already_tracked"] is True
        assert by_title["Community"]["already_tracked"] is False

        res_prog = client.get("/api/staging/series-progress")
        assert res_prog.status_code == 200
        prog = res_prog.json()
        assert len(prog) == 1
        assert prog[0]["show_title"] == "Parks and Recreation"
        assert prog[0]["can_dismiss"] is True


@pytest.mark.asyncio
async def test_series_progress_skips_unmatched_transcoding_placeholders(tmp_path: Path):
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.core.job_store import JobStore
    from backend.intelligence.file_organizer import FileOrganizer

    client = TestClient(api_main.app)
    store = JobStore(tmp_path / "transcoding_filter.db")
    await store.init_db()

    # Job 1: still transcoding, un-AI-matched placeholder -> must be hidden from series progress
    await store.create_job("job_tx", "SIMPSONS_S11_D4", "DVD", "/dev/sr3")
    await store.update_job("job_tx", status="transcoding")
    await store.add_track("trk_tx", "job_tx", 0, 1355, "B9_t04.mkv", str(tmp_path / "b9.mkv"))
    await store.update_track(
        "trk_tx",
        status="staged",
        canonical_show="The Simpsons",
        canonical_season=12,
        canonical_episode=1,
        canonical_title="Treehouse of Horror XI",
        ai_matched=0,
    )

    # Job 2: completed job -> must appear in series progress
    await store.create_job("job_done", "SIMPSONS_S11_D1", "DVD", "/dev/sr0")
    await store.update_job("job_done", status="completed")
    await store.add_track("trk_done", "job_done", 0, 1355, "B1_t00.mkv", str(tmp_path / "b1.mkv"))
    await store.update_track(
        "trk_done",
        status="staged",
        canonical_show="The Simpsons",
        canonical_season=11,
        canonical_episode=1,
        canonical_title="Beyond Blunderdome",
        ai_matched=1,
    )

    fake_simpsons = {
        "title": "The Simpsons",
        "year": 1989,
        "episodes": [
            {"season": 11, "episode": 1, "title": "Beyond Blunderdome", "runtime": 23},
            {"season": 12, "episode": 1, "title": "Treehouse of Horror XI", "runtime": 23},
        ],
    }

    fake_plex_svc = AsyncMock()
    fake_plex_svc.check_shows_ordering = AsyncMock(return_value={})
    organizer = FileOrganizer(media_dir=tmp_path, plex_url="http://plex.local:32400", plex_token="tok")

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "media_dir", tmp_path),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "plex_ordering_service", fake_plex_svc),
        patch.object(api_main.metadata_fetcher, "search_show", new=AsyncMock(return_value=fake_simpsons)),
    ):
        res = client.get("/api/staging/series-progress")
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        by_season = {s["season"]: s for s in data[0]["seasons"]}
        assert by_season[11]["staged_episodes"] == 1
        assert by_season[12]["staged_episodes"] == 0


@pytest.mark.asyncio
async def test_series_progress_flags_dropped_frames_and_clears_when_checked(tmp_path: Path):
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.api.routers import staging as staging_router
    from backend.core.job_store import JobStore
    from backend.intelligence.file_organizer import FileOrganizer

    tx_dir = tmp_path / "transcoded"
    tx_dir.mkdir(parents=True)
    salv_file = tx_dir / "job_s18_salvaged_t04_h265.mkv"
    salv_file.write_bytes(b"video-data")

    store = JobStore(tmp_path / "dropped_frames_sp.db")
    await store.init_db()
    await store.create_job("job_s18", "SIMPSONS_SEASON_18_D4", "DVD", "/dev/sr4")
    await store.update_job("job_s18", status="completed")
    await store.add_track("trk_s18e22", "job_s18", 4, 1305, "salvaged_t04.mkv", "", is_salvaged=True)
    await store.update_track(
        "trk_s18e22",
        status="staged",
        transcode_path=str(salv_file),
        canonical_show="The Simpsons",
        canonical_season=18,
        canonical_episode=22,
        canonical_title="You Kent Always Say What You Want",
        ai_matched=1,
        frames_checked=0,
    )

    fake_simpsons = {
        "title": "The Simpsons",
        "year": 1989,
        "episodes": [
            {"season": 18, "episode": 21, "title": "24 Minutes", "runtime": 22},
            {"season": 18, "episode": 22, "title": "You Kent Always Say What You Want", "runtime": 22},
        ],
    }

    fake_detect = AsyncMock(return_value=[
        {
            "timestamp_sec": 1198.1,
            "end_sec": 1208.5,
            "seek_sec": 1194,
            "timestamp_label": "19:58",
            "duration_dropped_sec": 1.8,
            "count": 5,
            "source": "pts_gap",
            "detail": "5 frame drops (~1.8s lost)",
        }
    ])
    fake_plex_svc = AsyncMock()
    fake_plex_svc.check_shows_ordering = AsyncMock(return_value={})
    organizer = FileOrganizer(media_dir=tmp_path, plex_url="http://plex.local:32400", plex_token="tok")

    staging_router._PLAYBACK_ANOMALY_CACHE.clear()
    client = TestClient(api_main.app)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", tmp_path),
        patch.object(api_main.settings, "media_dir", tmp_path),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "plex_ordering_service", fake_plex_svc),
        patch.object(api_main.metadata_fetcher, "search_show", new=AsyncMock(return_value=fake_simpsons)),
        patch.object(api_main.media_analyzer, "detect_playback_anomalies", fake_detect),
    ):
        res = client.get("/api/staging/series-progress")
        assert res.status_code == 200
        show = res.json()[0]
        assert show["dropped_frame_episodes"] == 1
        s18 = {s["season"]: s for s in show["seasons"]}[18]
        assert s18["dropped_frame_episodes"] == 1
        ep22 = {e["episode"]: e for e in s18["episodes"]}[22]
        assert ep22["status"] == "dropped_frames"
        assert ep22["has_dropped_frames"] is True
        assert ep22["staged_track_ids"] == ["trk_s18e22"]
        assert "19:58" in ep22["anomaly_summary"]

        # Once frames_checked=1, status clears back to 'staged' and count returns to 0
        await store.update_track("trk_s18e22", frames_checked=1)
        res2 = client.get("/api/staging/series-progress")
        assert res2.status_code == 200
        show2 = res2.json()[0]
        assert show2["dropped_frame_episodes"] == 0
        s18_2 = {s["season"]: s for s in show2["seasons"]}[18]
        assert s18_2["dropped_frame_episodes"] == 0
        ep22_2 = {e["episode"]: e for e in s18_2["episodes"]}[22]
        assert ep22_2["status"] == "staged"
        assert ep22_2["has_dropped_frames"] is False
        assert ep22_2["staged_track_ids"] == ["trk_s18e22"]
