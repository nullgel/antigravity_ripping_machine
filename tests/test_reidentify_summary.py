import pytest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from backend.api.main import app, job_store, compute_track_changes
from backend.intelligence.gemini_matcher import IdentificationResult

client = TestClient(app)

@pytest.mark.asyncio
async def test_reidentify_empty_staging():
    await job_store.init_db()
    with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
         patch("backend.api.main.emit_log", new=AsyncMock()), \
         patch.object(job_store, "get_staged_tracks", new=AsyncMock(return_value=[])):
        res = client.post("/api/staging/reidentify", json={})
        assert res.status_code == 200
        data = res.json()
        assert data["total_checked"] == 0
        assert data["changed_count"] == 0
        assert data["unchanged_count"] == 0
        assert data["changes"] == []

@pytest.mark.asyncio
async def test_reidentify_batch_with_changes():
    await job_store.init_db()
    job_id = "job_reid_test"
    track_id = "track_reid_test"

    test_track = {
        "id": track_id,
        "job_id": job_id,
        "disc_label": "STAR_TREK_TNG_D1",
        "track_index": 0,
        "duration_seconds": 2700,
        "raw_filename": "title_t00.mkv",
        "raw_path": "/tmp/test.mkv",
        "canonical_show": "Star Trek: The Next Generation",
        "canonical_season": 1,
        "canonical_episode": 1,
        "canonical_title": "Encounter at Farpoint (Part 1)",
        "second_episode": None,
        "second_title": None,
        "status": "staged"
    }

    mock_match = {
        "track_id": track_id,
        "confidence": 0.98,
        "canonical_show": "Star Trek: The Next Generation",
        "canonical_season": 1,
        "canonical_episode": 2,
        "canonical_title": "The Naked Now",
        "second_episode": None,
        "second_title": None,
        "reasoning": "Testing re-identification override",
        "method": "deterministic"
    }

    with patch("backend.api.main.broadcast_ws", new=AsyncMock()) as mock_ws, \
         patch("backend.api.main.emit_log", new=AsyncMock()), \
         patch.object(job_store, "get_staged_tracks", new=AsyncMock(return_value=[test_track])), \
         patch.object(job_store, "update_track", new=AsyncMock()), \
         patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
         patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
         patch("backend.api.main.metadata_fetcher.map_disc_tracks_deterministically", return_value=[mock_match]):

        res = client.post("/api/staging/reidentify", json={})
        assert res.status_code == 200
        data = res.json()
        assert data["total_checked"] == 1
        assert data["changed_count"] == 1
        assert data["unchanged_count"] == 0
        
        # Verify change details
        assert len(data["changes"]) == 1
        change = data["changes"][0]
        assert change["track_id"] == track_id
        assert change["disc_label"] == "STAR_TREK_TNG_D1"
        assert change["old"]["episode"] == 1
        assert change["new"]["episode"] == 2
        assert change["new"]["title"] == "The Naked Now"
        assert "episode" in change["changed_fields"]
        assert "title" in change["changed_fields"]

        # Verify broadcast_ws was invoked with reidentify_summary
        summary_broadcast = any(
            call.args[0] == "reidentify_summary" and call.args[1]["changed_count"] == 1
            for call in mock_ws.call_args_list
        )
        assert summary_broadcast is True

@pytest.mark.asyncio
async def test_reidentify_single_track(tmp_path: Path):
    await job_store.init_db()
    job_id = "job_reid_single"
    track_id = "track_reid_single"
    test_file = tmp_path / "test1.mkv"
    test_file.write_text("video")

    try:
        await job_store.create_job(job_id, "STAR_TREK_TNG_D2", "DVD", "/dev/sr0")
        await job_store.add_track(
            track_id=track_id,
            job_id=job_id,
            track_index=1,
            duration_sec=2700,
            raw_filename="title_t01.mkv",
            raw_path=str(test_file)
        )
        await job_store.update_track(
            track_id,
            canonical_show="Star Trek: The Next Generation",
            canonical_season=1,
            canonical_episode=3,
            canonical_title="Code of Honor",
            status="staged"
        )

        mock_match = {
            "track_id": track_id,
            "confidence": 0.95,
            "canonical_show": "Star Trek: The Next Generation",
            "canonical_season": 1,
            "canonical_episode": 3,
            "canonical_title": "Code of Honor",
            "second_episode": None,
            "second_title": None,
            "reasoning": "Confirmed accurate match",
            "method": "deterministic"
        }

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()) as mock_ws, \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[{"episode": 3, "title": "Code of Honor"}])), \
             patch("backend.api.main.metadata_fetcher.map_disc_tracks_deterministically", return_value=[mock_match]):

            res = client.post("/api/staging/reidentify", json={"track_id": track_id})
            assert res.status_code == 200
            data = res.json()
            assert data["total_checked"] == 1
            assert data["changed_count"] == 0
            assert data["unchanged_count"] == 1
            assert data["changes"] == []

            summary_broadcast = any(
                call.args[0] == "reidentify_summary" and call.args[1]["unchanged_count"] == 1
                for call in mock_ws.call_args_list
            )
            assert summary_broadcast is True
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            await db.commit()


def test_compute_track_changes_unit():
    # 1. TV Series premiere year enrichment from None should NOT register as changed
    old_tv = {
        "show": "The Critic",
        "season": 1,
        "episode": 1,
        "title": "Pilot",
        "media_type": "tv",
        "year": None,
        "status": "staged"
    }
    new_tv = {
        "show": "The Critic",
        "season": 1,
        "episode": 1,
        "title": "Pilot",
        "media_type": "tv",
        "year": 1994,
        "status": "staged"
    }
    assert compute_track_changes(old_tv, new_tv) == []

    # 2. Curly quotes vs straight quotes and whitespace normalization
    old_quotes = {
        "show": "Home Movies",
        "season": 1,
        "episode": 1,
        "title": "Get Away From My Mom",
        "media_type": "tv",
        "status": "staged"
    }
    new_quotes = {
        "show": "Home Movies",
        "season": 1,
        "episode": 1,
        "title": "Get  Away From My Mom",
        "media_type": "tv",
        "status": "staged"
    }
    assert compute_track_changes(old_quotes, new_quotes) == []

    # 3. True change in episode and title
    new_diff_ep = dict(old_tv, episode=2, title="Miserable")
    assert sorted(compute_track_changes(old_tv, new_diff_ep)) == ["episode", "title"]

    # 4. Status change (e.g. staged to ignored)
    new_ignored = dict(old_tv, status="ignored")
    assert compute_track_changes(old_tv, new_ignored) == ["status"]

    # 5. Media type change (e.g. TV to Movie)
    movie_track = dict(old_tv, media_type="movie", season=None, episode=None)
    assert sorted(compute_track_changes(old_tv, movie_track)) == ["episode", "media_type", "season"]

    # 6. Movie release year change
    old_movie = {"show": "Serenity", "media_type": "movie", "year": 2005, "status": "staged"}
    new_movie = {"show": "Serenity", "media_type": "movie", "year": 2006, "status": "staged"}
    assert compute_track_changes(old_movie, new_movie) == ["year"]


