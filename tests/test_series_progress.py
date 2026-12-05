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
            await db.commit()


@pytest.mark.asyncio
async def test_staging_series_progress_empty_when_only_movies():
    with patch.object(
        job_store,
        "get_staged_tracks",
        new=AsyncMock(return_value=[{"id": "m1", "media_type": "movie", "canonical_show": "Heat"}]),
    ):
        res = client.get("/api/staging/series-progress")
        assert res.status_code == 200
        assert res.json() == []
