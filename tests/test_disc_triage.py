import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.disc_triage import build_triage_plan, detect_movie_duplicate_tracks
from backend.intelligence.gemini_matcher import (
    DiscTriageResult,
    GeminiMatcher,
    TrackTriageDecision,
)
from backend.services.pipeline import process_ripped_tracks


def _make_raw_disc(staging_dir: Path, job_id: str, disc_label: str, track_specs: list[tuple[int, int, int]]) -> Path:
    """Creates dummy MKV files and returns the raw output directory."""
    raw_dir = staging_dir / "raw" / f"{job_id}_{disc_label}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    for tidx, _dur, size_bytes in track_specs:
        f = raw_dir / f"{disc_label}_t{tidx:02d}.mkv"
        f.write_bytes(b"x" * max(size_bytes, 64))
    return raw_dir


@pytest.mark.asyncio
async def test_triage_disc_parses_bttf_movie_and_ds9_tv_responses():
    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    matcher.client = mock_client

    bttf_payload = {
        "media_type": "film",
        "canonical_title": "Back to the Future",
        "year": 1985,
        "season": None,
        "is_animated": False,
        "confidence": 1.2,
        "reasoning": "BTTF_UPB75 label with 116m 1080p main feature and 480p bonus featurettes.",
        "tracks": [
            {"track_index": 0, "role": "feature", "title": "Back to the Future", "confidence": 0.99, "reasoning": "116m main feature"},
            {"track_index": 1, "role": "featurette", "title": "Making the Trilogy", "confidence": 0.96, "reasoning": "18m SD extra"},
            {"track_index": 2, "role": "WeirdLabel", "title": "Unknown Clip", "confidence": -0.5, "reasoning": "Ambiguous"},
        ],
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text=f"```json\n{json.dumps(bttf_payload)}\n```"
    )

    bttf_tracks = [
        {"track_index": 0, "raw_filename": "BTTF_t00.mkv", "duration_seconds": 6961, "resolution": "1920x1080", "raw_size_bytes": 30 * 1024**3},
        {"track_index": 1, "raw_filename": "BTTF_t01.mkv", "duration_seconds": 1080, "resolution": "720x480", "raw_size_bytes": 900 * 1024**2},
        {"track_index": 2, "raw_filename": "BTTF_t02.mkv", "duration_seconds": 420, "resolution": "720x480", "raw_size_bytes": 300 * 1024**2},
    ]
    res = await matcher.triage_disc("BTTF_UPB75", "BD", bttf_tracks)
    assert res.media_type == "movie"
    assert res.canonical_title == "Back to the Future"
    assert res.year == 1985
    assert res.confidence == 1.0
    assert res.tracks[0].role == "main_feature"
    assert res.tracks[1].role == "extra"
    assert res.tracks[2].role == "unknown"
    assert res.tracks[2].confidence == 0.0

    ds9_payload = {
        "media_type": "tv",
        "canonical_title": "Star Trek: Deep Space Nine",
        "year": 1993,
        "season": 1,
        "is_animated": False,
        "confidence": 0.96,
        "reasoning": "DS9S1D1 with four ~45m episodes and a 180m play-all title.",
        "tracks": [
            {"track_index": 0, "role": "play_all", "title": "Play All", "confidence": 0.95, "reasoning": "180m equals 4x45m"},
            {"track_index": 1, "role": "episode", "title": "Episode 1", "confidence": 0.96, "reasoning": "45m episode"},
            {"track_index": 2, "role": "episode", "title": "Episode 2", "confidence": 0.96, "reasoning": "45m episode"},
        ],
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(ds9_payload))
    ds9_tracks = [
        {"track_index": 0, "raw_filename": "DS9_t00.mkv", "duration_seconds": 10800, "resolution": "720x480", "raw_size_bytes": 6 * 1024**3},
        {"track_index": 1, "raw_filename": "DS9_t01.mkv", "duration_seconds": 2700, "resolution": "720x480", "raw_size_bytes": 1500 * 1024**2},
        {"track_index": 2, "raw_filename": "DS9_t02.mkv", "duration_seconds": 2710, "resolution": "720x480", "raw_size_bytes": 1500 * 1024**2},
    ]
    res_tv = await matcher.triage_disc("DS9S1D1", "DVD", ds9_tracks)
    assert res_tv.media_type == "tv"
    assert res_tv.season == 1
    assert res_tv.tracks[0].role == "play_all"
    assert res_tv.tracks[1].role == "episode"


@pytest.mark.asyncio
async def test_triage_disc_requires_api_key():
    matcher = GeminiMatcher(api_key="")
    with pytest.raises(ValueError, match="Gemini API key is not configured"):
        await matcher.triage_disc("BTTF_UPB75", "BD", [])


def test_build_triage_plan_bttf_movie_and_guardrails():
    # Realistic BTTF I layout: 116m 1080p main feature + 13 bonus featurettes (2m-31m)
    extra_durs = [180, 320, 480, 610, 740, 890, 960, 1120, 1250, 1410, 1550, 1720, 1860]
    track_durations = [
        {"track_index": 1, "duration_seconds": 6961, "raw_size_bytes": 28_000_000_000},
    ] + [
        {"track_index": i + 2, "duration_seconds": d, "raw_size_bytes": 400_000_000}
        for i, d in enumerate(extra_durs)
    ]

    triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Back to the Future",
        year=1985,
        is_animated=False,
        confidence=0.98,
        tracks=[
            TrackTriageDecision(track_index=1, role="main_feature", title="Back to the Future", confidence=0.99),
        ] + [
            TrackTriageDecision(track_index=i + 2, role="extra", title=f"Bonus Extra {i+1}", confidence=0.95)
            for i in range(len(extra_durs))
        ],
    )

    plan_excl = build_triage_plan(triage, track_durations, exclude_extras=True)
    assert plan_excl.is_movie_disc is True
    assert plan_excl.bypass_play_all is True
    assert plan_excl.title_override == "Back to the Future"
    assert plan_excl.year_override == 1985
    assert plan_excl.skipped_extra_indices == {i + 2 for i in range(len(extra_durs))}

    plan_keep = build_triage_plan(triage, track_durations, exclude_extras=False)
    assert plan_keep.is_movie_disc is True
    assert plan_keep.bypass_play_all is True
    assert plan_keep.skipped_extra_indices == set()

    # Adversarial mistake: AI mislabels longest track, largest track, and a 90m second cut as "extra"
    adversarial_tracks = [
        {"track_index": 0, "duration_seconds": 6961, "raw_size_bytes": 25_000_000_000},  # longest
        {"track_index": 1, "duration_seconds": 5400, "raw_size_bytes": 32_000_000_000},  # >= 3600s & largest
        {"track_index": 2, "duration_seconds": 600, "raw_size_bytes": 200_000_000},      # real extra
    ]
    adv_triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Back to the Future",
        confidence=0.96,
        tracks=[
            TrackTriageDecision(track_index=0, role="extra", title="Wrong", confidence=0.99),
            TrackTriageDecision(track_index=1, role="extra", title="Wrong2", confidence=0.99),
            TrackTriageDecision(track_index=2, role="extra", title="Real Extra", confidence=0.95),
        ],
    )
    adv_plan = build_triage_plan(adv_triage, adversarial_tracks, exclude_extras=True)
    assert 0 not in adv_plan.skipped_extra_indices
    assert 1 not in adv_plan.skipped_extra_indices
    assert adv_plan.skipped_extra_indices == {2}

    # Never-skip-all safety check even if every track is short and marked "extra"
    all_short_tracks = [
        {"track_index": 0, "duration_seconds": 900, "raw_size_bytes": 500_000_000},
        {"track_index": 1, "duration_seconds": 900, "raw_size_bytes": 500_000_000},
    ]
    all_extra_triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Short Film",
        confidence=0.95,
        tracks=[
            TrackTriageDecision(track_index=0, role="extra", confidence=0.99),
            TrackTriageDecision(track_index=1, role="extra", confidence=0.99),
        ],
    )
    # Track 0 & 1 both match max_dur and max_size, so neither is skipped anyway
    assert build_triage_plan(all_extra_triage, all_short_tracks, exclude_extras=True).skipped_extra_indices == set()