@pytest.mark.asyncio
async def test_reidentify_all_ai_with_year_enrichment():
    await job_store.init_db()
    job_id = "job_reid_ai_year"
    track_id = "track_reid_ai_year"

    test_track = {
        "id": track_id,
        "job_id": job_id,
        "disc_label": "THE_CRITIC_D1",
        "track_index": 0,
        "duration_seconds": 1320,
        "raw_filename": "title_t00.mkv",
        "raw_path": "/tmp/test.mkv",
        "canonical_show": "The Critic",
        "canonical_season": 1,
        "canonical_episode": 1,
        "canonical_title": "Pilot",
        "second_episode": None,
        "second_title": None,
        "media_type": "tv",
        "year": None,
        "status": "staged"
    }

    ai_match = IdentificationResult(
        track_id=track_id,
        show_title="The Critic",
        season=1,
        episode=1,
        episode_title="Pilot",
        confidence=0.99,
        media_type="tv",
        year=1994,
        reasoning="Matched Pilot exactly"
    )

    with patch("backend.api.main.broadcast_ws", new=AsyncMock()) as mock_ws, \
         patch("backend.api.main.emit_log", new=AsyncMock()), \
         patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
         patch.object(job_store, "get_staged_tracks", new=AsyncMock(return_value=[test_track])), \
         patch.object(job_store, "update_track", new=AsyncMock()) as mock_update, \
         patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
         patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
         patch("backend.api.main.gemini_matcher.match_tracks_batch", new=AsyncMock(return_value=[ai_match])):

        res = client.post("/api/staging/reidentify", json={"use_ai": True})
        assert res.status_code == 200
        data = res.json()
        assert data["total_checked"] == 1
        assert data["changed_count"] == 0
        assert data["unchanged_count"] == 1
        assert data["changes"] == []

        # Confirm update_track was called to save year=1994 in DB without reporting false change
        mock_update.assert_awaited_once()
        _, kwargs = mock_update.call_args
        assert kwargs["year"] == 1994


@pytest.mark.asyncio
async def test_gemini_matcher_handles_none_episode_summary_and_runtime():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from backend.api.main import _is_skipped_playall_or_unlinked_dup
    from backend.intelligence.gemini_matcher import GeminiMatcher
    from backend.intelligence.metadata_fetcher import MetadataFetcher

    # 1. MetadataFetcher normalizes None summary/runtime fields from TVMaze
    fetcher = MetadataFetcher()
    show_info = fetcher._build_show_info({
        "id": 999,
        "name": "The Ren & Stimpy Show",
        "premiered": "1991-08-11",
        "summary": None,
        "type": "Animation",
        "genres": ["Comedy"],
        "_embedded": {
            "episodes": [
                {"season": 1, "number": 3, "name": "Robin Höek", "summary": None, "runtime": None},
                {"season": 2, "number": 1, "name": "In the Army", "summary": None, "runtime": 25},
            ]
        },
    })
    assert show_info["summary"] == ""
    assert show_info["episodes"][0]["summary"] == ""
    assert show_info["episodes"][0]["runtime"] == 0

    # 2. GeminiMatcher methods tolerate raw None values in canonical_episodes and subtitles_sample
    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    matcher.client = mock_client

    raw_eps = [
        {"season": 1, "episode": 3, "title": "Robin Höek", "summary": None, "runtime": None},
        {"season": 2, "episode": 1, "title": "In the Army", "summary": None, "runtime": 25},
    ]

    mock_client.models.generate_content.return_value = SimpleNamespace(
        text='[{"track_id": "t1", "media_type": "tv", "show_title": "The Ren & Stimpy Show", '
             '"season": 2, "episode": 1, "episode_title": "In the Army", "confidence": 0.80, '
             '"is_multi_segment": false, "reasoning": "Matched multi-season disc"}]'
    )
    batch_res = await matcher.match_tracks_batch(
        show_hint="The Ren & Stimpy Show",
        season_hint=1,
        tracks=[{"track_id": "t1", "track_index": 0, "duration_seconds": 1320, "subtitles_sample": None}],
        canonical_episodes=raw_eps,
    )
    assert len(batch_res) == 1
    assert batch_res[0].season == 2  # Not clamped back to season 1 on multi-season catalog

    mock_client.models.generate_content.return_value = SimpleNamespace(
        text='{"media_type": "movie", "show_title": "Test", "season": null, "episode": null, '
             '"episode_title": "Test", "confidence": 0.95, "is_multi_segment": false, "reasoning": "Movie"}'
    )
    single_res = await matcher.match_track(
        show_hint="Test",
        season_hint=None,
        track_index=0,
        duration_seconds=5400,
        subtitles_sample=None,
        title_card_images=[],
        canonical_episodes=raw_eps,
    )
    assert single_res.media_type == "movie"

    # 3. _is_skipped_playall_or_unlinked_dup excludes missing-file duplicates & Play-Alls
    assert _is_skipped_playall_or_unlinked_dup({"canonical_title": "Play All Compilation (Skipped)"}) is True
    assert _is_skipped_playall_or_unlinked_dup({
        "canonical_title": "Duplicate Play-All Track (B1_t01.mkv)",
        "transcode_path": None,
        "raw_path": "/nonexistent/B1_t01.mkv",
    }) is True
    assert _is_skipped_playall_or_unlinked_dup({
        "canonical_title": "Fire Dogs",
        "transcode_path": "/staging/transcoded/f653d90d_A1_t00_h265.mkv",
    }) is False


