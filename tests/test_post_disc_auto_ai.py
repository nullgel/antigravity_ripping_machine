import asyncio
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.gemini_matcher import IdentificationResult
from backend.intelligence.library_scanner import get_owned_episodes_for_show
from backend.services.pipeline import process_ripped_tracks
from backend.services.reidentifier import _detect_disc_assignment_anomalies


@pytest.mark.asyncio
async def test_get_owned_episodes_includes_confident_staged_from_other_jobs(tmp_path: Path):
    js = JobStore(tmp_path / "owned_staged.db")
    await js.init_db()

    # Exported episode (always owned)
    await js.create_job("job_exp", "FLINT_S1", "DVD", "/dev/sr0")
    await js.add_track("exp_t0", "job_exp", 0, 1500, "e1.mkv", str(tmp_path / "e1.mkv"))
    await js.update_track(
        "exp_t0",
        canonical_show="The Flintstones",
        canonical_season=1,
        canonical_episode=1,
        canonical_title="The Flintstone Flyer",
        media_type="tv",
        status="exported",
    )

    # Another disc with ai_matched=1 (included) and high confidence non-AI (included)
    await js.create_job("job_other", "FLINT_S3", "DVD", "/dev/sr1")
    await js.add_track("oth_t0", "job_other", 0, 1500, "s3e1.mkv", str(tmp_path / "s3e1.mkv"))
    await js.update_track(
        "oth_t0",
        canonical_show="The Flintstones",
        canonical_season=3,
        canonical_episode=1,
        canonical_title="Dino Goes Hollyrock",
        second_episode=2,
        media_type="tv",
        ai_matched=1,
        confidence=0.92,
        status="staged",
    )
    await js.add_track("oth_t1", "job_other", 1, 1500, "s3e3.mkv", str(tmp_path / "s3e3.mkv"))
    await js.update_track(
        "oth_t1",
        canonical_show="The Flintstones",
        canonical_season=3,
        canonical_episode=3,
        canonical_title="Barney the Invisible",
        media_type="tv",
        ai_matched=0,
        confidence=0.90,
        status="staged",
    )

    # Concurrent disc with low-confidence placeholder (must be ignored)
    await js.create_job("job_placeholder", "FLINT_S6", "DVD", "/dev/sr2")
    await js.add_track("pl_t0", "job_placeholder", 0, 1500, "pl.mkv", str(tmp_path / "pl.mkv"))
    await js.update_track(
        "pl_t0",
        canonical_show="The Flintstones",
        canonical_season=6,
        canonical_episode=1,
        canonical_title="Episode 1",
        media_type="tv",
        ai_matched=0,
        confidence=0.50,
        status="staged",
    )

    # Current job being evaluated (excluded via exclude_job_id)
    await js.create_job("job_self", "FLINT_S5", "DVD", "/dev/sr3")
    await js.add_track("self_t0", "job_self", 0, 1500, "s5e1.mkv", str(tmp_path / "s5e1.mkv"))
    await js.update_track(
        "self_t0",
        canonical_show="The Flintstones",
        canonical_season=5,
        canonical_episode=1,
        canonical_title="Hop Happy",
        media_type="tv",
        ai_matched=1,
        confidence=0.99,
        status="staged",
    )

    owned = await get_owned_episodes_for_show(
        js,
        tmp_path / "media",
        ["The Flintstones"],
        exclude_job_id="job_self",
    )
    assert owned == {(1, 1), (3, 1), (3, 2), (3, 3)}

    owned_no_staged = await get_owned_episodes_for_show(
        js,
        tmp_path / "media",
        ["The Flintstones"],
        exclude_job_id="job_self",
        include_staged=False,
    )
    assert owned_no_staged == {(1, 1)}