def test_build_triage_plan_tv_guardrails_and_fallback():
    # TV disc with 44m episodes, 88m 2-parter, 8m extra, and 180m play-all
    tv_tracks = [
        {"track_index": 0, "duration_seconds": 10800, "raw_size_bytes": 5_000_000_000},
        {"track_index": 1, "duration_seconds": 2640, "raw_size_bytes": 1_200_000_000},
        {"track_index": 2, "duration_seconds": 2650, "raw_size_bytes": 1_200_000_000},
        {"track_index": 3, "duration_seconds": 5280, "raw_size_bytes": 2_400_000_000},
        {"track_index": 4, "duration_seconds": 480, "raw_size_bytes": 200_000_000},
        {"track_index": 5, "duration_seconds": 2660, "raw_size_bytes": 1_200_000_000},
    ]
    tv_triage = DiscTriageResult(
        media_type="tv",
        canonical_title="Star Trek: Deep Space Nine",
        season=1,
        confidence=0.95,
        tracks=[
            TrackTriageDecision(track_index=0, role="play_all", title="Play All", confidence=0.95),
            TrackTriageDecision(track_index=1, role="episode", confidence=0.96),
            # Mislabel episode 2 (44m) & two-part episode (88m) as "extra" -> guardrails protect both!
            TrackTriageDecision(track_index=2, role="extra", title="Wrongly Flagged Ep", confidence=0.99),
            TrackTriageDecision(track_index=3, role="extra", title="Wrongly Flagged 2-Part", confidence=0.99),
            TrackTriageDecision(track_index=4, role="extra", title="Behind the Scenes", confidence=0.95),
            TrackTriageDecision(track_index=5, role="episode", confidence=0.96),
        ],
    )
    tv_plan = build_triage_plan(tv_triage, tv_tracks, exclude_extras=True, skip_play_all_tracks=True)
    assert tv_plan.is_movie_disc is False
    assert tv_plan.skipped_extra_indices == {4}
    assert 2 not in tv_plan.skipped_extra_indices
    assert 3 not in tv_plan.skipped_extra_indices
    assert tv_plan.ai_play_all_indices == {0}

    # Single-file marathon disc (only 1 track) must never trigger ai_play_all_indices
    single_marathon = [{"track_index": 0, "duration_seconds": 7200, "raw_size_bytes": 15_000_000_000}]
    marathon_triage = DiscTriageResult(
        media_type="tv",
        canonical_title="Final Space",
        confidence=0.95,
        tracks=[TrackTriageDecision(track_index=0, role="play_all", confidence=0.98)],
    )
    marathon_plan = build_triage_plan(marathon_triage, single_marathon, exclude_extras=True, skip_play_all_tracks=True)
    assert marathon_plan.ai_play_all_indices == set()

    # Low confidence returns empty fallback plan
    low_conf = DiscTriageResult(media_type="movie", canonical_title="Guess", confidence=0.60)
    fallback = build_triage_plan(low_conf, tv_tracks)
    assert fallback.is_movie_disc is False
    assert fallback.skipped_extra_indices == set()
    assert fallback.ai_play_all_indices == set()


async def _run_bttf_pipeline_scenario(
    tmp_path: Path,
    exclude_extras: bool,
    triage_side_effect=None,
    triage_return=None,
):
    store = JobStore(tmp_path / "pipeline_triage.db")
    await store.init_db()
    job_id = "job_bttf1"
    disc_label = "BTTF_UPB75"
    staging_dir = tmp_path / "staging"

    # Main feature (track 1 = 6961s) + 3 bonus extras (tracks 2, 3, 4)
    track_specs = [
        (1, 6961, 4096),
        (2, 1800, 1024),
        (3, 1200, 512),
        (4, 600, 256),
    ]
    dur_map = {f"{disc_label}_t{tidx:02d}.mkv": dur for tidx, dur, _ in track_specs}
    raw_dir = _make_raw_disc(staging_dir, job_id, disc_label, track_specs)
    await store.create_job(job_id, disc_label, "BD", "/dev/sr7")

    transcoded_inputs: list[str] = []

    async def fake_transcode_track(
        input_file: Path,
        output_file: Path,
        preset: str = "",
        progress_callback=None,
        on_start=None,
        **kwargs,
    ) -> Path:
        if on_start:
            await on_start({"remote": False})
        transcoded_inputs.append(input_file.name)
        if progress_callback:
            progress_callback(100.0, 90.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(side_effect=lambda p: dur_map.get(p.name, 600))
    fake_analyzer.probe = AsyncMock(
        return_value={"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}]}
    )
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("BTTF UPB75", None, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    if triage_side_effect is not None:
        fake_matcher.triage_disc = AsyncMock(side_effect=triage_side_effect)
    else:
        fake_matcher.triage_disc = AsyncMock(return_value=triage_return)

    play_all_spy = MagicMock(return_value=set())

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "exclude_extras", exclude_extras),
        patch.object(api_main.settings, "skip_play_all_tracks", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "pause_on_uncertain_profile", False),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
        patch("backend.services.pipeline.detect_play_all_tracks", play_all_spy),
    ):
        await process_ripped_tracks(job_id, disc_label, "BD", raw_dir, "/dev/sr7")

    tracks = await store.get_tracks_for_job(job_id)
    job = await store.get_job(job_id)
    return job, tracks, transcoded_inputs, play_all_spy, fake_matcher


@pytest.mark.asyncio
async def test_pipeline_bttf_movie_exclude_extras_true_skips_transcoding_extras(tmp_path: Path):
    bttf_triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Back to the Future",
        year=1985,
        is_animated=False,
        confidence=0.98,
        reasoning="Main feature 116m plus bonus featurettes.",
        tracks=[
            TrackTriageDecision(track_index=1, role="main_feature", title="Back to the Future", confidence=0.99),
            TrackTriageDecision(track_index=2, role="extra", title="Tales from the Future", confidence=0.96),
            TrackTriageDecision(track_index=3, role="extra", title="Deleted Scenes", confidence=0.95),
            TrackTriageDecision(track_index=4, role="extra", title="Original Trailer", confidence=0.95),
        ],
    )

    job, tracks, transcoded_inputs, play_all_spy, _ = await _run_bttf_pipeline_scenario(
        tmp_path, exclude_extras=True, triage_return=bttf_triage
    )

    assert job["status"] == "completed"
    assert transcoded_inputs == ["BTTF_UPB75_t01.mkv"]
    assert play_all_spy.call_count == 0

    by_idx = {t["track_index"]: t for t in tracks}
    main_track = by_idx[1]
    assert main_track["status"] == "staged"
    assert main_track["media_type"] == "movie"
    assert main_track["canonical_show"] == "Back to the Future"
    assert main_track["canonical_title"] == "Back to the Future"
    assert main_track["year"] == 1985
    assert main_track["canonical_season"] is None
    assert main_track["canonical_episode"] is None

    for extra_idx in (2, 3, 4):
        assert by_idx[extra_idx]["status"] == "ignored"
        assert by_idx[extra_idx]["media_type"] == "movie"
        assert by_idx[extra_idx]["transcode_path"] is None


@pytest.mark.asyncio
async def test_pipeline_bttf_movie_exclude_extras_false_transcodes_all(tmp_path: Path):
    bttf_triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Back to the Future",
        year=1985,
        is_animated=False,
        confidence=0.98,
        tracks=[
            TrackTriageDecision(track_index=1, role="main_feature", title="Back to the Future", confidence=0.99),
            TrackTriageDecision(track_index=2, role="extra", title="Tales from the Future", confidence=0.96),
            TrackTriageDecision(track_index=3, role="extra", title="Deleted Scenes", confidence=0.95),
            TrackTriageDecision(track_index=4, role="extra", title="Original Trailer", confidence=0.95),
        ],
    )

    job, tracks, transcoded_inputs, play_all_spy, _ = await _run_bttf_pipeline_scenario(
        tmp_path, exclude_extras=False, triage_return=bttf_triage
    )

    assert job["status"] == "completed"
    assert sorted(transcoded_inputs) == [
        "BTTF_UPB75_t01.mkv",
        "BTTF_UPB75_t02.mkv",
        "BTTF_UPB75_t03.mkv",
        "BTTF_UPB75_t04.mkv",
    ]
    assert play_all_spy.call_count == 0
    assert all(t["status"] == "staged" and t["media_type"] == "movie" for t in tracks)


@pytest.mark.asyncio
async def test_pipeline_triage_error_falls_back_cleanly(tmp_path: Path):
    job, tracks, transcoded_inputs, play_all_spy, _ = await _run_bttf_pipeline_scenario(
        tmp_path, exclude_extras=True, triage_side_effect=RuntimeError("503 Gemini unavailable")
    )

    assert job["status"] == "completed"
    assert len(transcoded_inputs) == 4
    assert play_all_spy.call_count == 1
    assert len(tracks) == 4


def test_reidentifier_skips_unlinked_pre_transcode_ignored_extras(tmp_path: Path):
    from backend.services.reidentifier import _is_skipped_playall_or_unlinked_dup

    assert _is_skipped_playall_or_unlinked_dup({
        "id": "j1_t02",
        "status": "ignored",
        "canonical_title": "Special Feature (Skipped)",
        "transcode_path": None,
        "raw_path": str(tmp_path / "does_not_exist.mkv"),
    }) is True

    transcoded_file = tmp_path / "extra_h265.mkv"
    transcoded_file.write_bytes(b"encoded")
    assert _is_skipped_playall_or_unlinked_dup({
        "id": "j1_t03",
        "status": "ignored",
        "canonical_title": "Special Feature 1",
        "transcode_path": str(transcoded_file),
        "raw_path": str(tmp_path / "does_not_exist.mkv"),
    }) is False

    existing_raw = tmp_path / "extra_raw.mkv"
    existing_raw.write_bytes(b"raw")
    assert _is_skipped_playall_or_unlinked_dup({
        "id": "j1_t04",
        "status": "ignored",
        "canonical_title": "Special Feature (Skipped)",
        "transcode_path": None,
        "raw_path": str(existing_raw),
    }) is False