@pytest.mark.asyncio
async def test_ai_match_excludes_split_marathon_parent_tracks(tmp_path: Path):
    """Both Disc and All AI Matching send only split child tracks, never the marathon parent."""
    from backend.api.main import reidentify_disc_tracks, reidentify_all_staged_tracks

    await job_store.init_db()
    job_split_id = "job_split_parent_test"
    job_ign_id = "job_split_ignored_test"
    parent_split_id = f"{job_split_id}_t01"
    child1_id = f"{job_split_id}_s01e01"
    child2_id = f"{job_split_id}_s01e02"
    parent_ign_id = f"{job_ign_id}_t01"
    child3_id = f"{job_ign_id}_s01e01"

    parent_file = tmp_path / "A1_t00.mkv"
    parent_file.write_text("marathon")
    child_files = []
    for i in range(1, 4):
        f = tmp_path / f"child_{i}.mkv"
        f.write_text("episode")
        child_files.append(f)

    try:
        await job_store.create_job(job_split_id, "PINK_PANTHER_CARTOONS_DISK_3", "DVD", "/dev/sr0")
        await job_store.add_track(
            track_id=parent_split_id,
            job_id=job_split_id,
            track_index=0,
            duration_sec=10000,
            raw_filename="A1_t00.mkv",
            raw_path=str(parent_file),
        )
        await job_store.split_track(parent_split_id, [
            {
                "id": child1_id,
                "job_id": job_split_id,
                "track_index": 0,
                "duration_seconds": 380,
                "raw_filename": f"{job_split_id}_t01_s01e01.mkv",
                "raw_path": str(child_files[0]),
                "transcode_path": str(child_files[0]),
                "canonical_show": "The Pink Panther Show",
                "canonical_season": 1,
                "canonical_episode": 1,
                "canonical_title": "Episode 1",
                "reasoning": "Split from marathon track by chapter markers (1-1)",
            },
            {
                "id": child2_id,
                "job_id": job_split_id,
                "track_index": 1,
                "duration_seconds": 385,
                "raw_filename": f"{job_split_id}_t02_s01e02.mkv",
                "raw_path": str(child_files[1]),
                "transcode_path": str(child_files[1]),
                "canonical_show": "The Pink Panther Show",
                "canonical_season": 1,
                "canonical_episode": 2,
                "canonical_title": "Episode 2",
                "reasoning": "Split from marathon track by chapter markers (2-2)",
            },
        ])

        await job_store.create_job(job_ign_id, "PINK_PANTHER_CARTOONS_DISK_2", "DVD", "/dev/sr1")
        await job_store.add_track(
            track_id=parent_ign_id,
            job_id=job_ign_id,
            track_index=0,
            duration_sec=10124,
            raw_filename="A1_t00.mkv",
            raw_path=str(parent_file),
        )
        await job_store.split_track(parent_ign_id, [
            {
                "id": child3_id,
                "job_id": job_ign_id,
                "track_index": 0,
                "duration_seconds": 370,
                "raw_filename": f"{job_ign_id}_t01_s01e01.mkv",
                "raw_path": str(child_files[2]),
                "transcode_path": str(child_files[2]),
                "canonical_show": "The Pink Panther Show",
                "canonical_season": 1,
                "canonical_episode": 3,
                "canonical_title": "Episode 3",
                "reasoning": "Split from marathon track by chapter markers (1-1)",
            },
        ])
        # Simulate marathon parent overwritten to 'ignored' alongside split children
        await job_store.update_track(parent_ign_id, status="ignored", canonical_title="Play All Compilation")

        seen_batches = []

        async def _fake_match_tracks_batch(*, show_hint, season_hint, tracks, canonical_episodes, progress_callback=None):
            seen_batches.append([t["track_id"] for t in tracks])
            return [
                IdentificationResult(
                    track_id=t["track_id"],
                    show_title="The Pink Panther Show",
                    season=1,
                    episode=idx + 1,
                    episode_title=f"Matched {idx + 1}",
                    confidence=0.95,
                    media_type="tv",
                    reasoning="Matched short split track",
                )
                for idx, t in enumerate(tracks)
            ]

        staged_children = [
            await job_store.get_track(child1_id),
            await job_store.get_track(child2_id),
            await job_store.get_track(child3_id),
        ]
        for sc, lbl in zip(staged_children, ["PINK_PANTHER_CARTOONS_DISK_3", "PINK_PANTHER_CARTOONS_DISK_3", "PINK_PANTHER_CARTOONS_DISK_2"]):
            sc["disc_label"] = lbl

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch("backend.api.main.gemini_matcher.match_tracks_batch", side_effect=_fake_match_tracks_batch), \
             patch.object(job_store, "get_staged_tracks", new=AsyncMock(return_value=staged_children)):

            # 1. AI Match Disc on job with status='split' parent
            seen_batches.clear()
            res_disc_split = await reidentify_disc_tracks(job_id=job_split_id, use_ai=True)
            assert res_disc_split["total_checked"] == 2
            assert seen_batches == [[child1_id, child2_id]]
            assert (await job_store.get_track(parent_split_id))["status"] == "split"

            # 2. AI Match Disc on job with status='ignored' marathon parent + split child
            seen_batches.clear()
            res_disc_ign = await reidentify_disc_tracks(job_id=job_ign_id, use_ai=True)
            assert res_disc_ign["total_checked"] == 1
            assert seen_batches == [[child3_id]]

            # 3. AI Match All across both discs
            seen_batches.clear()
            res_all = await reidentify_all_staged_tracks(use_ai=True)
            assert res_all["total_checked"] == 3
            assert seen_batches == [[child1_id, child2_id], [child3_id]]
            assert (await job_store.get_track(parent_split_id))["status"] == "split"
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id IN (?, ?)", (job_split_id, job_ign_id))
            await db.execute("DELETE FROM jobs WHERE id IN (?, ?)", (job_split_id, job_ign_id))
            await db.commit()