def test_detect_disc_assignment_anomalies_flags_cross_disc_overlap_only_when_partial():
    catalog = [
        {"season": 5, "episode": e, "title": f"Ep {e}"}
        for e in range(1, 18)
    ]
    tracks = [
        {"id": f"t{i}", "track_index": i, "duration_seconds": 1500, "raw_filename": f"t{i}.mkv"}
        for i in range(5)
    ]

    # Partial overlap: E01, E02, E03, [E17 already staged], E05 -> flag E17 with unclaimed hint including E04
    results_partial = [
        IdentificationResult(track_id="t0", show_title="The Flintstones", season=5, episode=1, episode_title="Ep 1", confidence=0.95, media_type="tv"),
        IdentificationResult(track_id="t1", show_title="The Flintstones", season=5, episode=2, episode_title="Ep 2", confidence=0.95, media_type="tv"),
        IdentificationResult(track_id="t2", show_title="The Flintstones", season=5, episode=3, episode_title="Ep 3", confidence=0.95, media_type="tv"),
        IdentificationResult(track_id="t3", show_title="The Flintstones", season=5, episode=17, episode_title="Ep 17", confidence=0.80, media_type="tv"),
        IdentificationResult(track_id="t4", show_title="The Flintstones", season=5, episode=5, episode_title="Ep 5", confidence=0.95, media_type="tv"),
    ]
    anomalies = _detect_disc_assignment_anomalies(
        results_partial,
        tracks,
        catalog,
        season_hint=5,
        owned_eps={(5, 17)},
    )
    assert any("Cross-disc/library overlap" in a and "S05E17" in a and "E04" in a for a in anomalies)

    # Intentional full-disc re-rip: every track already owned -> no cross-disc overlap anomaly
    full_owned = {(5, 1), (5, 2), (5, 3), (5, 17), (5, 5)}
    anomalies_rerip = _detect_disc_assignment_anomalies(
        results_partial,
        tracks,
        catalog,
        season_hint=5,
        owned_eps=full_owned,
    )
    assert not any("Cross-disc/library overlap" in a for a in anomalies_rerip)


