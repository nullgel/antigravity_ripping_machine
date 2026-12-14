import sqlite3
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.api import main as api_main
from backend.api.schemas import TrackResponse
from backend.core.job_store import SCHEMA_VERSION, JobStore
from backend.intelligence.gemini_matcher import IdentificationResult
from backend.services.reidentifier import (
    _apply_catalog_match,
    _apply_validated_ai_results,
    _is_track_already_ai_matched,
    reidentify_single_track,
)


async def _make_isolated_store(tmp_path):
    store = JobStore(tmp_path / "test_revert.db")
    await store.init_db()
    return store


@pytest.mark.asyncio
async def test_migration_adds_ai_match_snapshot_and_bumps_version(tmp_path):
    db_path = tmp_path / "legacy_v8.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY, disc_label TEXT, disc_type TEXT, optical_device TEXT,
            serial_number TEXT, status TEXT, progress REAL DEFAULT 0.0,
            eta_seconds INTEGER DEFAULT 0, started_at TEXT, finished_at TEXT,
            error_message TEXT, is_cleared INTEGER DEFAULT 0, read_speed_mult REAL,
            read_speed_mb REAL, duration_seconds REAL, active_profile TEXT
        );
        CREATE TABLE tracks (
            id TEXT PRIMARY KEY, job_id TEXT, track_index INTEGER, duration_seconds INTEGER,
            raw_filename TEXT, raw_path TEXT, transcode_path TEXT, export_path TEXT, status TEXT,
            canonical_show TEXT, canonical_season INTEGER, canonical_episode INTEGER,
            canonical_title TEXT, second_episode INTEGER, second_title TEXT,
            media_type TEXT DEFAULT 'tv', year INTEGER, confidence REAL DEFAULT 0.0,
            reasoning TEXT, thumbnail_path TEXT, is_salvaged INTEGER DEFAULT 0,
            ai_matched INTEGER DEFAULT 0, source_file TEXT, created_at TEXT
        );
        PRAGMA user_version = 8;
        """
    )
    conn.commit()
    conn.close()

    store = JobStore(db_path)
    await store.init_db()

    conn = sqlite3.connect(db_path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(tracks)")}
    ver = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()

    assert "ai_match_snapshot" in cols
    assert ver == SCHEMA_VERSION == 9


@pytest.mark.asyncio
async def test_batch_and_single_ai_save_snapshot_and_catalog_match_resets_ai_matched(tmp_path):
    store = await _make_isolated_store(tmp_path)
    await store.create_job("job_rs4", "REGULAR_SHOW_SEASON_4_DISC_1", "DVD", "/dev/sr0")
    await store.add_track("job_rs4_t02", "job_rs4", 1, 1360, "C1_t01.mkv", str(tmp_path / "c1.mkv"))
    await store.add_track("job_rs4_t14", "job_rs4", 13, 684, "C4_t13.mkv", str(tmp_path / "c4.mkv"))
    await store.update_track("job_rs4_t02", status="staged")
    await store.update_track("job_rs4_t14", status="staged")

    t02 = await store.get_track("job_rs4_t02")
    t14 = await store.get_track("job_rs4_t14")
    t02["disc_label"] = "REGULAR_SHOW_SEASON_4_DISC_1"
    t14["disc_label"] = "REGULAR_SHOW_SEASON_4_DISC_1"

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main, "broadcast_ws", new=AsyncMock()), \
         patch.object(api_main, "emit_log", new=AsyncMock()):
        # 1. Batch AI match saves ai_match_snapshot + ai_matched=1
        batch_changes = []
        await _apply_validated_ai_results(
            [t02],
            [
                IdentificationResult(
                    track_id="job_rs4_t02",
                    show_title="Regular Show",
                    season=4,
                    episode=1,
                    episode_title="Exit 9B",
                    media_type="tv",
                    year=2010,
                    confidence=0.99,
                    reasoning="Garrett Bobby Ferguson Jr. visuals confirm S04E01.",
                    is_extra=False,
                )
            ],
            4,
            batch_changes,
            log_verb="Gemini matched Track",
        )

        # 2. Single-track AI match also saves ai_match_snapshot + ai_matched=1
        (tmp_path / "c4.mkv").write_bytes(b"video")
        single_res = IdentificationResult(
            show_title="Regular Show",
            season=4,
            episode=4,
            episode_title="Pie Contest",
            confidence=0.99,
            reasoning="Rhubarb pie dialogue confirms S04E04 authored at Track #14.",
            media_type="tv",
            year=2010,
            is_extra=False,
        )
        with patch.object(api_main.settings, "gemini_api_key", "test-key"), \
             patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 4, 1)), \
             patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=[{"season": 4, "episode": 4, "title": "Pie Contest"}])), \
             patch.object(api_main.media_analyzer, "extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch.object(api_main.media_analyzer, "extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(api_main.gemini_matcher, "match_track", new=AsyncMock(return_value=single_res)):
            await reidentify_single_track("job_rs4_t14", use_ai=True)

        saved_02 = await store.get_track("job_rs4_t02")
        saved_14 = await store.get_track("job_rs4_t14")
        assert saved_02["ai_matched"] == 1
        assert saved_02["ai_match_snapshot"]
        assert saved_14["ai_matched"] == 1
        assert saved_14["ai_match_snapshot"]
        assert _is_track_already_ai_matched(saved_02) is True
        assert _is_track_already_ai_matched(saved_14) is True

        resp_02 = TrackResponse(**saved_02)
        assert resp_02.has_ai_snapshot is True
        assert resp_02.can_revert_ai_match is False
        assert resp_02.ai_snapshot_summary == "S04E01 — Exit 9B"

        # 3. Catalog Match overwrites canonical fields and clears ai_matched=0 while keeping snapshot
        changes = []
        await _apply_catalog_match(
            saved_14,
            {
                "canonical_show": "Regular Show",
                "canonical_season": 4,
                "canonical_episode": None,
                "canonical_title": "Duplicate Play-All Track (C4_t13.mkv)",
                "second_episode": None,
                "second_title": None,
                "confidence": 0.99,
                "reasoning": "Duplicate DVD title cut detected; excluded in favor of primary track",
                "is_duplicate_cut": True,
            },
            "REGULAR_SHOW_SEASON_4_DISC_1",
            changes,
        )
        overwritten_14 = await store.get_track("job_rs4_t14")
        assert overwritten_14["ai_matched"] == 0
        assert overwritten_14["status"] == "ignored"
        assert overwritten_14["ai_match_snapshot"] == saved_14["ai_match_snapshot"]
        assert _is_track_already_ai_matched(overwritten_14) is False

        resp_14 = TrackResponse(**overwritten_14)
        assert resp_14.has_ai_snapshot is True
        assert resp_14.can_revert_ai_match is True
        assert resp_14.ai_snapshot_summary == "S04E04 — Pie Contest"


@pytest.mark.asyncio
async def test_revert_ai_match_endpoints_restore_overwritten_and_catalog_ignored_tracks(tmp_path):
    store = await _make_isolated_store(tmp_path)
    await store.create_job("job_active", "REGULAR_SHOW_SEASON_4_DISC_1", "DVD", "/dev/sr0")
    await store.add_track("job_active_t02", "job_active", 1, 1360, "C2.mkv", "/tmp/c2.mkv")
    await store.add_track("job_active_t14", "job_active", 13, 1360, "C4.mkv", "/tmp/c4.mkv")
    await store.update_track("job_active_t02", status="staged")
    await store.update_track("job_active_t14", status="staged")

    # Historical job whose ignored track should NOT be touched by a global revert
    await store.create_job("job_old", "OLD_DISC", "DVD", "/dev/sr1")
    await store.add_track("job_old_t01", "job_old", 0, 120, "extra.mkv", "/tmp/extra.mkv")

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main, "broadcast_ws", new=AsyncMock()), \
         patch.object(api_main, "emit_log", new=AsyncMock()):
        t02 = await store.get_track("job_active_t02")
        t14 = await store.get_track("job_active_t14")
        t_old = await store.get_track("job_old_t01")
        t02["disc_label"] = "REGULAR_SHOW_SEASON_4_DISC_1"
        t14["disc_label"] = "REGULAR_SHOW_SEASON_4_DISC_1"
        t_old["disc_label"] = "OLD_DISC"

        await _apply_validated_ai_results(
            [t02, t14, t_old],
            [
                IdentificationResult(
                    track_id="job_active_t02",
                    show_title="Regular Show",
                    season=4,
                    episode=2,
                    episode_title="Starter Pack",
                    media_type="tv",
                    year=2010,
                    confidence=1.0,
                    reasoning="AI Starter Pack reasoning.",
                    is_extra=False,
                ),
                IdentificationResult(
                    track_id="job_active_t14",
                    show_title="Regular Show",
                    season=4,
                    episode=4,
                    episode_title="Pie Contest",
                    media_type="tv",
                    year=2010,
                    confidence=0.99,
                    reasoning="AI Pie Contest reasoning.",
                    is_extra=False,
                ),
                IdentificationResult(
                    track_id="job_old_t01",
                    show_title="Old Show",
                    season=1,
                    episode=None,
                    episode_title="Old Extra",
                    media_type="tv",
                    year=2005,
                    confidence=0.95,
                    reasoning="AI Extra reasoning.",
                    is_extra=True,
                ),
            ],
            4,
            [],
        )
        # Ensure historical job track stays ignored/overwritten with no staged tracks on job_old
        await store.update_track("job_old_t01", canonical_title="Catalog Extra", status="ignored", ai_matched=0)

        # Simulate Catalog Match All overwriting t02 and ignoring t14
        await _apply_catalog_match(
            await store.get_track("job_active_t02"),
            {
                "canonical_show": "Regular Show",
                "canonical_season": 4,
                "canonical_episode": 99,
                "canonical_title": "Wrong Catalog Match",
                "confidence": 0.95,
                "reasoning": "Matched S04E99 via TVMaze DVD order",
            },
            "REGULAR_SHOW_SEASON_4_DISC_1",
            [],
        )
        await _apply_catalog_match(
            await store.get_track("job_active_t14"),
            {
                "canonical_show": "Regular Show",
                "canonical_season": 4,
                "canonical_episode": None,
                "canonical_title": "Duplicate Play-All Track (C4.mkv)",
                "confidence": 0.99,
                "reasoning": "Duplicate DVD title cut detected",
                "is_duplicate_cut": True,
            },
            "REGULAR_SHOW_SEASON_4_DISC_1",
            [],
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_main.app),
            base_url="http://testserver",
        ) as ac:
            res = await ac.post("/api/staging/revert-ai-match", json={"track_id": "job_active_t02"})
            assert res.status_code == 200
            assert res.json()["reverted_count"] == 1
            restored_02 = await store.get_track("job_active_t02")
            assert restored_02["canonical_episode"] == 2
            assert restored_02["canonical_title"] == "Starter Pack"
            assert restored_02["ai_matched"] == 1

            # Manual update preserves snapshot and surfaces can_revert_ai_match=True
            upd = await ac.post(
                "/api/staging/update",
                json={"track_id": "job_active_t02", "episode": 10, "episode_title": "Manual Override"},
            )
            assert upd.status_code == 200
            assert TrackResponse(**(await store.get_track("job_active_t02"))).can_revert_ai_match is True

            # Global revert restores BOTH manually edited t02 AND catalog-ignored t14, leaving job_old_t01 untouched
            rev_all = await ac.post("/api/staging/revert-ai-match", json={})
            assert rev_all.status_code == 200
            assert rev_all.json()["reverted_count"] == 2

            final_02 = await store.get_track("job_active_t02")
            final_14 = await store.get_track("job_active_t14")
            final_old = await store.get_track("job_old_t01")
            assert (final_02["canonical_episode"], final_02["canonical_title"], final_02["status"], final_02["ai_matched"]) == (2, "Starter Pack", "staged", 1)
            assert (final_14["canonical_episode"], final_14["canonical_title"], final_14["status"], final_14["ai_matched"]) == (4, "Pie Contest", "staged", 1)
            assert final_old["canonical_title"] == "Catalog Extra"

            # Bulk assign resets ai_matched=0 while keeping snapshot so revert still works afterwards
            with patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=[])):
                bulk_res = await ac.post(
                    "/api/staging/bulk_assign",
                    json={"job_id": "job_active", "media_type": "tv", "start_episode": 20, "show_title": "Regular Show", "season": 4},
                )
            assert bulk_res.status_code == 200
            bulk_02 = await store.get_track("job_active_t02")
            assert bulk_02["ai_matched"] == 0
            assert bulk_02["canonical_episode"] == 20
            assert TrackResponse(**bulk_02).can_revert_ai_match is True

            rev_job = await ac.post("/api/staging/revert-ai-match", json={"job_id": "job_active"})
            assert rev_job.status_code == 200
            assert rev_job.json()["reverted_count"] == 2
