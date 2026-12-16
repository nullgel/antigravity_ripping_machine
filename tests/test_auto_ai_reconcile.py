import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import backend.api.main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.gemini_matcher import GeminiMatcher, IdentificationResult
from backend.services.pipeline import (
    _collision_anchor_score,
    _reconcile_auto_ai_disc_collisions,
    process_ripped_tracks,
)


@pytest.mark.asyncio
async def test_match_track_prompt_uses_one_based_track_position_and_collision_context():
    matcher = GeminiMatcher(api_key="test-key")
    captured = {}

    def fake_generate_content(model, contents, config):
        captured["prompt"] = contents[0]
        return SimpleNamespace(
            text=json.dumps({
                "media_type": "tv",
                "show_title": "Rick and Morty",
                "year": 2013,
                "season": 9,
                "episode": 8,
                "episode_title": "Rickuiem Mort a Dream",
                "confidence": 0.96,
                "is_multi_segment": False,
                "second_episode": None,
                "second_title": None,
                "reasoning": "Matches unclaimed episode S09E08.",
            })
        )

    matcher.client = SimpleNamespace(
        models=SimpleNamespace(generate_content=MagicMock(side_effect=fake_generate_content))
    )

    result = await matcher.match_track(
        show_hint="Rick and Morty",
        season_hint=9,
        track_index=8,
        duration_seconds=1326,
        subtitles_sample="Sample dialogue",
        title_card_images=[],
        canonical_episodes=[
            {"season": 9, "episode": 7, "title": "Mortgully: The Last Rickforest", "runtime": 22},
            {"season": 9, "episode": 8, "title": "Rickuiem Mort a Dream", "runtime": 22},
        ],
        raw_filename="Rick and Morty Season 9_t08.mkv",
        already_claimed_episodes=["S09E07: 'Mortgully: The Last Rickforest' (Track #8)"],
        collision_context="Track #9 currently collided with anchor Track #8 on S09E07.",
    )

    assert result.episode == 8
    prompt = captured["prompt"]
    assert "Disc Track Position: Track #9 (0-based index 8)" in prompt
    assert "S09E07: 'Mortgully: The Last Rickforest' (Track #8)" in prompt
    assert "NEVER select an already-claimed episode based on track index/position alone" in prompt
    assert "DUPLICATE COLLISION RE-CHECK:\nTrack #9 currently collided with anchor Track #8 on S09E07." in prompt


def test_collision_anchor_score_prefers_concrete_evidence_over_positional_guess():
    positional = {
        "track_index": 8,
        "confidence": 0.95,
        "reasoning": "Track Index 8 on the disc corresponds to S09E07, matching runtime and placement on the disc.",
    }
    concrete_strong = {
        "track_index": 7,
        "confidence": 0.99,
        "reasoning": "The frames depict Rick and Morty with giant tree root face; subtitle dialogue says multicellular.",
    }
    concrete_lower_conf = {
        "track_index": 9,
        "confidence": 0.92,
        "reasoning": "Subtitle dialogue mentions the warden's root lattice.",
    }

    assert _collision_anchor_score(concrete_strong) > _collision_anchor_score(positional)
    assert _collision_anchor_score(concrete_lower_conf) > _collision_anchor_score(positional)