@pytest.mark.asyncio
async def test_post_transcode_auto_ai_runs_disc_level_in_order_with_staged_context(tmp_path: Path):
    js = JobStore(tmp_path / "post_disc_ai.db")
    await js.init_db()

    # Pre-seed an earlier completed/staged disc: S05E17 is already staged!
    await js.create_job("other_s5d2", "7000080028_1", "DVD", "/dev/sr1")
    await js.add_track("other_t0", "other_s5d2", 0, 1500, "s5e17.mkv", str(tmp_path / "s5e17.mkv"))
    await js.update_track(
        "other_t0",
        canonical_show="The Flintstones",
        canonical_season=5,
        canonical_episode=17,
        canonical_title="Fred's Second Car",
        media_type="tv",
        ai_matched=1,
        confidence=0.99,
        status="staged",
    )

    raw_dir = tmp_path / "raw" / "s5d1_job"
    raw_dir.mkdir(parents=True)
    for i in range(5):
        (raw_dir / f"title_t0{i}.mkv").write_bytes(b"0" * 1024)

    canonical_eps = [
        {"season": 5, "episode": e, "title": f"S5 Ep {e}", "runtime": 25}
        for e in range(1, 20)
    ]
    canonical_eps[3]["title"] = "The Flintstones at the Circus"
    canonical_eps[16]["title"] = "Fred's Second Car"

    job_id = "s5d1_job"
    await js.create_job(job_id=job_id, disc_label="FLINTSTONES_S5_D1", disc_type="DVD", device="/dev/sr0")

    events = []
    captured_batch = {}
    reconcile_calls = []

    async def fake_probe(path):
        # Track 0 sleeps briefly so Track 4 finishes before Track 0 during per-track phase
        if str(path).endswith("title_t00.mkv"):
            await asyncio.sleep(0.05)
        events.append(f"probed:{Path(path).name}")
        return {"streams": [{"codec_type": "video", "width": 720, "height": 480}]}

    async def fake_batch(**kwargs):
        events.append("batch_called")
        captured_batch.update(kwargs)
        track_ids = [t["track_id"] for t in kwargs["tracks"]]
        assert [t["track_index"] for t in kwargs["tracks"]] == [0, 1, 2, 3, 4]
        return [
            IdentificationResult(track_id=track_ids[0], show_title="The Flintstones", season=5, episode=1, episode_title="S5 Ep 1", confidence=0.95, media_type="tv"),
            IdentificationResult(track_id=track_ids[1], show_title="The Flintstones", season=5, episode=2, episode_title="S5 Ep 2", confidence=0.95, media_type="tv"),
            IdentificationResult(track_id=track_ids[2], show_title="The Flintstones", season=5, episode=3, episode_title="S5 Ep 3", confidence=0.95, media_type="tv"),
            # Outlier collides with staged S05E17 from other_s5d2 and breaks sequence!
            IdentificationResult(track_id=track_ids[3], show_title="The Flintstones", season=5, episode=17, episode_title="Fred's Second Car", confidence=0.80, media_type="tv"),
            IdentificationResult(track_id=track_ids[4], show_title="The Flintstones", season=5, episode=5, episode_title="S5 Ep 5", confidence=0.95, media_type="tv"),
        ]

    async def fake_reconcile(**kwargs):
        reconcile_calls.append(kwargs)
        fixed = list(kwargs["initial_results"])
        fixed[3] = IdentificationResult(
            track_id=fixed[3].track_id,
            show_title="The Flintstones",
            season=5,
            episode=4,
            episode_title="The Flintstones at the Circus",
            confidence=0.96,
            media_type="tv",
            reasoning="Reconciled sequence outlier to S05E04",
        )
        return fixed

    fake_matcher = SimpleNamespace(
        model_name="gemini-test",
        match_tracks_batch=AsyncMock(side_effect=fake_batch),
        reconcile_disc_assignments=AsyncMock(side_effect=fake_reconcile),
        match_track=AsyncMock(),
    )

    orig_staging = api_main.settings.staging_dir
    orig_transcode = api_main.settings.transcode_enabled
    orig_triage = api_main.settings.pre_transcode_ai_triage
    orig_auto_ai = api_main.settings.auto_ai_match_after_transcode
    orig_key = api_main.settings.gemini_api_key
    orig_review = api_main.settings.review_mode
    orig_media = api_main.settings.media_dir

    try:
        api_main.settings.staging_dir = tmp_path / "staging"
        api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.media_dir = tmp_path / "media"
        api_main.settings.media_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.transcode_enabled = False
        api_main.settings.pre_transcode_ai_triage = False
        api_main.settings.auto_ai_match_after_transcode = True
        api_main.settings.gemini_api_key = "test-key"
        api_main.settings.review_mode = True

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "job_store", js))
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=1500))
            stack.enter_context(patch.object(api_main.media_analyzer, "probe", side_effect=fake_probe))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[tmp_path / "f.jpg"]))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value="dialogue"))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("The Flintstones", 5, 1)))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=canonical_eps))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "The Flintstones", "year": 1960}))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=[]))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main, "emit_log", new_callable=AsyncMock))

            await process_ripped_tracks(job_id, "FLINTSTONES_S5_D1", "DVD", raw_dir, device_path="/dev/sr0")

        # All 5 tracks must finish probing BEFORE batch_called
        batch_pos = events.index("batch_called")
        assert sum(1 for e in events[:batch_pos] if e.startswith("probed:")) == 5
        assert any("S05E17" in line for line in (captured_batch.get("already_in_library") or []))
        assert len(reconcile_calls) == 1
        assert any("Cross-disc/library overlap" in a for a in reconcile_calls[0]["anomalies"])

        tracks = sorted(await js.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
        assert [(t["canonical_season"], t["canonical_episode"]) for t in tracks] == [
            (5, 1), (5, 2), (5, 3), (5, 4), (5, 5)
        ]
        assert all(t["ai_matched"] == 1 for t in tracks)
        assert tracks[3]["canonical_title"] == "The Flintstones at the Circus"
    finally:
        api_main.settings.staging_dir = orig_staging
        api_main.settings.transcode_enabled = orig_transcode
        api_main.settings.pre_transcode_ai_triage = orig_triage
        api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
        api_main.settings.gemini_api_key = orig_key
        api_main.settings.review_mode = orig_review
        api_main.settings.media_dir = orig_media


@pytest.mark.asyncio
async def test_post_transcode_auto_ai_stages_movie_feature_with_exclude_extras(tmp_path: Path):
    js = JobStore(tmp_path / "post_disc_movie.db")
    await js.init_db()

    raw_dir = tmp_path / "raw" / "encanto_job"
    raw_dir.mkdir(parents=True)
    (raw_dir / "Encanto_t00.mkv").write_bytes(b"0" * 1024)
    (raw_dir / "Encanto_t01.mkv").write_bytes(b"0" * 1024)

    job_id = "encanto_job"
    await js.create_job(job_id=job_id, disc_label="ENCANTO", disc_type="BD", device="/dev/sr7")

    async def fake_get_duration(path):
        return 6127 if str(path).endswith("Encanto_t00.mkv") else 1433

    async def fake_batch(**kwargs):
        track_ids = [t["track_id"] for t in kwargs["tracks"]]
        return [
            IdentificationResult(
                track_id=track_ids[0],
                show_title="Encanto",
                season=None,
                episode=None,
                episode_title="Encanto",
                year=2021,
                confidence=1.0,
                media_type="movie",
                reasoning="2021 Disney feature film",
            ),
            IdentificationResult(
                track_id=track_ids[1],
                show_title="Encanto",
                season=None,
                episode=None,
                episode_title="Behind the Scenes Featurette",
                year=2021,
                confidence=0.95,
                media_type="movie",
                reasoning="Bonus featurette",
            ),
        ]

    fake_matcher = SimpleNamespace(
        model_name="gemini-test",
        match_tracks_batch=AsyncMock(side_effect=fake_batch),
        match_track=AsyncMock(),
    )

    orig_staging = api_main.settings.staging_dir
    orig_transcode = api_main.settings.transcode_enabled
    orig_triage = api_main.settings.pre_transcode_ai_triage
    orig_auto_ai = api_main.settings.auto_ai_match_after_transcode
    orig_key = api_main.settings.gemini_api_key
    orig_review = api_main.settings.review_mode
    orig_exclude_extras = api_main.settings.exclude_extras
    orig_media = api_main.settings.media_dir

    try:
        api_main.settings.staging_dir = tmp_path / "staging"
        api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.media_dir = tmp_path / "media"
        api_main.settings.media_dir.mkdir(parents=True, exist_ok=True)
        api_main.settings.transcode_enabled = False
        api_main.settings.pre_transcode_ai_triage = False
        api_main.settings.auto_ai_match_after_transcode = True
        api_main.settings.gemini_api_key = "test-key"
        api_main.settings.review_mode = True
        api_main.settings.exclude_extras = True

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "job_store", js))
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", side_effect=fake_get_duration))
            stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 1920, "height": 1080}]}))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[tmp_path / "f.jpg"]))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value="dialogue"))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Encanto", None, None)))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=[]))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value=None))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=[]))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main, "emit_log", new_callable=AsyncMock))

            await process_ripped_tracks(job_id, "ENCANTO", "BD", raw_dir, device_path="/dev/sr7")

        tracks = sorted(await js.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
        assert len(tracks) == 2
        assert tracks[0]["status"] == "staged"
        assert tracks[0]["ai_matched"] == 1
        assert tracks[0]["canonical_show"] == "Encanto"
        assert tracks[0]["year"] == 2021
        assert tracks[1]["status"] == "ignored"
    finally:
        api_main.settings.staging_dir = orig_staging
        api_main.settings.transcode_enabled = orig_transcode
        api_main.settings.pre_transcode_ai_triage = orig_triage
        api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
        api_main.settings.gemini_api_key = orig_key
        api_main.settings.review_mode = orig_review
        api_main.settings.exclude_extras = orig_exclude_extras
        api_main.settings.media_dir = orig_media


def test_resolve_expected_episode_duration_prefers_episode_then_median():
    from backend.services.pipeline import _resolve_expected_episode_duration

    season1_only = [
        {"season": 1, "episode": 1, "title": "Pilot", "runtime": 26},
        {"season": 1, "episode": 2, "title": "Spanish 101", "runtime": 22},
    ]
    full_catalog = season1_only + [
        {"season": 4, "episode": 8, "title": "Herstory of Dance", "runtime": 22},
        {"season": 4, "episode": 9, "title": "Intro to Felt Surrogacy", "runtime": 21},
        {"season": 4, "episode": 10, "title": "Intro to Knots", "runtime": 0},
    ]

    # Exact match in second (full) catalog wins even when first (filtered) catalog misses S04
    assert _resolve_expected_episode_duration(4, 9, season1_only, full_catalog) == 21 * 60
    # Missing runtime on episode falls back to same-season median (21.5 -> 22m)
    assert _resolve_expected_episode_duration(4, 10, full_catalog) == 22 * 60
    # Unknown season falls back to full-show median
    assert _resolve_expected_episode_duration(9, 1, full_catalog) == 22 * 60
    # No catalog runtimes at all falls back to 2700s (45m)
    assert _resolve_expected_episode_duration(4, 8, []) == 2700


@pytest.mark.asyncio
async def test_post_transcode_auto_ai_no_false_short_warning_on_sitcom_with_wrong_triage_season(tmp_path: Path):
    from backend.services.pipeline import _run_post_transcode_auto_ai_disc_match

    js = JobStore(tmp_path / "sitcom_triage.db")
    await js.init_db()
    job_id = "comm_s4d2"
    await js.create_job(job_id=job_id, disc_label="Community", disc_type="BD", device="/dev/sr6")

    media_files = []
    for i, dur in enumerate((1292, 1243, 420)):
        fp = tmp_path / f"title_t0{i}.mkv"
        fp.write_bytes(b"0" * 512)
        media_files.append(fp)
        tid = f"{job_id}_t0{i+1}"
        await js.add_track(tid, job_id, i, dur, fp.name, str(fp))
        await js.update_track(
            tid,
            transcode_path=str(fp),
            status="staged",
            media_type="tv",
            canonical_show="Community",
            canonical_season=1,
            canonical_episode=i + 1,
            canonical_title=f"Episode {i + 1}",
        )

    canonical_eps = [
        {"season": 1, "episode": 1, "title": "Pilot", "runtime": 26},
        {"season": 1, "episode": 2, "title": "Spanish 101", "runtime": 22},
        {"season": 4, "episode": 8, "title": "Herstory of Dance", "runtime": 22},
        {"season": 4, "episode": 9, "title": "Intro to Felt Surrogacy", "runtime": 21},
        {"season": 4, "episode": 10, "title": "Intro to Knots", "runtime": 22},
    ]

    captured_catalog = {}

    async def fake_batch(**kwargs):
        captured_catalog["eps"] = kwargs.get("canonical_episodes")
        captured_catalog["season_hint"] = kwargs.get("season_hint")
        track_ids = [t["track_id"] for t in kwargs["tracks"]]
        return [
            IdentificationResult(
                track_id=track_ids[0],
                show_title="Community",
                season=4,
                episode=8,
                episode_title="Herstory of Dance",
                confidence=0.98,
                media_type="tv",
                reasoning="Sophie B. Hawkins Dance flyers visible.",
            ),
            IdentificationResult(
                track_id=track_ids[1],
                show_title="Community",
                season=4,
                episode=9,
                episode_title="Intro to Felt Surrogacy",
                confidence=1.0,
                media_type="tv",
                reasoning="Puppet episode in hot air balloon.",
            ),
            IdentificationResult(
                track_id=track_ids[2],
                show_title="Community",
                season=4,
                episode=10,
                episode_title="Intro to Knots",
                confidence=0.95,
                media_type="tv",
                reasoning="Truncated 7-minute live-action track.",
            ),
        ]

    fake_matcher = SimpleNamespace(
        model_name="gemini-test",
        match_tracks_batch=AsyncMock(side_effect=fake_batch),
        match_track=AsyncMock(),
    )

    orig_auto = api_main.settings.auto_ai_match_after_transcode
    orig_key = api_main.settings.gemini_api_key
    orig_media = api_main.settings.media_dir
    try:
        api_main.settings.auto_ai_match_after_transcode = True
        api_main.settings.gemini_api_key = "test-key"
        api_main.settings.media_dir = tmp_path / "media"
        api_main.settings.media_dir.mkdir(parents=True, exist_ok=True)

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "job_store", js))
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[]))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value=""))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main, "emit_log", new_callable=AsyncMock))

            await _run_post_transcode_auto_ai_disc_match(
                api=api_main,
                job_id=job_id,
                disc_label="Community",
                show_hint="Community",
                season_hint=1,
                show_year=2009,
                show_meta={"title": "Community", "year": 2009},
                boxset_matched=False,
                boxset_track_ids=set(),
                triage_plan=SimpleNamespace(is_movie_disc=False, season_override=1),
                canonical_eps=canonical_eps,
                is_selective=False,
                is_anim=False,
                effective_disc_type="BD",
                dev_tag="[/dev/sr6] ",
            )

        # Wrong 3-frame triage guess must NOT strip Season 4 out of the catalog
        assert captured_catalog["season_hint"] is None
        assert any(ep["season"] == 4 for ep in (captured_catalog["eps"] or []))

        tracks = sorted(await js.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
        assert tracks[0]["canonical_season"] == 4 and tracks[0]["canonical_episode"] == 8
        assert tracks[0]["confidence"] == pytest.approx(0.98)
        assert "QUALITY WARNING" not in (tracks[0]["reasoning"] or "")
        assert "Sophie B. Hawkins" in (tracks[0]["reasoning"] or "")

        assert tracks[1]["canonical_season"] == 4 and tracks[1]["canonical_episode"] == 9
        assert tracks[1]["confidence"] == pytest.approx(1.0)
        assert "QUALITY WARNING" not in (tracks[1]["reasoning"] or "")

        # Genuinely truncated 7-minute live-action track MUST still warn and cap confidence
        assert tracks[2]["confidence"] == pytest.approx(0.40)
        assert "QUALITY WARNING" in (tracks[2]["reasoning"] or "")
        assert "expected ~22m" in (tracks[2]["reasoning"] or "")
    finally:
        api_main.settings.auto_ai_match_after_transcode = orig_auto
        api_main.settings.gemini_api_key = orig_key
        api_main.settings.media_dir = orig_media