@pytest.mark.asyncio
async def test_partial_disc_smart_resume_and_single_track_context(tmp_path: Path):
    """
    AI Match Disc resumes only placeholder tracks on partially identified discs, passes sibling
    claimed episodes and show name, and single-track AI Match passes sibling context and never
    returns empty ai_error on TimeoutError().
    """
    import asyncio
    from backend.api.main import reidentify_disc_tracks, reidentify_single_track

    await job_store.init_db()
    job_id = "job_partial_resume"
    t1_id = f"{job_id}_s01e01"
    t2_id = f"{job_id}_s01e17"
    t3_id = f"{job_id}_s01e18"

    vid = tmp_path / "ep.mkv"
    vid.write_text("video")

    try:
        await job_store.create_job(job_id, "PINK_PANTHER_CARTOONS_DISK_3", "DVD", "/dev/sr0")
        for idx, (tid, title, show, season, ep, reasoning) in enumerate([
            (t1_id, "Pinkcome Tax", "The Pink Panther", 5, 19, "Gemini matched S05E19"),
            (t2_id, "Episode 17", "Pink Panther Cartoons Disk", 1, 17, "Split from marathon track by chapter markers (17-17)"),
            (t3_id, "Episode 18", "Pink Panther Cartoons Disk", 1, 18, "Split from marathon track by chapter markers (18-18)"),
        ]):
            await job_store.add_track(
                track_id=tid,
                job_id=job_id,
                track_index=idx,
                duration_sec=388,
                raw_filename=f"{job_id}_t{idx+1:02d}_s01e{idx+1:02d}.mkv",
                raw_path=str(vid),
            )
            await job_store.update_track(
                tid,
                canonical_show=show,
                canonical_season=season,
                canonical_episode=ep,
                canonical_title=title,
                reasoning=reasoning,
                transcode_path=str(vid),
                status="staged",
            )

        batch_calls = []

        async def _fake_batch(*, show_hint, season_hint, tracks, canonical_episodes, progress_callback=None, initial_claimed_episodes=None):
            batch_calls.append({
                "show_hint": show_hint,
                "track_ids": [t["track_id"] for t in tracks],
                "initial_claimed": list(initial_claimed_episodes or []),
            })
            return [
                IdentificationResult(
                    track_id=t["track_id"],
                    show_title="The Pink Panther",
                    season=7,
                    episode=9 + i,
                    episode_title=f"Recovered {9 + i}",
                    confidence=0.98,
                    media_type="tv",
                    reasoning="Title card OCR",
                )
                for i, t in enumerate(tracks)
            ]

        single_calls = []

        async def _fake_single(**kwargs):
            single_calls.append(kwargs)
            return IdentificationResult(
                show_title="The Pink Panther",
                season=7,
                episode=9,
                episode_title="Pink 8 Ball",
                confidence=0.99,
                media_type="tv",
                reasoning="Title card Pink 8 Ball",
            )

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch("backend.api.main.gemini_matcher.match_tracks_batch", side_effect=_fake_batch), \
             patch("backend.api.main.gemini_matcher.match_track", side_effect=_fake_single):

            # 1. Single-track AI Match on t2 passes identified sibling context ('Pinkcome Tax') + show name
            single_calls.clear()
            res_single = await reidentify_single_track(t2_id, use_ai=True)
            assert res_single["status"] == "completed"
            assert single_calls[0]["show_hint"] == "The Pink Panther"
            assert single_calls[0]["already_claimed_episodes"] == ["S05E19: 'Pinkcome Tax' (Track #1)"]

            # 2. Partial disc (t1 & t2 identified, t3 still placeholder) skips identified tracks and evaluates only [t3]
            batch_calls.clear()
            await reidentify_disc_tracks(job_id=job_id, use_ai=True)
            assert len(batch_calls) == 1
            assert batch_calls[0]["track_ids"] == [t3_id]
            assert batch_calls[0]["show_hint"] == "The Pink Panther"
            assert batch_calls[0]["initial_claimed"] == [
                "S05E19: 'Pinkcome Tax' (Track #1)",
                "S07E09: 'Pink 8 Ball' (Track #2)",
            ]

            # 3. Once all tracks are identified, re-running AI Match Disc evaluates all 3 tracks
            batch_calls.clear()
            await reidentify_disc_tracks(job_id=job_id, use_ai=True)
            assert batch_calls[0]["track_ids"] == [t1_id, t2_id, t3_id]
            assert batch_calls[0]["initial_claimed"] == []

        # 4. Bare asyncio.TimeoutError() (str(e) == "") still surfaces status='error'
        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch("backend.api.main.gemini_matcher.match_track", side_effect=asyncio.TimeoutError()):
            res_err = await reidentify_single_track(t2_id, use_ai=True)
            assert res_err["status"] == "error"
            assert res_err["error"] == "TimeoutError"
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_reidentify_all_ai_only_unmatched_vs_everything(tmp_path: Path):
    """
    AI Match All supports only_unmatched=True (skips fully AI-matched discs, evaluates only unmatched
    tracks with claimed-episode context) vs only_unmatched=False (re-runs AI on every staged track).
    """
    from types import SimpleNamespace
    from backend.api.main import reidentify_all_staged_tracks

    await job_store.init_db()
    job_a = "job_ai_mode_a"
    job_b = "job_ai_mode_b"
    t_a1 = f"{job_a}_t00"
    t_b1 = f"{job_b}_t00"
    t_b2 = f"{job_b}_t01"

    vid = tmp_path / "ep.mkv"
    vid.write_text("video")

    try:
        await job_store.create_job(job_a, "AB_DISC_A", "DVD", "/dev/sr0")
        await job_store.create_job(job_b, "AB_DISC_B", "DVD", "/dev/sr1")

        await job_store.add_track(t_a1, job_a, 0, 710, "a1.mkv", str(vid))
        await job_store.update_track(
            t_a1,
            transcode_path=str(vid),
            status="staged",
            canonical_show="The Angry Beavers",
            canonical_season=1,
            canonical_episode=1,
            canonical_title="Born to Be Beavers",
            confidence=0.98,
            reasoning="Gemini matched opening episode.",
            ai_matched=1,
        )

        await job_store.add_track(t_b1, job_b, 0, 710, "b1.mkv", str(vid))
        await job_store.update_track(
            t_b1,
            transcode_path=str(vid),
            status="staged",
            canonical_show="The Angry Beavers",
            canonical_season=1,
            canonical_episode=3,
            canonical_title="A Dam Too Far",
            confidence=0.98,
            reasoning="Gemini matched existing episode.",
            ai_matched=1,
        )

        await job_store.add_track(t_b2, job_b, 1, 710, "b2.mkv", str(vid))
        await job_store.update_track(
            t_b2,
            transcode_path=str(vid),
            status="staged",
            canonical_show="The Angry Beavers",
            canonical_season=1,
            canonical_episode=4,
            canonical_title="Episode 4",
            confidence=0.5,
            reasoning="Default sequential assignment (Click 'AI Match' to query Gemini AI on-demand)",
            ai_matched=0,
        )

        batch_calls = []

        async def _fake_batch(**kwargs):
            batch_calls.append({
                "track_ids": [t["track_id"] for t in kwargs["tracks"]],
                "initial_claimed": kwargs.get("initial_claimed_episodes") or [],
            })
            out = []
            for item in kwargs["tracks"]:
                tid = item["track_id"]
                if tid == t_b2:
                    out.append(SimpleNamespace(
                        track_id=tid, media_type="tv", show_title="The Angry Beavers", year=1997,
                        season=1, episode=4, episode_title="Long in the Teeth",
                        second_episode=None, second_title=None, confidence=0.96,
                        reasoning="Gemini matched title card and dialogue.",
                    ))
                elif tid == t_a1:
                    out.append(SimpleNamespace(
                        track_id=tid, media_type="tv", show_title="The Angry Beavers", year=1997,
                        season=1, episode=1, episode_title="Born to Be Beavers",
                        second_episode=None, second_title=None, confidence=0.99,
                        reasoning="Gemini verified Episode 1.",
                    ))
                else:
                    out.append(SimpleNamespace(
                        track_id=tid, media_type="tv", show_title="The Angry Beavers", year=1997,
                        season=1, episode=3, episode_title="A Dam Too Far",
                        second_episode=None, second_title=None, confidence=0.99,
                        reasoning="Gemini verified Episode 3.",
                    ))
            return out

        async def _staged_rows():
            rows = []
            for tid, lbl in ((t_a1, "AB_DISC_A"), (t_b1, "AB_DISC_B"), (t_b2, "AB_DISC_B")):
                r = await job_store.get_track(tid)
                r["disc_label"] = lbl
                rows.append(r)
            return rows

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch("backend.api.main.gemini_matcher.match_tracks_batch", side_effect=_fake_batch), \
             patch.object(job_store, "get_staged_tracks", side_effect=_staged_rows):

            # 1. only_unmatched=True skips Disc A completely and evaluates only t_b2 on Disc B
            batch_calls.clear()
            await reidentify_all_staged_tracks(use_ai=True, only_unmatched=True)
            assert len(batch_calls) == 1
            assert batch_calls[0]["track_ids"] == [t_b2]
            assert batch_calls[0]["initial_claimed"] == ["S01E03: 'A Dam Too Far' (Track #1)"]
            assert (await job_store.get_track(t_b2))["ai_matched"] == 1
            assert (await job_store.get_track(t_b2))["canonical_title"] == "Long in the Teeth"

            # 2. A second only_unmatched=True run now sees 0 unmatched tracks and makes 0 Gemini calls
            batch_calls.clear()
            await reidentify_all_staged_tracks(use_ai=True, only_unmatched=True)
            assert batch_calls == []

            # 3. only_unmatched=False forces full re-evaluation across both Disc A and Disc B
            batch_calls.clear()
            await reidentify_all_staged_tracks(use_ai=True, only_unmatched=False)
            assert len(batch_calls) == 2
            assert batch_calls[0]["track_ids"] == [t_a1]
            assert batch_calls[1]["track_ids"] == [t_b1, t_b2]
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id IN (?, ?)", (job_a, job_b))
            await db.execute("DELETE FROM jobs WHERE id IN (?, ?)", (job_a, job_b))
            await db.commit()