@pytest.mark.asyncio
async def test_pipeline_skipped_tv_extra_uses_clean_show_name(tmp_path: Path):
    store = JobStore(tmp_path / "tv_triage.db")
    await store.init_db()
    job_id = "job_ds9s6d7"
    disc_label = "DS9S6D7"
    staging_dir = tmp_path / "staging"

    track_specs = [
        (0, 2700, 4096),
        (1, 600, 1024),
    ]
    dur_map = {f"{disc_label}_t{tidx:02d}.mkv": dur for tidx, dur, _ in track_specs}
    raw_dir = _make_raw_disc(staging_dir, job_id, disc_label, track_specs)
    await store.create_job(job_id, disc_label, "DVD", "/dev/sr3")

    async def fake_transcode_track(
        input_file: Path,
        output_file: Path,
        preset: str = "",
        progress_callback=None,
        on_start=None,
        **kwargs,
    ) -> Path:
        if on_start:
            await on_start({"remote": False})
        if progress_callback:
            progress_callback(100.0, 90.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(side_effect=lambda p: dur_map.get(p.name, 600))
    fake_analyzer.probe = AsyncMock(
        return_value={"streams": [{"codec_type": "video", "codec_name": "mpeg2video", "width": 720, "height": 480}]}
    )
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("D S6 D7", 6, 7)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    ds9_triage = DiscTriageResult(
        media_type="tv",
        canonical_title="Star Trek: Deep Space Nine",
        year=1993,
        season=6,
        is_animated=False,
        confidence=0.96,
        tracks=[
            TrackTriageDecision(track_index=0, role="episode", title="Episode 1", confidence=0.96),
            TrackTriageDecision(track_index=1, role="extra", title="Special Feature", confidence=0.95, reasoning="10m featurette"),
        ],
    )
    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    fake_matcher.triage_disc = AsyncMock(return_value=ds9_triage)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "exclude_extras", True),
        patch.object(api_main.settings, "skip_play_all_tracks", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(720, 480)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await process_ripped_tracks(job_id, disc_label, "DVD", raw_dir, "/dev/sr3")

    tracks = await store.get_tracks_for_job(job_id)
    by_idx = {t["track_index"]: t for t in tracks}
    assert by_idx[1]["status"] == "ignored"
    assert by_idx[1]["canonical_show"] == "Star Trek: Deep Space Nine"


@pytest.mark.asyncio
async def test_triage_disc_multimodal_frames_subtitles_and_animation_style(tmp_path: Path):
    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    matcher.client = mock_client

    img1 = tmp_path / "f1.jpg"
    img2 = tmp_path / "f2.jpg"
    img1.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG1")
    img2.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG2")

    cgi_payload = {
        "media_type": "movie",
        "canonical_title": "Epic",
        "year": 2013,
        "season": None,
        "is_animated": True,
        "animation_style": "3d_cgi",
        "confidence": 0.96,
        "reasoning": "3D CGI animated characters and forest environments visible in preview frames.",
        "tracks": [
            {"track_index": 0, "role": "main_feature", "title": "Epic", "confidence": 0.98},
        ],
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(cgi_payload))

    res = await matcher.triage_disc(
        "LOGICAL_VOLUME_ID",
        "BD",
        [{"track_index": 0, "raw_filename": "title_t00.mkv", "duration_seconds": 6120, "resolution": "1920x1080"}],
        sample_images=[img1, img2],
        subtitles_sample="NOD: We are the Leafmen, protectors of the forest.",
    )
    assert res.canonical_title == "Epic"
    assert res.is_animated is True
    assert res.animation_style == "3d_cgi"
    _, call_kwargs = mock_client.models.generate_content.call_args
    contents = call_kwargs["contents"]
    assert len(contents) == 3  # prompt + 2 JPEG parts
    assert "SUBTITLE DIALOGUE SAMPLE" in contents[0]
    assert "LOGICAL_VOLUME_ID" in contents[0]


@pytest.mark.asyncio
async def test_pipeline_logical_volume_id_bd_cgi_auto_selects_10bit_without_pausing(tmp_path: Path):
    store = JobStore(tmp_path / "bd_cgi.db")
    await store.init_db()
    job_id = "job_sinbad"
    disc_label = "LOGICAL_VOLUME_ID"
    staging_dir = tmp_path / "staging"
    raw_dir = _make_raw_disc(staging_dir, job_id, disc_label, [(0, 5200, 4096)])
    await store.create_job(job_id, disc_label, "BD", "/dev/sr8")

    frame_file = staging_dir / "thumbnails" / f"triage_{job_id}_0.jpg"
    frame_file.parent.mkdir(parents=True, exist_ok=True)
    frame_file.write_bytes(b"\xff\xd8\xff\xe0FRAME")

    captured_profiles = []

    async def fake_transcode_track(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        captured_profiles.append((kwargs.get("profile"), kwargs.get("quality")))
        if on_start:
            await on_start({"remote": False})
        if progress_callback:
            progress_callback(100.0, 120.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(return_value=5200)
    fake_analyzer.probe = AsyncMock(return_value={"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    fake_analyzer.extract_triage_preview_frames = AsyncMock(return_value=[frame_file])
    fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="Sinbad! Eris stole the Book of Peace!")
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Logical Volume Id", None, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    triage_res = DiscTriageResult(
        media_type="movie",
        canonical_title="Sinbad: Legend of the Seven Seas",
        year=2003,
        is_animated=True,
        animation_style="3d_cgi",
        confidence=0.94,
        tracks=[TrackTriageDecision(track_index=0, role="main_feature", confidence=0.96)],
    )
    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    fake_matcher.triage_disc = AsyncMock(return_value=triage_res)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "handbrake_quality", 22),
        patch.object(api_main.settings, "pause_on_uncertain_profile", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await process_ripped_tracks(job_id, disc_label, "BD", raw_dir, "/dev/sr8")

    job = await store.get_job(job_id)
    assert job["status"] == "completed"
    assert job["active_profile"] == "bluray_animation"
    assert len(captured_profiles) == 1
    assert captured_profiles[0][0].id == "bluray_animation"
    assert captured_profiles[0][0].encoder == "nvenc_h265_10bit"
    assert captured_profiles[0][1] == 20  # Profile CQ 20, NOT overridden by global handbrake_quality=22


@pytest.mark.asyncio
async def test_pipeline_pauses_on_uncertain_profile_and_resumes_on_confirm(tmp_path: Path):
    import asyncio
    from fastapi.testclient import TestClient

    store = JobStore(tmp_path / "awaiting.db")
    await store.init_db()
    job_id = "job_uncertain"
    disc_label = "MYSTERY_BD"
    staging_dir = tmp_path / "staging"
    raw_dir = _make_raw_disc(staging_dir, job_id, disc_label, [(0, 5600, 4096)])
    await store.create_job(job_id, disc_label, "BD", "/dev/sr6")

    frame_file = staging_dir / "thumbnails" / f"triage_{job_id}_0.jpg"
    frame_file.parent.mkdir(parents=True, exist_ok=True)
    frame_file.write_bytes(b"\xff\xd8\xff\xe0FRAME")

    encoded_profiles = []

    async def fake_transcode_track(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        encoded_profiles.append((kwargs.get("profile").id, kwargs.get("quality")))
        if on_start:
            await on_start({"remote": False})
        if progress_callback:
            progress_callback(100.0, 100.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(return_value=5600)
    fake_analyzer.probe = AsyncMock(return_value={"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    fake_analyzer.extract_triage_preview_frames = AsyncMock(return_value=[frame_file])
    fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Mystery Bd", None, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    uncertain_triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Mystery Movie",
        is_animated=None,
        animation_style="unknown",
        confidence=0.45,
        reasoning="Dark title cards prevent confident visual classification.",
    )
    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    fake_matcher.triage_disc = AsyncMock(return_value=uncertain_triage)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "pause_on_uncertain_profile", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        task = asyncio.create_task(process_ripped_tracks(job_id, disc_label, "BD", raw_dir, "/dev/sr6"))
        for _ in range(40):
            if job_id in api_main.pending_profile_confirmations:
                break
            await asyncio.sleep(0.05)

        assert job_id in api_main.pending_profile_confirmations
        paused_job = await store.get_job(job_id)
        assert paused_job["status"] == "awaiting_profile"
        assert api_main.active_job_progress_cache[job_id]["preview_thumbnails"] == [f"/thumbnails/triage_{job_id}_0.jpg"]

        client = TestClient(api_main.app)
        resp = client.post(
            "/api/transcoding/confirm-profile",
            json={"job_id": job_id, "profile_id": "bluray_animation"},
        )
        assert resp.status_code == 200
        assert resp.json()["profile_id"] == "bluray_animation"

        await asyncio.wait_for(task, timeout=5.0)

    final_job = await store.get_job(job_id)
    assert final_job["status"] == "completed"
    assert final_job["active_profile"] == "bluray_animation"
    assert encoded_profiles == [("bluray_animation", 20)]


def test_parse_bluray_meta_xml():
    from backend.core.drive_manager import DriveManager

    valid_xml = """<?xml version="1.0" encoding="utf-8"?>
<disclib xmlns="urn:BDA:bdmv;disclib">
  <di:discinfo xmlns:di="urn:BDA:bdmv;discinfo">
    <di:title>
      <di:name>  Sinbad: Legend of the Seven Seas  </di:name>
    </di:title>
  </di:discinfo>
</disclib>"""
    assert DriveManager._parse_bluray_meta_xml(valid_xml) == "Sinbad: Legend of the Seven Seas"

    placeholder_xml = """<disclib><title><name>LOGICAL_VOLUME_ID</name></title></disclib>"""
    assert DriveManager._parse_bluray_meta_xml(placeholder_xml) is None
    assert DriveManager._parse_bluray_meta_xml("<broken") is None


def test_movie_multi_angle_deduplication_brave_with_makemkv_meta():
    track_durations = [
        {"track_index": 2, "raw_filename": "Brave_t02.mkv", "duration_seconds": 411, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 400_000_000},
        {"track_index": 12, "raw_filename": "Brave_t12.mkv", "duration_seconds": 5617, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 24_000_000_000, "chapter_count": 37, "source_file": "00800.mpls", "segment_map": ["101", "105", "109"]},
        {"track_index": 14, "raw_filename": "Brave_t14.mkv", "duration_seconds": 5652, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 24_100_000_000, "chapter_count": 37, "source_file": "00801.mpls", "segment_map": ["102", "105", "110"]},
        {"track_index": 15, "raw_filename": "Brave_t15.mkv", "duration_seconds": 5652, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 24_100_000_000, "chapter_count": 37, "source_file": "00802.mpls", "segment_map": ["103", "105", "111"]},
        {"track_index": 19, "raw_filename": "Brave_t19.mkv", "duration_seconds": 4765, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 19_000_000_000, "chapter_count": 0, "source_file": "00105.m2ts", "segment_map": ["105"]},
    ]
    triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Brave",
        year=2012,
        is_animated=True,
        animation_style="3d_cgi",
        confidence=0.98,
        tracks=[
            TrackTriageDecision(track_index=2, role="extra", title="Bonus", confidence=0.95),
            TrackTriageDecision(track_index=12, role="main_feature", title="Brave", confidence=0.99),
            TrackTriageDecision(track_index=14, role="main_feature", title="Brave", confidence=0.99),
            TrackTriageDecision(track_index=15, role="main_feature", title="Brave", confidence=0.99),
            TrackTriageDecision(track_index=19, role="main_feature", title="Brave", confidence=0.95),
        ],
    )
    plan = build_triage_plan(triage, track_durations, exclude_extras=True)
    assert plan.skipped_extra_indices == {2}
    assert plan.duplicate_movie_indices == {14, 15, 19}
    assert 12 not in plan.duplicate_movie_indices
    assert plan.ambiguous_movie_clusters == []


def test_movie_multi_angle_deduplication_without_sidecar_and_extended_cut_guardrail():
    from backend.intelligence.disc_triage import detect_movie_duplicate_tracks, pick_deterministic_movie_winner

    # 1. No MakeMKV sidecar: chapter counts 37/37/37/0 and durations 5617/5652/5652/4765
    no_sidecar_tracks = [
        {"track_index": 12, "raw_filename": "Brave_t12.mkv", "duration_seconds": 5617, "video_width": 1920, "video_height": 1080, "chapter_count": 37},
        {"track_index": 14, "raw_filename": "Brave_t14.mkv", "duration_seconds": 5652, "video_width": 1920, "video_height": 1080, "chapter_count": 37},
        {"track_index": 15, "raw_filename": "Brave_t15.mkv", "duration_seconds": 5652, "video_width": 1920, "video_height": 1080, "chapter_count": 37},
        {"track_index": 19, "raw_filename": "Brave_t19.mkv", "duration_seconds": 4765, "video_width": 1920, "video_height": 1080, "chapter_count": 0},
    ]
    dup, _reasons, amb = detect_movie_duplicate_tracks(no_sidecar_tracks, set())
    assert dup == {19}
    assert amb == [[12, 14, 15]]
    winner, _ = pick_deterministic_movie_winner([t for t in no_sidecar_tracks if t["track_index"] in amb[0]])
    assert winner["track_index"] == 12

    # 2. Genuine Theatrical + Extended Cut (>15m / 4 chapters apart) are BOTH kept
    theatrical_ext = [
        {"track_index": 0, "raw_filename": "LOTR_t00.mkv", "duration_seconds": 6961, "video_width": 1920, "video_height": 1080, "chapter_count": 20},
        {"track_index": 1, "raw_filename": "LOTR_t01.mkv", "duration_seconds": 7920, "video_width": 1920, "video_height": 1080, "chapter_count": 24},
    ]
    dup_ext, _, amb_ext = detect_movie_duplicate_tracks(theatrical_ext, set())
    assert dup_ext == set()
    assert amb_ext == []

    # 3. Screen Pass obfuscated disc (>6 identical playlists without 00800.mpls) is NOT touched
    screen_pass = [
        {"track_index": i, "raw_filename": f"Lionsgate_t{i:02d}.mkv", "duration_seconds": 6120 + (i % 3), "video_width": 1920, "video_height": 1080, "chapter_count": 16}
        for i in range(12)
    ]
    dup_sp, _, amb_sp = detect_movie_duplicate_tracks(screen_pass, set())
    assert dup_sp == set()
    assert amb_sp == []


@pytest.mark.asyncio
async def test_pipeline_movie_disc_skips_localized_duplicates_and_uses_visual_selector(tmp_path: Path):
    from backend.core.ripper import MAKEMKV_META_FILENAME

    store = JobStore(tmp_path / "movie_dedup.db")
    await store.init_db()

    # Part A: With MakeMKV sidecar (00800/00801/00802.mpls + 00105.m2ts) -> only t12 transcoded
    job_a = "job_brave_meta"
    staging_a = tmp_path / "staging_a"
    raw_a = _make_raw_disc(
        staging_a,
        job_a,
        "BRAVE",
        [(12, 5617, 2400), (14, 5652, 2400), (15, 5652, 2400), (19, 4765, 2000)],
    )
    (raw_a / MAKEMKV_META_FILENAME).write_text(
        json.dumps({
            "BRAVE_t12.mkv": {"source_file": "00800.mpls", "chapters": 37, "segment_map": ["101", "105", "109"]},
            "BRAVE_t14.mkv": {"source_file": "00801.mpls", "chapters": 37, "segment_map": ["102", "105", "110"]},
            "BRAVE_t15.mkv": {"source_file": "00802.mpls", "chapters": 37, "segment_map": ["103", "105", "111"]},
            "BRAVE_t19.mkv": {"source_file": "00105.m2ts", "chapters": 0, "segment_map": ["105"]},
        }),
        encoding="utf-8",
    )
    await store.create_job(job_a, "BRAVE", "BD", "/dev/sr6")

    transcoded_a: list[str] = []

    async def fake_transcode_a(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        transcoded_a.append(Path(input_file).name)
        if progress_callback:
            progress_callback(100.0, 100.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_tx_a = MagicMock()
    fake_tx_a.transcode_track = fake_transcode_a
    fake_tx_a.cancel = AsyncMock()

    dur_map_a = {"BRAVE_t12.mkv": 5617, "BRAVE_t14.mkv": 5652, "BRAVE_t15.mkv": 5652, "BRAVE_t19.mkv": 4765}
    ch_map_a = {"BRAVE_t12.mkv": 37, "BRAVE_t14.mkv": 37, "BRAVE_t15.mkv": 37, "BRAVE_t19.mkv": 0}

    fake_analyzer_a = MagicMock()
    fake_analyzer_a.get_duration = AsyncMock(side_effect=lambda p: dur_map_a.get(Path(p).name, 5617))
    fake_analyzer_a.probe = AsyncMock(
        side_effect=lambda p: {
            "streams": [{"codec_type": "video", "width": 1920, "height": 1080}],
            "chapters": [{"end_time": "262.0"}] * ch_map_a[Path(p).name],
        }
    )
    fake_analyzer_a.extract_triage_preview_frames = AsyncMock(return_value=[])
    fake_analyzer_a.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer_a.extract_thumbnail = AsyncMock(return_value=None)
    fake_analyzer_a.extract_frame_at = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Brave", None, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=True)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    triage_a = DiscTriageResult(
        media_type="movie",
        canonical_title="Brave",
        year=2012,
        is_animated=True,
        animation_style="3d_cgi",
        confidence=0.98,
        tracks=[
            TrackTriageDecision(track_index=i, role="main_feature", title="Brave", confidence=0.99)
            for i in (12, 14, 15, 19)
        ],
    )
    fake_matcher_a = MagicMock()
    fake_matcher_a.api_key = "test-key"
    fake_matcher_a.client = MagicMock()
    fake_matcher_a.triage_disc = AsyncMock(return_value=triage_a)
    fake_matcher_a.select_english_feature_track = AsyncMock(return_value=None)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_a),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher_a),
        patch.object(api_main, "transcoder", fake_tx_a),
        patch.object(api_main, "media_analyzer", fake_analyzer_a),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await process_ripped_tracks(job_a, "BRAVE", "BD", raw_a, "/dev/sr6")

    assert transcoded_a == ["BRAVE_t12.mkv"]
    tracks_a = {t["track_index"]: t for t in await store.get_tracks_for_job(job_a)}
    assert tracks_a[12]["status"] == "staged"
    assert all(tracks_a[i]["status"] == "ignored" for i in (14, 15, 19))

    # Part B: Without MakeMKV sidecar -> visual selector chooses track 12 over localized clones 14/15
    job_b = "job_brave_vis"
    staging_b = tmp_path / "staging_b"
    raw_b = _make_raw_disc(
        staging_b,
        job_b,
        "BRAVE",
        [(12, 5652, 2400), (14, 5652, 2400), (15, 5652, 2400)],
    )
    await store.create_job(job_b, "BRAVE", "BD", "/dev/sr6")

    transcoded_b: list[str] = []

    async def fake_transcode_b(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        transcoded_b.append(Path(input_file).name)
        if progress_callback:
            progress_callback(100.0, 100.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_tx_b = MagicMock()
    fake_tx_b.transcode_track = fake_transcode_b
    fake_tx_b.cancel = AsyncMock()

    async def fake_extract_frame_at(video_path: Path, output_path: Path, ts: int):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\xff\xd8\xff\xe0TITLE")
        return output_path

    fake_analyzer_b = MagicMock()
    fake_analyzer_b.get_duration = AsyncMock(return_value=5652)
    fake_analyzer_b.probe = AsyncMock(
        return_value={
            "streams": [{"codec_type": "video", "width": 1920, "height": 1080}],
            "chapters": [{"end_time": "262.0"}] * 37,
        }
    )
    fake_analyzer_b.extract_triage_preview_frames = AsyncMock(return_value=[])
    fake_analyzer_b.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer_b.extract_thumbnail = AsyncMock(return_value=None)
    fake_analyzer_b.extract_frame_at = AsyncMock(side_effect=fake_extract_frame_at)

    fake_matcher_b = MagicMock()
    fake_matcher_b.api_key = "test-key"
    fake_matcher_b.model_name = "gemini-3.8-flash"
    fake_matcher_b.client = MagicMock()
    fake_matcher_b.triage_disc = AsyncMock(return_value=triage_a)
    fake_matcher_b.select_english_feature_track = AsyncMock(
        return_value=(14, 0.97, "English title card 'BRAVE' visible on track 14")
    )
    emit_log_b = AsyncMock()

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_b),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher_b),
        patch.object(api_main, "transcoder", fake_tx_b),
        patch.object(api_main, "media_analyzer", fake_analyzer_b),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=emit_log_b),
    ):
        await process_ripped_tracks(job_b, "BRAVE", "BD", raw_b, "/dev/sr6")

    fake_matcher_b.select_english_feature_track.assert_awaited_once()
    assert transcoded_b == ["BRAVE_t14.mkv"]
    tracks_b = {t["track_index"]: t for t in await store.get_tracks_for_job(job_b)}
    assert tracks_b[14]["status"] == "staged"
    assert tracks_b[12]["status"] == "ignored"
    assert tracks_b[15]["status"] == "ignored"
    ai_logs_b = [(c.args[0], c.args[1]) for c in emit_log_b.await_args_list if len(c.args) >= 2]
    assert any("AI disc triage (gemini-3.8-flash): analyzing 'BRAVE'" in msg and lvl == "ai" for msg, lvl in ai_logs_b)
    assert any("AI branch check (gemini-3.8-flash): comparing 3 title-card frame(s)" in msg and lvl == "ai" for msg, lvl in ai_logs_b)
    assert any("AI branch result: kept Track #15 ('BRAVE_t14.mkv', conf 97%)" in msg and lvl == "ai" for msg, lvl in ai_logs_b)


def test_detect_duplicate_feature_tracks_skips_unchaptered_equal_duration_twin():
    # Track 7 = 6108s with 55 chapters (real feature); Track 19 = 6108s with 0 chapters (raw .m2ts twin)
    tracks = [
        {"track_index": 0, "duration_seconds": 4204, "chapter_count": 3, "video_width": 720, "video_height": 480, "source_file": "00001.mpls"},
        {"track_index": 7, "duration_seconds": 6108, "chapter_count": 55, "video_width": 1920, "video_height": 1080, "source_file": "00800.mpls"},
        {"track_index": 19, "duration_seconds": 6108, "chapter_count": 0, "video_width": 1920, "video_height": 1080, "source_file": "00010.m2ts"},
        {"track_index": 20, "duration_seconds": 6150, "chapter_count": 0, "video_width": 1920, "video_height": 1080},
    ]
    dup_indices, dup_reasons, ambiguous = detect_movie_duplicate_tracks(tracks, set())
    assert ambiguous == []
    assert 19 in dup_indices
    assert 20 in dup_indices
    assert 7 not in dup_indices
    assert 0 not in dup_indices
    assert "raw .m2ts" in dup_reasons[19].lower() or "unchaptered raw stream" in dup_reasons[19].lower()
    assert dup_reasons[20] == "Unchaptered raw stream duplicate of chaptered main feature"

    # Standalone 0-chapter feature with no chaptered feature on the disc must NOT be skipped
    solo_tracks = [
        {"track_index": 0, "duration_seconds": 6108, "chapter_count": 0, "video_width": 1920, "video_height": 1080},
    ]
    solo_dups, solo_reasons, solo_ambig = detect_movie_duplicate_tracks(solo_tracks, set())
    assert solo_dups == set()
    assert solo_reasons == {}
    assert solo_ambig == []


@pytest.mark.asyncio
async def test_pipeline_tmdb_movie_runtime_check_flags_shorter_bonus_track_as_extra(tmp_path: Path):
    store = JobStore(tmp_path / "tmdb_movie.db")
    await store.init_db()
    job_id = "job_wiz_tmdb"
    disc_label = "WIZARD_OF_OZ"
    staging_dir = tmp_path / "staging"

    # t00 = 70m bonus documentary (4204s), t07 = 101m main feature (6108s)
    track_specs = [
        (0, 4204, 1024),
        (7, 6108, 4096),
    ]
    dur_map = {f"{disc_label}_t{tidx:02d}.mkv": dur for tidx, dur, _ in track_specs}
    raw_dir = _make_raw_disc(staging_dir, job_id, disc_label, track_specs)
    await store.create_job(job_id, disc_label, "BD", "/dev/sr0")

    async def fake_transcode_track(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        if progress_callback:
            progress_callback(100.0, 90.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(side_effect=lambda p: 6108 if "t07" in p.name else 4204)
    fake_analyzer.probe = AsyncMock(
        side_effect=lambda p: {
            "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}],
            "chapters": [{"id": 0}] * (55 if "t07" in p.name else 3),
        }
    )
    fake_analyzer.extract_triage_preview_frames = AsyncMock(return_value=[])
    fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Wizard Of Oz", None, None)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.search_movie = AsyncMock(return_value={
        "id": 630,
        "source": "tmdb",
        "title": "The Wizard of Oz",
        "year": 1939,
        "runtime_minutes": 102,
        "runtime_seconds": 6120,
        "is_animated": False,
        "genres": ["Adventure", "Fantasy"],
    })
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    # Suppose AI triage ambiguously labeled both tracks as main_feature with exclude_extras=False
    triage_res = DiscTriageResult(
        media_type="movie",
        canonical_title="The Wizard of Oz",
        year=1939,
        is_animated=False,
        confidence=0.96,
        tracks=[
            TrackTriageDecision(track_index=0, role="main_feature", title="Making of Oz", confidence=0.80),
            TrackTriageDecision(track_index=7, role="main_feature", title="The Wizard of Oz", confidence=0.98),
        ],
    )
    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    fake_matcher.triage_disc = AsyncMock(return_value=triage_res)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "exclude_extras", False),
        patch.object(api_main.settings, "skip_play_all_tracks", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "pause_on_uncertain_profile", False),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await process_ripped_tracks(job_id, disc_label, "BD", raw_dir, "/dev/sr0")

    tracks = {t["track_index"]: t for t in await store.get_tracks_for_job(job_id)}
    assert tracks[7]["canonical_title"] == "The Wizard of Oz"
    assert tracks[0]["canonical_title"] == "Making of Oz"
    assert "TMDB runtime check" in (tracks[0]["reasoning"] or "")


@pytest.mark.asyncio
async def test_extract_triage_preview_frames_supports_alt_fractions_and_suffix(tmp_path: Path):
    from backend.intelligence.media_analyzer import MediaAnalyzer

    analyzer = MediaAnalyzer()
    video = tmp_path / "feature.mkv"
    video.write_bytes(b"0" * 100)
    out_dir = tmp_path / "thumbs"

    recorded_cmds: list[list[str]] = []

    async def fake_exec(*cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        out_path = Path(cmd[-1])
        out_path.write_bytes(b"x" * 3000)

        class _Proc:
            async def communicate(self):
                return b"", b""

        return _Proc()

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
        frames = await analyzer.extract_triage_preview_frames(
            video,
            out_dir,
            "job123",
            duration_sec=1000,
            fractions=(0.25, 0.55, 0.85),
            suffix="alt",
        )

    assert [p.name for p in frames] == [
        "triage_job123_alt_0.jpg",
        "triage_job123_alt_1.jpg",
        "triage_job123_alt_2.jpg",
    ]
    assert [cmd[cmd.index("-ss") + 1] for cmd in recorded_cmds] == ["250", "550", "850"]


@pytest.mark.asyncio
async def test_triage_retries_with_alternate_frames_then_text_only_on_empty_response(tmp_path: Path):
    store = JobStore(tmp_path / "triage_retry.db")
    await store.init_db()

    for scenario in ("alt_succeeds", "text_only_succeeds"):
        job_id = f"job_{scenario}"
        staging_dir = tmp_path / f"stg_{scenario}"
        raw_dir = _make_raw_disc(staging_dir, job_id, "FLIGHT OF THE NAVIGATOR", [(0, 5400, 2400)])
        thumbs_dir = staging_dir / "thumbnails"
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        init_frame = thumbs_dir / f"triage_{job_id}_0.jpg"
        init_frame.write_bytes(b"a" * 3000)
        alt_frame = thumbs_dir / f"triage_{job_id}_alt_0.jpg"
        alt_frame.write_bytes(b"b" * 3000)

        await store.create_job(job_id, "FLIGHT OF THE NAVIGATOR", "BD", "/dev/sr6")

        async def fake_transcode(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_bytes(b"encoded")
            return output_file

        fake_tx = MagicMock()
        fake_tx.transcode_track = fake_transcode
        fake_tx.cancel = AsyncMock()

        frame_calls = []

        async def fake_frames(video_path, output_dir, jid, duration_sec=0, fractions=(0.15, 0.45, 0.75), suffix=""):
            frame_calls.append((fractions, suffix))
            return [alt_frame] if suffix == "alt" else [init_frame]

        fake_analyzer = MagicMock()
        fake_analyzer.get_duration = AsyncMock(return_value=5400)
        fake_analyzer.probe = AsyncMock(
            return_value={"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}]}
        )
        fake_analyzer.extract_triage_preview_frames = fake_frames
        fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="")
        fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

        fake_fetcher = MagicMock()
        fake_fetcher.clean_disc_title.return_value = ("Flight Of The Navigator", None, None)
        fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
        fake_fetcher.search_show = AsyncMock(return_value=None)
        fake_fetcher.search_movie = AsyncMock(return_value=None)
        fake_fetcher.is_show_animated = AsyncMock(return_value=False)
        fake_fetcher.map_disc_tracks_deterministically.return_value = []
        fake_fetcher.boxset_registry = None

        good_res = DiscTriageResult(
            media_type="movie",
            canonical_title="Flight of the Navigator",
            year=1986,
            is_animated=False,
            animation_style="none",
            confidence=0.96,
            reasoning="Live-action 1986 sci-fi film.",
        )
        triage_calls = []

        async def fake_triage(disc_label, disc_type, tracks, sample_images=None, subtitles_sample=""):
            triage_calls.append(list(sample_images or []))
            if scenario == "alt_succeeds" and len(triage_calls) == 1:
                raise ValueError("Empty response text returned from Gemini (block_reason=SAFETY)")
            if scenario == "text_only_succeeds" and len(triage_calls) <= 2:
                raise ValueError("Empty response text returned from Gemini (block_reason=SAFETY)")
            return good_res

        fake_matcher = MagicMock()
        fake_matcher.api_key = "test-key"
        fake_matcher.client = MagicMock()
        fake_matcher.model_name = "gemini-test"
        fake_matcher.triage_disc = AsyncMock(side_effect=fake_triage)

        with (
            patch.object(api_main, "job_store", store),
            patch.object(api_main.settings, "staging_dir", staging_dir),
            patch.object(api_main.settings, "transcode_enabled", True),
            patch.object(api_main.settings, "review_mode", True),
            patch.object(api_main.settings, "quality_profile", "auto"),
            patch.object(api_main.settings, "pause_on_uncertain_profile", True),
            patch.object(api_main.settings, "pre_transcode_ai_triage", True),
            patch.object(api_main.settings, "gemini_api_key", "test-key"),
            patch.object(api_main, "gemini_matcher", fake_matcher),
            patch.object(api_main, "transcoder", fake_tx),
            patch.object(api_main, "media_analyzer", fake_analyzer),
            patch.object(api_main, "metadata_fetcher", fake_fetcher),
            patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
            patch.object(api_main, "broadcast_ws", new=AsyncMock()),
            patch.object(api_main, "emit_log", new=AsyncMock()),
        ):
            await asyncio.wait_for(
                process_ripped_tracks(job_id, "FLIGHT OF THE NAVIGATOR", "BD", raw_dir, "/dev/sr6"),
                timeout=5.0,
            )

        assert job_id not in api_main.pending_profile_confirmations
        final_job = await store.get_job(job_id)
        assert final_job["status"] == "completed"
        assert final_job["active_profile"] == "bluray_live_action"
        assert frame_calls == [((0.15, 0.45, 0.75), ""), ((0.25, 0.55, 0.85), "alt")]
        if scenario == "alt_succeeds":
            assert triage_calls == [[init_frame], [alt_frame]]
        else:
            assert triage_calls == [[init_frame], [alt_frame], []]


@pytest.mark.asyncio
async def test_tmdb_movie_match_prevents_profile_pause_when_triage_fails(tmp_path: Path):
    store = JobStore(tmp_path / "tmdb_movie_certain.db")
    await store.init_db()
    job_id = "job_flight_tmdb"
    staging_dir = tmp_path / "stg_flight"
    raw_dir = _make_raw_disc(staging_dir, job_id, "FLIGHT OF THE NAVIGATOR", [(0, 5400, 2400)])
    await store.create_job(job_id, "FLIGHT OF THE NAVIGATOR", "BD", "/dev/sr6")

    async def fake_transcode(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_tx = MagicMock()
    fake_tx.transcode_track = fake_transcode
    fake_tx.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(return_value=5400)
    fake_analyzer.probe = AsyncMock(
        return_value={"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}]}
    )
    fake_analyzer.extract_triage_preview_frames = AsyncMock(return_value=[])
    fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Flight Of The Navigator", None, None)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.search_movie = AsyncMock(
        return_value={
            "id": 10122,
            "source": "tmdb",
            "title": "Flight of the Navigator",
            "year": 1986,
            "runtime_minutes": 90,
            "runtime_seconds": 5400,
            "is_animated": False,
        }
    )
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.client = MagicMock()
    fake_matcher.model_name = "gemini-test"
    fake_matcher.triage_disc = AsyncMock(side_effect=ValueError("Empty response text returned from Gemini"))

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "pause_on_uncertain_profile", True),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_tx),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await asyncio.wait_for(
            process_ripped_tracks(job_id, "FLIGHT OF THE NAVIGATOR", "BD", raw_dir, "/dev/sr6"),
            timeout=5.0,
        )

    assert job_id not in api_main.pending_profile_confirmations
    final_job = await store.get_job(job_id)
    assert final_job["status"] == "completed"
    assert final_job["active_profile"] == "bluray_live_action"


def test_pick_deterministic_movie_winner_audio_and_size_priority():
    from backend.intelligence.disc_triage import pick_deterministic_movie_winner

    # 1. Goonies scenario: t00 is 2.0 stereo only; t01 is 5.1 TrueHD + commentary
    goonies_cluster = [
        {
            "track_index": 0,
            "raw_filename": "The Goonies_t00.mkv",
            "duration_seconds": 6835,
            "chapter_count": 32,
            "raw_size_bytes": 22 * 1024**3,
            "audio_track_count": 1,
            "max_audio_channels": 2,
            "has_lossless_audio": False,
            "has_english_surround": False,
            "audio_summary": "ac3 2.0 (eng) [Stereo]",
        },
        {
            "track_index": 1,
            "raw_filename": "The Goonies_t01.mkv",
            "duration_seconds": 6835,
            "chapter_count": 32,
            "raw_size_bytes": 24 * 1024**3,
            "audio_track_count": 3,
            "max_audio_channels": 6,
            "has_lossless_audio": True,
            "has_english_surround": True,
            "audio_summary": "truehd 5.1 (eng), ac3 5.1 (eng), ac3 2.0 (eng) [Commentary]",
        },
    ]
    winner, reason = pick_deterministic_movie_winner(goonies_cluster)
    assert winner["track_index"] == 1
    assert "Primary audio priority" in reason
    assert "truehd 5.1" in reason

    # 2. Spirited Away scenario: storyboard is 16 GB 5.1 AC-3; finished film is 26 GB 5.1 DTS-HD MA
    spirited_cluster = [
        {
            "track_index": 1,
            "raw_filename": "Spirited Away_t01.mkv",
            "duration_seconds": 7475,
            "chapter_count": 28,
            "raw_size_bytes": 16 * 1024**3,
            "audio_track_count": 2,
            "max_audio_channels": 6,
            "has_lossless_audio": False,
            "has_english_surround": True,
            "audio_summary": "ac3 5.1 (eng), ac3 5.1 (jpn)",
        },
        {
            "track_index": 2,
            "raw_filename": "Spirited Away_t02.mkv",
            "duration_seconds": 7475,
            "chapter_count": 28,
            "raw_size_bytes": 26 * 1024**3,
            "audio_track_count": 2,
            "max_audio_channels": 6,
            "has_lossless_audio": True,
            "has_english_surround": True,
            "audio_summary": "dts 5.1 (eng), dts 5.1 (jpn)",
        },
    ]
    winner_sa, reason_sa = pick_deterministic_movie_winner(spirited_cluster)
    assert winner_sa["track_index"] == 2
    assert "Primary audio priority" in reason_sa

    # 3. Equal audio, >10% smaller storyboard/PiP video -> picks larger main feature
    size_cluster = [
        {
            "track_index": 1,
            "raw_filename": "Ghibli_t01.mkv",
            "duration_seconds": 7475,
            "chapter_count": 28,
            "raw_size_bytes": 16 * 1024**3,
            "audio_track_count": 1,
            "max_audio_channels": 6,
            "has_lossless_audio": False,
            "has_english_surround": True,
        },
        {
            "track_index": 2,
            "raw_filename": "Ghibli_t02.mkv",
            "duration_seconds": 7475,
            "chapter_count": 28,
            "raw_size_bytes": 26 * 1024**3,
            "audio_track_count": 1,
            "max_audio_channels": 6,
            "has_lossless_audio": False,
            "has_english_surround": True,
        },
    ]
    winner_sz, reason_sz = pick_deterministic_movie_winner(size_cluster)
    assert winner_sz["track_index"] == 2
    assert "bitrate/size" in reason_sz

    # 4. Equal audio & <1% size jitter -> respects playlist order / shorter theatrical cut
    jitter_cluster = [
        {
            "track_index": 0,
            "raw_filename": "Clone_t00.mkv",
            "duration_seconds": 5652,
            "chapter_count": 37,
            "source_file": "00802.mpls",
            "raw_size_bytes": int(28.15 * 1024**3),
            "audio_track_count": 2,
            "max_audio_channels": 6,
            "has_lossless_audio": True,
            "has_english_surround": True,
        },
        {
            "track_index": 1,
            "raw_filename": "Clone_t01.mkv",
            "duration_seconds": 5652,
            "chapter_count": 37,
            "source_file": "00801.mpls",
            "raw_size_bytes": int(28.12 * 1024**3),
            "audio_track_count": 2,
            "max_audio_channels": 6,
            "has_lossless_audio": True,
            "has_english_surround": True,
        },
    ]
    winner_jit, reason_jit = pick_deterministic_movie_winner(jitter_cluster)
    assert winner_jit["track_index"] == 1
    assert "Playlist order priority" in reason_jit


@pytest.mark.asyncio
async def test_select_english_feature_track_attaches_two_frames_and_metadata(tmp_path: Path):
    imgs = []
    for name in ("t1_open.jpg", "t1_mid.jpg", "t2_open.jpg", "t2_mid.jpg"):
        p = tmp_path / name
        p.write_bytes(b"\xff\xd8\xff\xe0" + name.encode())
        imgs.append(p)

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text=json.dumps({
            "selected_track_index": 2,
            "confidence": 0.96,
            "reasoning": "Track 2 shows finished full-color animation and lossless 5.1 audio; track 1 shows storyboard sketches.",
        })
    )
    matcher.client = mock_client

    candidates = [
        {
            "track_index": 1,
            "raw_filename": "Spirited Away_t01.mkv",
            "duration_seconds": 7475,
            "source_file": "unknown",
            "raw_size_bytes": 18 * 1024**3,
            "audio_track_count": 1,
            "max_audio_channels": 2,
            "audio_summary": "ac3 2.0 (eng) [Stereo]",
            "video_stream_count": 2,
            "image_paths": [imgs[0], imgs[1]],
        },
        {
            "track_index": 2,
            "raw_filename": "Spirited Away_t02.mkv",
            "duration_seconds": 7475,
            "source_file": "unknown",
            "raw_size_bytes": 26 * 1024**3,
            "audio_track_count": 2,
            "max_audio_channels": 6,
            "audio_summary": "dts 5.1 (eng), dts 5.1 (jpn)",
            "video_stream_count": 1,
            "image_paths": [imgs[2], imgs[3]],
        },
    ]

    result = await matcher.select_english_feature_track("Spirited Away", candidates)
    assert result is not None
    sel_idx, conf, _reason = result
    assert sel_idx == 2
    assert conf == 0.96

    call_contents = mock_client.models.generate_content.call_args.kwargs["contents"]
    prompt_text = call_contents[0]
    assert "storyboard" in prompt_text.lower()
    assert "picture-in-picture" in prompt_text.lower()
    assert "18.00 GB" in prompt_text
    assert "26.00 GB" in prompt_text
    assert "ac3 2.0 (eng) [Stereo]" in prompt_text
    assert "dts 5.1 (eng)" in prompt_text
    assert "video_streams=2 (possible PiP)" in prompt_text

    labels = [item for item in call_contents[1:] if isinstance(item, str)]
    assert len(labels) == 4
    assert "Opening frame for track_index=1" in labels[0]
    assert "Mid-film frame for track_index=1" in labels[1]
    assert "Opening frame for track_index=2" in labels[2]
    assert "Mid-film frame for track_index=2" in labels[3]


@pytest.mark.asyncio
async def test_pipeline_movie_branch_check_sends_mid_frame_and_falls_back_to_surround(tmp_path: Path):
    store = JobStore(tmp_path / "goonies_dedup.db")
    await store.init_db()
    job_id = "job_goonies_fb"
    staging_dir = tmp_path / "staging"
    raw_dir = _make_raw_disc(
        staging_dir,
        job_id,
        "THE_GOONIES",
        [(0, 6835, 2000), (1, 6835, 2200)],
    )
    await store.create_job(job_id, "THE_GOONIES", "BD", "/dev/sr5")

    transcoded: list[str] = []

    async def fake_transcode(input_file, output_file, preset="", progress_callback=None, on_start=None, **kwargs):
        transcoded.append(Path(input_file).name)
        if progress_callback:
            progress_callback(100.0, 100.0, 0)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"encoded")
        return output_file

    fake_tx = MagicMock()
    fake_tx.transcode_track = fake_transcode
    fake_tx.cancel = AsyncMock()

    probe_map = {
        "THE_GOONIES_t00.mkv": {
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080},
                {"codec_type": "audio", "codec_name": "ac3", "channels": 2, "tags": {"language": "eng", "title": "Stereo"}},
            ],
            "chapters": [{"end_time": "240.0"}] * 32,
        },
        "THE_GOONIES_t01.mkv": {
            "streams": [
                {"codec_type": "video", "width": 1920, "height": 1080},
                {"codec_type": "audio", "codec_name": "truehd", "channels": 6, "tags": {"language": "eng", "title": "Surround"}},
                {"codec_type": "audio", "codec_name": "ac3", "channels": 2, "tags": {"language": "eng", "title": "Commentary"}},
            ],
            "chapters": [{"end_time": "240.0"}] * 32,
        },
    }

    frame_calls: list[tuple[str, int]] = []

    async def fake_extract_frame_at(video_path: Path, output_path: Path, ts: int):
        frame_calls.append((video_path.name, ts))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\xff\xd8\xff\xe0FRAME")
        return output_path

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(return_value=6835)
    fake_analyzer.probe = AsyncMock(side_effect=lambda p: probe_map[Path(p).name])
    fake_analyzer.extract_triage_preview_frames = AsyncMock(return_value=[])
    fake_analyzer.extract_subtitles_sample = AsyncMock(return_value="")
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)
    fake_analyzer.extract_frame_at = AsyncMock(side_effect=fake_extract_frame_at)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("The Goonies", 1985, None)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    triage_res = DiscTriageResult(
        media_type="movie",
        canonical_title="The Goonies",
        year=1985,
        is_animated=False,
        confidence=0.99,
        tracks=[
            TrackTriageDecision(track_index=0, role="main_feature", title="The Goonies", confidence=0.99),
            TrackTriageDecision(track_index=1, role="main_feature", title="The Goonies", confidence=0.99),
        ],
    )
    fake_matcher = MagicMock()
    fake_matcher.api_key = "test-key"
    fake_matcher.model_name = "gemini-test"
    fake_matcher.client = MagicMock()
    fake_matcher.triage_disc = AsyncMock(return_value=triage_res)
    # Simulate inconclusive AI branch result -> fallback MUST still pick TrueHD 5.1 (t01) over Stereo (t00)
    fake_matcher.select_english_feature_track = AsyncMock(return_value=None)

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "quality_profile", "auto"),
        patch.object(api_main.settings, "pre_transcode_ai_triage", True),
        patch.object(api_main.settings, "gemini_api_key", "test-key"),
        patch.object(api_main, "gemini_matcher", fake_matcher),
        patch.object(api_main, "transcoder", fake_tx),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        await process_ripped_tracks(job_id, "THE_GOONIES", "BD", raw_dir, "/dev/sr5")

    # Opening (237s) + mid-film (~35% = 2392s) frames extracted for both candidates
    assert ("THE_GOONIES_t00.mkv", 237) in frame_calls
    assert ("THE_GOONIES_t00.mkv", 2392) in frame_calls
    assert ("THE_GOONIES_t01.mkv", 237) in frame_calls
    assert ("THE_GOONIES_t01.mkv", 2392) in frame_calls

    passed_candidates = fake_matcher.select_english_feature_track.await_args.args[1]
    assert len(passed_candidates[0]["image_paths"]) == 2
    assert passed_candidates[0]["max_audio_channels"] == 2
    assert passed_candidates[1]["has_lossless_audio"] is True
    assert passed_candidates[1]["max_audio_channels"] == 6
    assert "truehd 5.1 (eng)" in passed_candidates[1]["audio_summary"]

    # Deterministic fallback chose t01 (5.1 TrueHD) instead of t00 (2.0 Stereo)
    assert transcoded == ["THE_GOONIES_t01.mkv"]
    tracks = {t["track_index"]: t for t in await store.get_tracks_for_job(job_id)}
    assert tracks[1]["status"] == "staged"
    assert tracks[0]["status"] == "ignored"
    assert "Primary audio priority" in tracks[0]["reasoning"]