@pytest.mark.asyncio
async def test_process_ripped_tracks_reconciles_auto_ai_duplicate(tmp_path: Path):
    test_job_store = JobStore(tmp_path / "test_reconcile.db")
    await test_job_store.init_db()

    raw_dir = tmp_path / "raw" / "rec_job1_RICK_AND_MORTY_S09"
    raw_dir.mkdir(parents=True)
    for name in ("title_t00.mkv", "title_t01.mkv", "title_t02.mkv"):
        (raw_dir / name).write_bytes(b"0" * 1024)

    canonical_eps = [
        {"season": 9, "episode": 7, "title": "Mortgully: The Last Rickforest", "runtime": 22},
        {"season": 9, "episode": 8, "title": "Rickuiem Mort a Dream", "runtime": 22},
        {"season": 9, "episode": 9, "title": "Salute Your Morts", "runtime": 22},
    ]

    job_id = "rec_job1"
    await test_job_store.create_job(
        job_id=job_id,
        disc_label="RICK_AND_MORTY_SEASON_9",
        disc_type="BLURAY",
        device="/dev/sr7",
    )

    match_calls = []

    async def fake_match_track(**kwargs):
        match_calls.append(dict(kwargs))
        idx = kwargs["track_index"]
        collision_ctx = kwargs.get("collision_context")
        if collision_ctx and idx == 1:
            assert "Track #1" in collision_ctx
            assert "S09E08" in collision_ctx
            return IdentificationResult(
                show_title="Rick and Morty",
                year=2013,
                season=9,
                episode=8,
                episode_title="Rickuiem Mort a Dream",
                confidence=0.96,
                reasoning="Subtitle dialogue matches unclaimed S09E08 'Rickuiem Mort a Dream'.",
                media_type="tv",
            )
        if idx == 0:
            return IdentificationResult(
                show_title="Rick and Morty",
                year=2013,
                season=9,
                episode=7,
                episode_title="Mortgully: The Last Rickforest",
                confidence=0.99,
                reasoning="The frames depict Rick and Morty in cavern and subtitle dialogue confirms S09E07.",
                media_type="tv",
            )
        if idx == 1:
            return IdentificationResult(
                show_title="Rick and Morty",
                year=2013,
                season=9,
                episode=7,
                episode_title="Mortgully: The Last Rickforest",
                confidence=0.95,
                reasoning="Track Index 1 corresponds to S09E07 based on placement on the disc.",
                media_type="tv",
            )
        return IdentificationResult(
            show_title="Rick and Morty",
            year=2013,
            season=9,
            episode=9,
            episode_title="Salute Your Morts",
            confidence=0.98,
            reasoning="Frame shows Morty and Summer at camp matching S09E09.",
            media_type="tv",
        )

    orig_staging = api_main.settings.staging_dir
    orig_transcode = api_main.settings.transcode_enabled
    orig_triage = api_main.settings.pre_transcode_ai_triage
    orig_auto_ai = api_main.settings.auto_ai_match_after_transcode
    orig_key = api_main.settings.gemini_api_key
    orig_review = api_main.settings.review_mode

    try:
        api_main.settings.staging_dir = tmp_path / "staging"
        api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.transcode_enabled = False
        api_main.settings.pre_transcode_ai_triage = False
        api_main.settings.auto_ai_match_after_transcode = True
        api_main.settings.gemini_api_key = "test-gemini-key"
        api_main.settings.review_mode = True

        fake_matcher = SimpleNamespace(
            model_name="gemini-test",
            match_track=AsyncMock(side_effect=fake_match_track),
        )

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "job_store", test_job_store))
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=1340))
            stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]}))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[tmp_path / "frame0.jpg"]))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value="hello dialogue"))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Rick and Morty", 9, 1)))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=canonical_eps))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "Rick and Morty", "year": 2013}))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=[]))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))

            await process_ripped_tracks(job_id, "RICK_AND_MORTY_SEASON_9", "BLURAY", raw_dir, device_path="/dev/sr7")

        assert len(match_calls) == 4
        assert match_calls[3]["track_index"] == 1
        assert match_calls[3]["collision_context"] is not None

        tracks = sorted(await test_job_store.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
        assert [t["canonical_episode"] for t in tracks] == [7, 8, 9]
        assert tracks[1]["canonical_title"] == "Rickuiem Mort a Dream"
        assert tracks[1]["ai_matched"] == 1
        snap = json.loads(tracks[1]["ai_match_snapshot"])
        assert snap["canonical_episode"] == 8
        assert snap["canonical_title"] == "Rickuiem Mort a Dream"
    finally:
        api_main.settings.staging_dir = orig_staging
        api_main.settings.transcode_enabled = orig_transcode
        api_main.settings.pre_transcode_ai_triage = orig_triage
        api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
        api_main.settings.gemini_api_key = orig_key
        api_main.settings.review_mode = orig_review


@pytest.mark.asyncio
async def test_reconcile_leaves_genuine_duplicate_untouched_when_reaffirmed_or_no_unclaimed(tmp_path: Path):
    test_job_store = JobStore(tmp_path / "test_reconcile_stay.db")
    await test_job_store.init_db()

    f1 = tmp_path / "t00.mkv"
    f2 = tmp_path / "t01.mkv"
    f1.write_bytes(b"0" * 1024)
    f2.write_bytes(b"0" * 1024)

    job_id = "rec_dup_stay"
    await test_job_store.create_job(job_id=job_id, disc_label="SHOW_S01", disc_type="DVD", device="/dev/sr0")
    await test_job_store.add_track(track_id=f"{job_id}_t00", job_id=job_id, track_index=0, duration_sec=1320, raw_filename="t00.mkv", raw_path=str(f1))
    await test_job_store.update_track(
        f"{job_id}_t00",
        status="staged",
        media_type="tv",
        canonical_show="Rick and Morty",
        canonical_season=9,
        canonical_episode=7,
        canonical_title="Mortgully: The Last Rickforest",
        confidence=0.99,
        reasoning="Frame depicts giant tree root face.",
        ai_matched=1,
    )
    await test_job_store.add_track(track_id=f"{job_id}_t01", job_id=job_id, track_index=1, duration_sec=1320, raw_filename="t01.mkv", raw_path=str(f2))
    await test_job_store.update_track(
        f"{job_id}_t01",
        status="staged",
        media_type="tv",
        canonical_show="Rick and Morty",
        canonical_season=9,
        canonical_episode=7,
        canonical_title="Mortgully: The Last Rickforest",
        confidence=0.94,
        reasoning="Identical tree root scene cut.",
        ai_matched=1,
    )

    orig_auto_ai = api_main.settings.auto_ai_match_after_transcode
    orig_key = api_main.settings.gemini_api_key
    orig_staging = api_main.settings.staging_dir
    try:
        api_main.settings.staging_dir = tmp_path / "staging"
        api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.auto_ai_match_after_transcode = True
        api_main.settings.gemini_api_key = "test-gemini-key"

        reaffirmed_matcher = SimpleNamespace(
            model_name="gemini-test",
            match_track=AsyncMock(
                return_value=IdentificationResult(
                    show_title="Rick and Morty",
                    year=2013,
                    season=9,
                    episode=7,
                    episode_title="Mortgully: The Last Rickforest",
                    confidence=0.98,
                    reasoning="Confirmed exact duplicate cut of S09E07.",
                    media_type="tv",
                )
            ),
        )

        # Case 1: All season episodes claimed -> skips re-check completely (0 calls)
        with (
            patch.object(api_main, "job_store", test_job_store),
            patch.object(api_main, "gemini_matcher", reaffirmed_matcher),
            patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[]),
            patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value=""),
            patch.object(api_main, "emit_log", new_callable=AsyncMock),
        ):
            resolved_none = await _reconcile_auto_ai_disc_collisions(
                api=api_main,
                job_id=job_id,
                disc_label="SHOW_S01",
                show_hint="Rick and Morty",
                season_hint=9,
                show_year=2013,
                boxset_matched=False,
                triage_plan=SimpleNamespace(is_movie_disc=False, season_override=None),
                canonical_eps=[{"season": 9, "episode": 7, "title": "Mortgully: The Last Rickforest", "runtime": 22}],
                dev_tag="[/dev/sr0] ",
            )
            assert resolved_none == 0
            assert reaffirmed_matcher.match_track.call_count == 0

            # Case 2: S09E08 unclaimed, but Gemini reaffirms S09E07 -> leaves duplicate untouched
            resolved_reaffirmed = await _reconcile_auto_ai_disc_collisions(
                api=api_main,
                job_id=job_id,
                disc_label="SHOW_S01",
                show_hint="Rick and Morty",
                season_hint=9,
                show_year=2013,
                boxset_matched=False,
                triage_plan=SimpleNamespace(is_movie_disc=False, season_override=None),
                canonical_eps=[
                    {"season": 9, "episode": 7, "title": "Mortgully: The Last Rickforest", "runtime": 22},
                    {"season": 9, "episode": 8, "title": "Rickuiem Mort a Dream", "runtime": 22},
                ],
                dev_tag="[/dev/sr0] ",
            )
            assert resolved_reaffirmed == 0
            assert reaffirmed_matcher.match_track.call_count == 1
            tracks = sorted(await test_job_store.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
            assert [t["canonical_episode"] for t in tracks] == [7, 7]
    finally:
        api_main.settings.staging_dir = orig_staging
        api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
        api_main.settings.gemini_api_key = orig_key