@pytest.mark.asyncio
async def test_reidentify_prefers_existing_canonical_show_and_snaps_episode_numbers(tmp_path: Path):
    from backend.services.reidentifier import reidentify_disc_tracks

    await job_store.init_db()
    job_id = "job_snap_ab_d1"
    t1_id = "job_snap_ab_d1_t00"
    t2_id = "job_snap_ab_d1_t01"
    f1 = tmp_path / "t00.mkv"
    f2 = tmp_path / "t01.mkv"
    f1.write_text("v1")
    f2.write_text("v2")

    catalog = [
        {"season": 1, "episode": 3, "title": "A Dam Too Far", "runtime": 12},
        {"season": 3, "episode": 9, "title": "I Dare You", "runtime": 12},
    ]

    try:
        await job_store.create_job(job_id, "AB_D1", "DVD", "/dev/sr0")
        for tid, tidx, fp in ((t1_id, 0, f1), (t2_id, 1, f2)):
            await job_store.add_track(
                track_id=tid,
                job_id=job_id,
                track_index=tidx,
                duration_sec=700,
                raw_filename=fp.name,
                raw_path=str(fp),
            )
        await job_store.update_track(
            t1_id,
            canonical_show="The Angry Beavers",
            canonical_season=1,
            canonical_episode=3,
            canonical_title="A Dam Too Far",
            status="staged",
        )
        await job_store.update_track(
            t2_id,
            canonical_show="Ab",
            canonical_season=1,
            canonical_episode=4,
            canonical_title="Episode 4",
            status="staged",
        )

        seen_catalog_queries = []
        seen_batch_calls = []

        async def _fake_get_canon(show_name, season):
            seen_catalog_queries.append(show_name)
            return catalog if show_name == "The Angry Beavers" else []

        async def _fake_batch(*, show_hint, season_hint, tracks, canonical_episodes, progress_callback=None, initial_claimed_episodes=None, catalog_resolver=None):
            seen_batch_calls.append({"show_hint": show_hint, "canonical_episodes": canonical_episodes})
            # Gemini identifies exact title 'I Dare You' but hallucinates S01E03 (which collides with t1!)
            return [
                IdentificationResult(
                    track_id=t1_id,
                    show_title="The Angry Beavers",
                    season=1,
                    episode=3,
                    episode_title="A Dam Too Far",
                    confidence=0.98,
                    media_type="tv",
                    reasoning="Matched track 1",
                ),
                IdentificationResult(
                    track_id=t2_id,
                    show_title="The Angry Beavers",
                    season=1,
                    episode=3,
                    episode_title="I Dare You",
                    confidence=0.97,
                    media_type="tv",
                    reasoning="Title card I Dare You",
                ),
            ]

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", side_effect=_fake_get_canon), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch("backend.api.main.gemini_matcher.match_tracks_batch", side_effect=_fake_batch):

            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False)
            assert res["status"] == "completed"
            assert seen_catalog_queries == ["Ab", "The Angry Beavers"]
            assert seen_batch_calls[0]["show_hint"] == "The Angry Beavers"
            assert seen_batch_calls[0]["canonical_episodes"] == catalog

            saved_t1 = await job_store.get_track(t1_id)
            saved_t2 = await job_store.get_track(t2_id)
            assert (saved_t1["canonical_season"], saved_t1["canonical_episode"]) == (1, 3)
            # t2 snapped cleanly to S03E09 instead of colliding with S01E03
            assert (saved_t2["canonical_season"], saved_t2["canonical_episode"]) == (3, 9)
            assert saved_t2["canonical_title"] == "I Dare You"
            assert "[Snapped to canonical S03E09]" in (saved_t2["reasoning"] or "")
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_reidentify_dynamic_catalog_fetch_snaps_first_track(tmp_path: Path):
    from backend.api.main import gemini_matcher
    from backend.services.reidentifier import reidentify_disc_tracks

    await job_store.init_db()
    job_id = "job_dyn_ab_d2"
    t1_id = "job_dyn_ab_d2_t00"
    f1 = tmp_path / "t00.mkv"
    f1.write_text("v1")

    catalog = [
        {"season": 3, "episode": 4, "title": "Bummer of Love", "runtime": 12},
    ]

    try:
        await job_store.create_job(job_id, "AB_D2", "DVD", "/dev/sr0")
        await job_store.add_track(
            track_id=t1_id,
            job_id=job_id,
            track_index=0,
            duration_sec=700,
            raw_filename=f1.name,
            raw_path=str(f1),
        )
        await job_store.update_track(
            t1_id,
            canonical_show="Ab",
            canonical_season=1,
            canonical_episode=1,
            canonical_title="Episode 1",
            status="staged",
        )

        async def _fake_get_canon(show_name, season):
            return catalog if show_name == "The Angry Beavers" else []

        async def _fake_match_track(**kwargs):
            return IdentificationResult(
                media_type="tv",
                show_title="The Angry Beavers",
                season=1,
                episode=5,
                episode_title="Bummer of Love",
                confidence=0.96,
                reasoning="Matched track 1",
            )

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch("backend.api.main.settings.gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", side_effect=_fake_get_canon), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(gemini_matcher, "api_key", "mock-key"), \
             patch.object(gemini_matcher, "client", object()), \
             patch.object(gemini_matcher, "match_track", side_effect=_fake_match_track):

            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False)
            assert res["status"] == "completed"
            saved_t1 = await job_store.get_track(t1_id)
            assert (saved_t1["canonical_season"], saved_t1["canonical_episode"]) == (3, 4)
            assert saved_t1["canonical_title"] == "Bummer of Love"
            assert "[Snapped to canonical S03E04]" in (saved_t1["reasoning"] or "")
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_reidentify_disc_tracks_passes_library_prior_and_runs_coherence_pass(tmp_path: Path):
    from backend.api import main as api_main
    from backend.services.reidentifier import reidentify_disc_tracks, _detect_disc_coherence_season

    job_id = "job_hm_coherence"
    t_ids = ["hm_c_t01", "hm_c_t02", "hm_c_t03", "hm_c_t04"]
    media_dir = tmp_path / "media"
    s1_dir = media_dir / "Television" / "Home Movies" / "Season 01"
    s2_dir = media_dir / "Television" / "Home Movies" / "Season 02"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    for ep in range(1, 5):
        (s1_dir / f"Home Movies - S01E{ep:02d} - Ep {ep}.mkv").write_text("owned")
        (s2_dir / f"Home Movies - S02E{ep:02d} - Ep {ep}.mkv").write_text("owned")

    catalog = [
        {"season": 1, "episode": 1, "title": "S1 Ep 1", "runtime": 22},
        {"season": 1, "episode": 2, "title": "S1 Ep 2", "runtime": 22},
        {"season": 2, "episode": 3, "title": "S2 Ep 3", "runtime": 22},
        {"season": 3, "episode": 1, "title": "Shoreleave", "runtime": 22},
        {"season": 3, "episode": 2, "title": "Breaking Up is Hard to Do", "runtime": 22},
        {"season": 3, "episode": 3, "title": "Bad Influences", "runtime": 22},
        {"season": 3, "episode": 4, "title": "Renaissance", "runtime": 22},
    ]

    # Unit check on pure detector
    sample_mixed = [
        IdentificationResult(media_type="tv", show_title="Home Movies", season=3, episode=1, episode_title="Shoreleave", confidence=0.95),
        IdentificationResult(media_type="tv", show_title="Home Movies", season=3, episode=2, episode_title="Breaking Up is Hard to Do", confidence=0.90),
        IdentificationResult(media_type="tv", show_title="Home Movies", season=1, episode=1, episode_title="S1 Ep 1", confidence=0.80),
        IdentificationResult(media_type="tv", show_title="Home Movies", season=2, episode=3, episode_title="S2 Ep 3", confidence=0.82),
    ]
    owned_set = {(1, 1), (1, 2), (2, 3)}
    assert _detect_disc_coherence_season(sample_mixed, owned_set, catalog, season_hint=None) == 3

    await job_store.init_db()
    files = []
    for idx in range(4):
        p = tmp_path / f"DISC1_t0{idx}.mkv"
        p.write_text("v")
        files.append(p)

    try:
        await job_store.create_job(job_id, "HOMEMOVIES_DISC1", "DVD", "/dev/sr0")
        for idx, tid in enumerate(t_ids):
            await job_store.add_track(tid, job_id, idx, 1350, files[idx].name, str(files[idx]))
            await job_store.update_track(
                tid,
                canonical_show="Home Movies",
                canonical_season=1,
                canonical_episode=idx + 1,
                canonical_title=f"Episode {idx+1}",
                status="staged",
            )

        captured_lib = []
        outlier_calls = []

        async def _fake_batch(**kwargs):
            captured_lib.append(kwargs.get("already_in_library"))
            return [
                IdentificationResult(track_id=t_ids[0], media_type="tv", show_title="Home Movies", season=3, episode=1, episode_title="Shoreleave", confidence=0.95, reasoning="S3 anchor 1"),
                IdentificationResult(track_id=t_ids[1], media_type="tv", show_title="Home Movies", season=3, episode=2, episode_title="Breaking Up is Hard to Do", confidence=0.92, reasoning="S3 anchor 2"),
                IdentificationResult(track_id=t_ids[2], media_type="tv", show_title="Home Movies", season=1, episode=1, episode_title="S1 Ep 1", confidence=0.80, reasoning="Drifted to S1"),
                IdentificationResult(track_id=t_ids[3], media_type="tv", show_title="Home Movies", season=2, episode=3, episode_title="S2 Ep 3", confidence=0.80, reasoning="Drifted to S2"),
            ]

        async def _fake_single(**kwargs):
            outlier_calls.append(kwargs)
            t_idx = kwargs["track_index"]
            ep_num = 3 if t_idx == 2 else 4
            title = "Bad Influences" if ep_num == 3 else "Renaissance"
            return IdentificationResult(
                media_type="tv",
                show_title="Home Movies",
                season=3,
                episode=ep_num,
                episode_title=title,
                confidence=0.91,
                reasoning=f"Re-matched in S3 -> {title}",
            )

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch.object(api_main.settings, "gemini_api_key", "mock-key"), \
             patch.object(api_main.settings, "media_dir", media_dir), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.clean_disc_title", return_value=("Home Movies", None, 1)), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=catalog)), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(api_main.gemini_matcher, "api_key", "mock-key"), \
             patch.object(api_main.gemini_matcher, "client", object()), \
             patch.object(api_main.gemini_matcher, "match_tracks_batch", side_effect=_fake_batch), \
             patch.object(api_main.gemini_matcher, "match_track", side_effect=_fake_single):

            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False)
            assert res["status"] == "completed"
            assert captured_lib[0] is not None
            assert any("Season 01" in line for line in captured_lib[0])
            assert any("Season 02" in line for line in captured_lib[0])
            assert len(outlier_calls) == 2
            assert all(c["season_hint"] == 3 for c in outlier_calls)
            assert all(all(ep["season"] == 3 for ep in c["canonical_episodes"]) for c in outlier_calls)
            for idx, tid in enumerate(t_ids):
                saved = await job_store.get_track(tid)
                assert saved["canonical_season"] == 3
                assert saved["canonical_episode"] == idx + 1
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_reidentify_season_override_constrains_disc_and_single_track(tmp_path: Path):
    from backend.api import main as api_main
    from backend.services.reidentifier import reidentify_disc_tracks, reidentify_single_track

    job_id = "job_season_override"
    t_id = "t_so_01"
    vid = tmp_path / "DISC1_t00.mkv"
    vid.write_text("v")

    catalog = [
        {"season": 1, "episode": 1, "title": "S1 Ep", "runtime": 22},
        {"season": 3, "episode": 5, "title": "The Wizard's Baker", "runtime": 22},
    ]

    await job_store.init_db()
    try:
        await job_store.create_job(job_id, "HOMEMOVIES_DISC1", "DVD", "/dev/sr0")
        await job_store.add_track(t_id, job_id, 0, 1350, vid.name, str(vid))
        await job_store.update_track(t_id, canonical_show="Home Movies", canonical_season=1, canonical_episode=1, status="staged")

        seen_batch_kwargs = []
        seen_single_kwargs = []

        async def _fake_batch(**kwargs):
            seen_batch_kwargs.append(kwargs)
            return [
                IdentificationResult(track_id=t_id, media_type="tv", show_title="Home Movies", season=1, episode=5, episode_title="The Wizard's Baker", confidence=0.95, reasoning="Matched"),
            ]

        async def _fake_single(**kwargs):
            seen_single_kwargs.append(kwargs)
            return IdentificationResult(
                media_type="tv", show_title="Home Movies", season=1, episode=5, episode_title="The Wizard's Baker", confidence=0.95, reasoning="Matched single"
            )

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch.object(api_main.settings, "gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.clean_disc_title", return_value=("Home Movies", None, 1)), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=catalog)), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(api_main.gemini_matcher, "api_key", "mock-key"), \
             patch.object(api_main.gemini_matcher, "client", object()), \
             patch.object(api_main.gemini_matcher, "match_tracks_batch", side_effect=_fake_batch), \
             patch.object(api_main.gemini_matcher, "match_track", side_effect=_fake_single):

            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False, season_override=3)
            assert res["status"] == "completed"
            assert seen_batch_kwargs[0]["season_hint"] == 3
            assert all(ep["season"] == 3 for ep in seen_batch_kwargs[0]["canonical_episodes"])
            saved = await job_store.get_track(t_id)
            assert (saved["canonical_season"], saved["canonical_episode"]) == (3, 5)

            res2 = await reidentify_single_track(t_id, use_ai=True, season_override=3)
            assert res2["status"] == "completed"
            assert seen_single_kwargs[0]["season_hint"] == 3
            assert all(ep["season"] == 3 for ep in seen_single_kwargs[0]["canonical_episodes"])
            saved2 = await job_store.get_track(t_id)
            assert (saved2["canonical_season"], saved2["canonical_episode"]) == (3, 5)
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