def test_build_triage_plan_skips_clockwork_orange_long_bonus_documentary():
    # Real A Clockwork Orange BD layout: 136m 1080p 5.1 feature + 86m 1080p 2.0 doc + shorter extras
    tracks = [
        {
            "track_index": 0,
            "duration_seconds": 8196,
            "raw_size_bytes": 24 * 1024**3,
            "video_width": 1920,
            "video_height": 1080,
            "max_audio_channels": 6,
            "has_english_surround": True,
            "has_lossless_audio": False,
            "chapter_count": 35,
            "source_file": "00001.mpls",
        },
        {
            "track_index": 1,
            "duration_seconds": 330,
            "raw_size_bytes": 600 * 1024**2,
            "video_width": 1920,
            "video_height": 1080,
        },
        {
            "track_index": 2,
            "duration_seconds": 5170,
            "raw_size_bytes": 12 * 1024**3,
            "video_width": 1920,
            "video_height": 1080,
            "max_audio_channels": 2,
            "has_english_surround": False,
            "has_lossless_audio": False,
            "chapter_count": 17,
            "source_file": "00002.mpls",
        },
        {
            "track_index": 3,
            "duration_seconds": 2620,
            "raw_size_bytes": 2 * 1024**3,
            "video_width": 720,
            "video_height": 480,
        },
        {
            "track_index": 4,
            "duration_seconds": 1697,
            "raw_size_bytes": 1 * 1024**3,
            "video_width": 720,
            "video_height": 480,
        },
    ]
    triage = DiscTriageResult(
        media_type="movie",
        canonical_title="A Clockwork Orange",
        year=1971,
        is_animated=False,
        confidence=0.98,
        tracks=[
            TrackTriageDecision(track_index=0, role="main_feature", title="A Clockwork Orange", confidence=0.99),
            TrackTriageDecision(track_index=1, role="extra", title="Short Featurette", confidence=0.96),
            TrackTriageDecision(track_index=2, role="extra", title="O Lucky Malcolm! Documentary", confidence=0.95),
            TrackTriageDecision(track_index=3, role="extra", title="SD Featurette 1", confidence=0.96),
            TrackTriageDecision(track_index=4, role="extra", title="SD Featurette 2", confidence=0.96),
        ],
    )

    plan_excl = build_triage_plan(triage, tracks, exclude_extras=True)
    assert plan_excl.skipped_extra_indices == {1, 2, 3, 4}

    plan_keep = build_triage_plan(triage, tracks, exclude_extras=False)
    assert plan_keep.skipped_extra_indices == set()


def test_build_triage_plan_skips_sd_long_documentary_on_hd_bluray():
    tracks = [
        {
            "track_index": 0,
            "duration_seconds": 5400,  # 90m HD main feature
            "raw_size_bytes": 22 * 1024**3,
            "video_width": 1920,
            "video_height": 1080,
            "max_audio_channels": 6,
            "has_english_surround": True,
        },
        {
            "track_index": 1,
            "duration_seconds": 4500,  # 75m SD doc (>80% of 90m, still SD on HD disc)
            "raw_size_bytes": 3 * 1024**3,
            "video_width": 720,
            "video_height": 480,
            "max_audio_channels": 2,
            "has_english_surround": False,
        },
    ]
    triage = DiscTriageResult(
        media_type="movie",
        canonical_title="Example Film",
        confidence=0.96,
        tracks=[
            TrackTriageDecision(track_index=0, role="main_feature", confidence=0.98),
            TrackTriageDecision(track_index=1, role="extra", title="SD Making-Of", confidence=0.95),
        ],
    )
    plan = build_triage_plan(triage, tracks, exclude_extras=True)
    assert plan.skipped_extra_indices == {1}


def test_build_triage_plan_long_extra_guardrails_protect_non_extras():
    base_main = {
        "track_index": 0,
        "duration_seconds": 8196,
        "raw_size_bytes": 24 * 1024**3,
        "video_width": 1920,
        "video_height": 1080,
        "max_audio_channels": 6,
        "has_english_surround": True,
        "has_lossless_audio": False,
        "segment_map": ["10", "11", "12"],
    }
    base_candidate = {
        "track_index": 1,
        "duration_seconds": 5170,
        "raw_size_bytes": 12 * 1024**3,
        "video_width": 1920,
        "video_height": 1080,
        "max_audio_channels": 2,
        "has_english_surround": False,
        "has_lossless_audio": False,
        "segment_map": ["20", "21"],
    }

    def _run_case(
        *,
        main_override: dict | None = None,
        cand_override: dict | None = None,
        title: str = "A Clockwork Orange",
        triage_conf: float = 0.96,
        main_role: str = "main_feature",
        main_conf: float = 0.98,
        cand_conf: float = 0.95,
    ):
        main_t = {**base_main, **(main_override or {})}
        cand_t = {**base_candidate, **(cand_override or {})}
        triage = DiscTriageResult(
            media_type="movie",
            canonical_title=title,
            confidence=triage_conf,
            tracks=[
                TrackTriageDecision(track_index=0, role=main_role, confidence=main_conf),
                TrackTriageDecision(track_index=1, role="extra", title="Candidate", confidence=cand_conf),
            ],
        )
        return build_triage_plan(triage, [main_t, cand_t], exclude_extras=True)

    # Alternate cut (similar duration: 120m / 136m ~= 88%) -> protected
    assert 1 not in _run_case(cand_override={"duration_seconds": 7200}).skipped_extra_indices

    # Seamless-branching cut sharing a segment with main feature -> protected
    assert 1 not in _run_case(cand_override={"segment_map": ["11", "99"]}).skipped_extra_indices

    # Second feature with surround audio (double-feature Blu-ray) -> protected
    assert 1 not in _run_case(
        cand_override={"max_audio_channels": 6, "has_english_surround": True}
    ).skipped_extra_indices

    # Second feature with lossless audio -> protected
    assert 1 not in _run_case(cand_override={"has_lossless_audio": True}).skipped_extra_indices

    # Multi-movie / double-feature canonical titles -> protected
    assert 1 not in _run_case(title="Grindhouse / Planet Terror").skipped_extra_indices
    assert 1 not in _run_case(title="Sci-Fi Double Feature").skipped_extra_indices

    # Lower AI confidence -> protected
    assert 1 not in _run_case(cand_conf=0.90).skipped_extra_indices
    assert 1 not in _run_case(triage_conf=0.88).skipped_extra_indices

    # No confirmed main_feature anchor -> protected
    assert 1 not in _run_case(main_role="unknown", main_conf=0.50).skipped_extra_indices

    # English master playlist (.mpls 00800) -> protected
    assert 1 not in _run_case(cand_override={"source_file": "00800.mpls"}).skipped_extra_indices