@pytest.mark.asyncio
async def test_explicit_season_helper_and_synthesized_default_season_coherence(tmp_path: Path):
    from backend.api import main as api_main
    from backend.services.reidentifier import _has_explicit_season_in_label, reidentify_disc_tracks

    assert _has_explicit_season_in_label("HOMEMOVIES_DISC1") is False
    assert _has_explicit_season_in_label("STNGD3") is False
    assert _has_explicit_season_in_label("AB_D2") is False
    assert _has_explicit_season_in_label("DS9D1") is False
    assert _has_explicit_season_in_label("DS9_S6D7") is True
    assert _has_explicit_season_in_label("DS9S6D7") is True
    assert _has_explicit_season_in_label("STAR_TREK_VOY_S3D2") is True
    assert _has_explicit_season_in_label("ROCKO_SEASON_4_DISC_1") is True
    assert _has_explicit_season_in_label("AVATAR_BK1_VOL3") is True

    job_id = "job_hm_synth_season"
    t_ids = ["hm_syn_t01", "hm_syn_t02", "hm_syn_t03", "hm_syn_t04"]
    media_dir = tmp_path / "media"
    s2_dir = media_dir / "Television" / "Home Movies (1999)" / "Season 02"
    s2_dir.mkdir(parents=True)
    for ep in range(1, 14):
        (s2_dir / f"Home Movies - S02E{ep:02d} - Ep {ep}.mkv").write_text("owned")

    catalog = [
        {"season": 2, "episode": 6, "title": "Impressions", "runtime": 22},
        {"season": 3, "episode": 1, "title": "Shore Leave", "runtime": 22},
        {"season": 3, "episode": 2, "title": "Breaking Up is Hard to Do", "runtime": 22},
        {"season": 3, "episode": 3, "title": "Bad Influences", "runtime": 22},
        {"season": 3, "episode": 4, "title": "Improving Your Life Through Improv", "runtime": 22},
        {"season": 4, "episode": 3, "title": "Bye, Bye, Greasy", "runtime": 22},
    ]

    await job_store.init_db()
    files = []
    for idx in range(4):
        p = tmp_path / f"HOMEMOVIES_DISC1_t0{idx}.mkv"
        p.write_text("v")
        files.append(p)

    try:
        await job_store.create_job(job_id, "HOMEMOVIES_DISC1", "DVD", "/dev/sr0")
        for idx, tid in enumerate(t_ids):
            await job_store.add_track(tid, job_id, idx, 1350, files[idx].name, str(files[idx]))
            await job_store.update_track(
                tid,
                canonical_show="Home Movies",
                canonical_season=1,
                canonical_episode=idx + 1,
                canonical_title=f"Episode {idx+1}",
                status="staged",
            )

        batch_season_hints = []
        coherence_calls = []

        async def _fake_batch(**kwargs):
            batch_season_hints.append(kwargs.get("season_hint"))
            return [
                IdentificationResult(track_id=t_ids[0], media_type="tv", show_title="Home Movies", season=3, episode=1, episode_title="Shore Leave", confidence=1.0, reasoning="S3"),
                IdentificationResult(track_id=t_ids[1], media_type="tv", show_title="Home Movies", season=3, episode=2, episode_title="Breaking Up is Hard to Do", confidence=0.98, reasoning="S3"),
                IdentificationResult(track_id=t_ids[2], media_type="tv", show_title="Home Movies", season=4, episode=3, episode_title="Bye, Bye, Greasy", confidence=0.98, reasoning="Outlier S4"),
                IdentificationResult(track_id=t_ids[3], media_type="tv", show_title="Home Movies", season=2, episode=6, episode_title="Impressions", confidence=0.98, reasoning="Outlier S2"),
            ]

        async def _fake_single(**kwargs):
            coherence_calls.append(kwargs)
            t_idx = kwargs["track_index"]
            ep_num = 3 if t_idx == 2 else 4
            title = "Bad Influences" if ep_num == 3 else "Improving Your Life Through Improv"
            return IdentificationResult(
                media_type="tv",
                show_title="Home Movies",
                season=3,
                episode=ep_num,
                episode_title=title,
                confidence=0.96,
                reasoning=f"Locked S3E{ep_num:02d}",
            )

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch.object(api_main.settings, "gemini_api_key", "mock-key"), \
             patch.object(api_main.settings, "media_dir", media_dir), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=catalog)), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(api_main.gemini_matcher, "api_key", "mock-key"), \
             patch.object(api_main.gemini_matcher, "client", object()), \
             patch.object(api_main.gemini_matcher, "match_tracks_batch", side_effect=_fake_batch), \
             patch.object(api_main.gemini_matcher, "match_track", side_effect=_fake_single):

            # clean_disc_title("HOMEMOVIES_DISC1") synthesizes season=1; AI path must treat season_hint as None
            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False)
            assert res["status"] == "completed"
            assert batch_season_hints == [None]
            assert len(coherence_calls) == 2
            assert all(c["season_hint"] == 3 for c in coherence_calls)
            for idx, tid in enumerate(t_ids):
                saved = await job_store.get_track(tid)
                assert (saved["canonical_season"], saved["canonical_episode"]) == (3, idx + 1)
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


def test_detect_disc_assignment_anomalies_cases():
    from backend.intelligence.gemini_matcher import IdentificationResult
    from backend.services.reidentifier import _detect_disc_assignment_anomalies

    catalog = [{"season": 5, "episode": e, "title": f"Ep {e}", "runtime": 30} for e in range(1, 9)]
    tracks = [
        {"id": f"t{i}", "track_index": i - 1, "raw_filename": f"B{i}_t0{i-1}.mkv", "duration_seconds": 1750}
        for i in range(1, 9)
    ]

    # 1. Clean 1-to-1 disc produces zero anomalies
    clean = [
        IdentificationResult(track_id=f"t{i}", show_title="Silicon Valley", season=5, episode=i, episode_title=f"Ep {i}", confidence=0.98)
        for i in range(1, 9)
    ]
    assert _detect_disc_assignment_anomalies(clean, tracks, catalog, 5) == []

    # 2. Cascade collision [1,2,3,4,5,5,6,7] triggers anomaly (no inversion needed)
    cascade = [
        IdentificationResult(
            track_id=f"t{i}", show_title="Silicon Valley", season=5,
            episode=min(i, 5) if i <= 6 else i - 1, episode_title="Ep", confidence=0.95
        )
        for i in range(1, 9)
    ]
    anomalies_cascade = _detect_disc_assignment_anomalies(cascade, tracks, catalog, 5)
    assert any("Duplicate assignment for S05E05" in a and "E08" in a for a in anomalies_cascade)

    # 3. Genuine Producer's Cut (>180s diff) does NOT trigger a false collision anomaly
    prod_tracks = [
        {"id": "p1", "track_index": 0, "raw_filename": "A.mkv", "duration_seconds": 2600},
        {"id": "p2", "track_index": 1, "raw_filename": "B.mkv", "duration_seconds": 2950},
    ]
    prod_res = [
        IdentificationResult(track_id="p1", show_title="Show", season=1, episode=1, episode_title="Pilot", confidence=0.98),
        IdentificationResult(track_id="p2", show_title="Show", season=1, episode=1, episode_title="Pilot", confidence=0.98),
    ]
    assert _detect_disc_assignment_anomalies(prod_res, prod_tracks, [{"season": 1, "episode": 1, "title": "Pilot"}], 1) == []