@pytest.mark.asyncio
async def test_triage_disc_prompt_includes_audio_metadata():
    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    matcher.client = mock_client

    payload = {
        "media_type": "movie",
        "canonical_title": "A Clockwork Orange",
        "year": 1971,
        "season": None,
        "is_animated": False,
        "animation_style": "none",
        "confidence": 0.98,
        "reasoning": "Single feature plus stereo documentary extra.",
        "tracks": [
            {"track_index": 0, "role": "main_feature", "title": "A Clockwork Orange", "confidence": 0.99},
            {"track_index": 2, "role": "extra", "title": "O Lucky Malcolm!", "confidence": 0.95},
        ],
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(payload))

    await matcher.triage_disc(
        "A_CLOCKWORK_ORANGE",
        "BD",
        [
            {
                "track_index": 0,
                "raw_filename": "title_t00.mkv",
                "duration_seconds": 8196,
                "resolution": "1920x1080",
                "raw_size_bytes": 24 * 1024**3,
                "chapter_count": 35,
                "audio_summary": "ac3 5.1 (eng)",
            },
            {
                "track_index": 2,
                "raw_filename": "title_t02.mkv",
                "duration_seconds": 5170,
                "resolution": "1920x1080",
                "raw_size_bytes": 12 * 1024**3,
                "chapter_count": 17,
                "audio_summary": "ac3 2.0 (eng) [Stereo]",
            },
        ],
    )

    sent_prompt = mock_client.models.generate_content.call_args.kwargs["contents"][0]
    assert "audio=ac3 5.1 (eng)" in sent_prompt
    assert "audio=ac3 2.0 (eng) [Stereo]" in sent_prompt
    assert "feature-length bonus documentaries" in sent_prompt