@pytest.mark.asyncio
async def test_disc_collision_reconciliation_and_explicit_season_scoping(tmp_path: Path):
    from backend.api import main as api_main
    from backend.api.main import reidentify_disc_tracks
    from backend.intelligence.gemini_matcher import IdentificationResult

    await job_store.init_db()
    job_id = "job_sv_s4_scope"
    t_ids = [f"{job_id}_t{i:02d}" for i in range(1, 6)]
    files = [tmp_path / f"C1_t{i:02d}.mkv" for i in range(5)]
    for f in files:
        f.write_text("video")

    multi_catalog = [
        {"season": 1, "episode": e, "title": f"S1 Ep {e}", "runtime": 30} for e in range(1, 9)
    ] + [
        {"season": 4, "episode": e, "title": title, "runtime": 30}
        for e, title in [
            (1, "Success Failure"),
            (2, "Terms of Service"),
            (3, "Intellectual Property"),
            (4, "Teambuilding Exercise"),
            (5, "The Blood Boy"),
        ]
    ]

    try:
        await job_store.create_job(job_id, "SILICON_VALLEY_S4_DISC1", "DVD", "/dev/sr5")
        for idx, tid in enumerate(t_ids):
            await job_store.add_track(tid, job_id, idx, 1740, files[idx].name, str(files[idx]))
            await job_store.update_track(
                tid, canonical_show="Silicon Valley", canonical_season=4,
                canonical_episode=idx + 1, canonical_title=f"Ep {idx+1}", status="staged",
            )

        seen_batch_seasons = []
        seen_reconcile = []

        async def _fake_batch(**kwargs):
            seen_batch_seasons.append(sorted({ep["season"] for ep in kwargs["canonical_episodes"]}))
            # Deliberate collision on E04 + missing E03
            return [
                IdentificationResult(track_id=t_ids[0], show_title="Silicon Valley", season=4, episode=1, episode_title="Success Failure", confidence=0.98),
                IdentificationResult(track_id=t_ids[1], show_title="Silicon Valley", season=4, episode=2, episode_title="Terms of Service", confidence=0.98),
                IdentificationResult(track_id=t_ids[2], show_title="Silicon Valley", season=4, episode=4, episode_title="Teambuilding Exercise", confidence=0.95),
                IdentificationResult(track_id=t_ids[3], show_title="Silicon Valley", season=4, episode=4, episode_title="Teambuilding Exercise", confidence=0.98),
                IdentificationResult(track_id=t_ids[4], show_title="Silicon Valley", season=4, episode=5, episode_title="The Blood Boy", confidence=0.99),
            ]

        async def _fake_reconcile(**kwargs):
            seen_reconcile.append(kwargs)
            return [
                IdentificationResult(track_id=t_ids[0], show_title="Silicon Valley", season=4, episode=1, episode_title="Success Failure", confidence=0.98, reasoning="E01"),
                IdentificationResult(track_id=t_ids[1], show_title="Silicon Valley", season=4, episode=2, episode_title="Terms of Service", confidence=0.98, reasoning="E02"),
                IdentificationResult(track_id=t_ids[2], show_title="Silicon Valley", season=4, episode=3, episode_title="Intellectual Property", confidence=0.97, reasoning="Fixed E03 [Disc Reconciliation]"),
                IdentificationResult(track_id=t_ids[3], show_title="Silicon Valley", season=4, episode=4, episode_title="Teambuilding Exercise", confidence=0.98, reasoning="E04"),
                IdentificationResult(track_id=t_ids[4], show_title="Silicon Valley", season=4, episode=5, episode_title="The Blood Boy", confidence=0.99, reasoning="E05"),
            ]

        with patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
             patch("backend.api.main.emit_log", new=AsyncMock()), \
             patch.object(api_main.settings, "gemini_api_key", "mock-key"), \
             patch("backend.api.main.metadata_fetcher.boxset_registry", None), \
             patch("backend.api.main.metadata_fetcher.get_canonical_episodes", new=AsyncMock(return_value=multi_catalog)), \
             patch("backend.api.main.media_analyzer.extract_thumbnail", new=AsyncMock()), \
             patch("backend.api.main.media_analyzer.extract_title_card_frames", new=AsyncMock(return_value=[])), \
             patch("backend.api.main.media_analyzer.extract_subtitles_sample", new=AsyncMock(return_value="")), \
             patch.object(api_main.gemini_matcher, "api_key", "mock-key"), \
             patch.object(api_main.gemini_matcher, "client", object()), \
             patch.object(api_main.gemini_matcher, "match_tracks_batch", side_effect=_fake_batch), \
             patch.object(api_main.gemini_matcher, "reconcile_disc_assignments", side_effect=_fake_reconcile):

            res = await reidentify_disc_tracks(job_id=job_id, use_ai=True, only_unmatched=False)
            assert res["status"] == "completed"
            assert seen_batch_seasons == [[4]]
            assert len(seen_reconcile) == 1
            for idx, tid in enumerate(t_ids):
                saved = await job_store.get_track(tid)
                assert (saved["canonical_season"], saved["canonical_episode"]) == (4, idx + 1)
    finally:
        async with job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks WHERE job_id = ?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()


def test_detect_disc_assignment_anomalies_flags_edge_sequence_outlier_not_disc1_consecutive():
    from backend.services.reidentifier import _detect_disc_assignment_anomalies

    catalog = [
        {"season": 6, "episode": e, "title": f"Ep {e}", "runtime": 28}
        for e in range(1, 14)
    ]

    # Disc 2 edge outlier: Track #1 misidentified as S06E01 before S06E09..E13 (no collision, no inversion)
    disc2_tracks = [
        {"id": f"d2_t{i}", "track_index": i, "raw_filename": f"title_t0{i}.mkv", "duration_seconds": 1650}
        for i in range(6)
    ]
    disc2_results = [
        IdentificationResult(track_id=f"d2_t{i}", show_title="Community", season=6, episode=ep, episode_title=f"Ep {ep}", confidence=0.99)
        for i, ep in enumerate([1, 9, 10, 11, 12, 13])
    ]
    disc2_anomalies = _detect_disc_assignment_anomalies(disc2_results, disc2_tracks, catalog, 6)
    assert any(
        "Sequence outlier" in a and "Track #1" in a and "S06E08" in a
        for a in disc2_anomalies
    ), f"Expected sequence outlier suggesting S06E08, got: {disc2_anomalies}"

    # Disc 1 out-of-order consecutive block: E03..E07, E01, E02 should NOT emit a Sequence outlier
    disc1_tracks = [
        {"id": f"d1_t{i}", "track_index": i, "raw_filename": f"title_t0{i}.mkv", "duration_seconds": 1650}
        for i in range(7)
    ]
    disc1_results = [
        IdentificationResult(track_id=f"d1_t{i}", show_title="Community", season=6, episode=ep, episode_title=f"Ep {ep}", confidence=0.99)
        for i, ep in enumerate([3, 4, 5, 6, 7, 1, 2])
    ]
    disc1_anomalies = _detect_disc_assignment_anomalies(disc1_results, disc1_tracks, catalog, 6)
    assert not any("Sequence outlier" in a for a in disc1_anomalies), (
        f"Unexpected Sequence outlier on consecutive Disc 1: {disc1_anomalies}"
    )




