import tempfile
from pathlib import Path
import pytest
from backend.config import AGRMSettings, load_settings, save_settings


def test_agrm_settings_path_coercion():
    s = AGRMSettings(
        config_dir="/tmp/test_config",
        staging_dir="/tmp/test_staging",
        media_dir="/tmp/test_media",
        db_path="/tmp/test_config/test.db"
    )
    assert isinstance(s.config_dir, Path)
    assert isinstance(s.staging_dir, Path)
    assert isinstance(s.media_dir, Path)
    assert isinstance(s.db_path, Path)

    # Ensure default min_title_length_seconds is 120, exclude_extras is True, handbrake_quality is 20, max_read_speed is 0, quality_profile is auto
    assert s.min_title_length_seconds == 120
    assert s.exclude_extras is True
    assert s.handbrake_quality == 20
    assert s.max_read_speed == 0
    assert s.quality_profile == "auto"
    assert s.include_commentary_tracks is False
    assert s.pre_transcode_ai_triage is True
    assert s.auto_ai_match_after_transcode is False

    # Test assignment mutation
    s.staging_dir = "/tmp/new_staging"
    s.min_title_length_seconds = 180
    s.exclude_extras = False
    s.max_read_speed = 8
    s.quality_profile = "dvd_animation"
    s.include_commentary_tracks = True
    s.pre_transcode_ai_triage = False
    s.auto_ai_match_after_transcode = True
    assert isinstance(s.staging_dir, Path)
    assert s.staging_dir == Path("/tmp/new_staging")
    assert s.min_title_length_seconds == 180
    assert s.exclude_extras is False
    assert s.max_read_speed == 8
    assert s.quality_profile == "dvd_animation"
    assert s.include_commentary_tracks is True
    assert s.pre_transcode_ai_triage is False
    assert s.auto_ai_match_after_transcode is True

    # Ensure path division works
    subpath = s.staging_dir / "raw" / "test_job"
    assert subpath == Path("/tmp/new_staging/raw/test_job")


def test_agrm_settings_save_and_load():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        s = AGRMSettings(
            config_dir=tmp_path / "cfg",
            staging_dir=tmp_path / "stg",
            auto_rip_on_insert=True,
            quality_profile="bluray_live_action",
            include_commentary_tracks=True,
            pre_transcode_ai_triage=False,
            auto_ai_match_after_transcode=True,
        )
        save_settings(s)

        yaml_file = tmp_path / "cfg" / "settings.yaml"
        assert yaml_file.exists()

        import os
        orig = os.environ.get("AGRM_CONFIG_DIR")
        try:
            os.environ["AGRM_CONFIG_DIR"] = str(tmp_path / "cfg")
            loaded = load_settings()
            assert loaded.auto_rip_on_insert is True
            assert loaded.quality_profile == "bluray_live_action"
            assert loaded.include_commentary_tracks is True
            assert loaded.pre_transcode_ai_triage is False
            assert loaded.auto_ai_match_after_transcode is True
            assert isinstance(loaded.config_dir, Path)
            assert isinstance(loaded.staging_dir, Path)
            assert loaded.staging_dir == Path(tmp_path / "stg")
        finally:
            if orig is not None:
                os.environ["AGRM_CONFIG_DIR"] = orig
            else:
                os.environ.pop("AGRM_CONFIG_DIR", None)


def test_agrm_settings_drive_labels():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        s = AGRMSettings(
            config_dir=tmp_path / "cfg",
            staging_dir=tmp_path / "stg",
            drive_labels={"/dev/sr0": "BD", "/dev/sr1": "04"}
        )
        save_settings(s)

        import os
        orig = os.environ.get("AGRM_CONFIG_DIR")
        try:
            os.environ["AGRM_CONFIG_DIR"] = str(tmp_path / "cfg")
            loaded = load_settings()
            assert loaded.drive_labels == {"/dev/sr0": "BD", "/dev/sr1": "04"}
        finally:
            if orig is not None:
                os.environ["AGRM_CONFIG_DIR"] = orig
            else:
                os.environ.pop("AGRM_CONFIG_DIR", None)



@pytest.mark.asyncio
async def test_sync_extras_staging_realtime(tmp_path):
    from backend.api.main import sync_extras_staging, job_store
    
    # Create fake transcoded file
    dummy_file = tmp_path / "dummy_transcode.mkv"
    dummy_file.write_text("fake video content")
    
    job_id = "test_sync_job_1"
    await job_store.create_job(job_id=job_id, disc_label="TEST_EXTRAS_DISC", disc_type="DVD", device="/dev/sr0")
    
    # Track 1: Staged main movie
    await job_store.add_track(
        track_id="sync_t01",
        job_id=job_id,
        track_index=0,
        duration_sec=7200,
        raw_filename="t00.mkv",
        raw_path=str(dummy_file)
    )
    await job_store.update_track(
        "sync_t01",
        status="staged",
        canonical_show="Close Encounters",
        canonical_title="Close Encounters of the Third Kind",
        media_type="movie",
        transcode_path=str(dummy_file)
    )
    # Track 2: Ignored duplicate/alternate cut extra
    await job_store.add_track(
        track_id="sync_t02",
        job_id=job_id,
        track_index=1,
        duration_sec=7200,
        raw_filename="t01.mkv",
        raw_path=str(dummy_file)
    )
    await job_store.update_track(
        "sync_t02",
        status="ignored",
        canonical_show="Close Encounters",
        canonical_title="Duplicate / Alternate Cut",
        media_type="movie",
        transcode_path=str(dummy_file)
    )
    
    # When exclude_extras = False: extras should be un-ignored (staged)
    updated = await sync_extras_staging(exclude_extras=False)
    assert updated >= 1
    
    async with job_store.get_connection() as db:
        cur = await db.execute("SELECT status FROM tracks WHERE id = 'sync_t02'")
        row = await cur.fetchone()
        assert row[0] == "staged"
        
    # When exclude_extras = True: extras should be hidden (ignored)
    updated = await sync_extras_staging(exclude_extras=True)
    assert updated >= 1
    
    async with job_store.get_connection() as db:
        cur = await db.execute("SELECT status FROM tracks WHERE id = 'sync_t02'")
        row = await cur.fetchone()
        assert row[0] == "ignored"


@pytest.mark.asyncio
async def test_sync_extras_staging_excludes_named_movie_documentaries(tmp_path):
    from backend.api.main import sync_extras_staging, job_store, _resolve_ai_match_classification
    from types import SimpleNamespace

    dummy_file = tmp_path / "dummy_movie_extra.mkv"
    dummy_file.write_text("fake video content")

    job_id = "test_movie_extras_job"
    await job_store.create_job(job_id=job_id, disc_label="APOLLO_13", disc_type="BD", device="/dev/sr8")

    # Main feature track: canonical_title equals canonical_show
    await job_store.add_track("m_t01", job_id, 0, 8391, "t00.mkv", str(dummy_file))
    await job_store.update_track(
        "m_t01",
        status="staged",
        canonical_show="Apollo 13",
        canonical_title="Apollo 13",
        media_type="movie",
        transcode_path=str(dummy_file),
    )

    # Named documentary extra without "Special Feature" in canonical_title
    await job_store.add_track("m_t02", job_id, 1, 3485, "t01.mkv", str(dummy_file))
    await job_store.update_track(
        "m_t02",
        status="staged",
        canonical_show="Apollo 13",
        canonical_title="Lost Moon: The Triumph of Apollo 13",
        media_type="movie",
        transcode_path=str(dummy_file),
    )

    await sync_extras_staging(exclude_extras=True)
    async with job_store.get_connection() as db:
        rows = dict(await (await db.execute("SELECT id, status FROM tracks WHERE job_id = ?", (job_id,))).fetchall())
        assert rows["m_t01"] == "staged"
        assert rows["m_t02"] == "ignored"

    await sync_extras_staging(exclude_extras=False)
    async with job_store.get_connection() as db:
        rows = dict(await (await db.execute("SELECT id, status FROM tracks WHERE job_id = ?", (job_id,))).fetchall())
        assert rows["m_t01"] == "staged"
        assert rows["m_t02"] == "staged"

    # AI Match classification in movie mode also respects exclude_extras
    main_cls = _resolve_ai_match_classification(
        SimpleNamespace(media_type="movie", show_title="Jurassic Park", episode_title="Jurassic Park", year=1993),
        None,
        exclude_extras=True,
    )
    assert main_cls["is_extra"] is False
    assert main_cls["status"] == "staged"

    extra_cls = _resolve_ai_match_classification(
        SimpleNamespace(media_type="movie", show_title="Jurassic Park", episode_title="Storyboards", year=1993),
        None,
        exclude_extras=True,
    )
    assert extra_cls["is_extra"] is True
    assert extra_cls["status"] == "ignored"


def test_settings_api_updates_auto_ai_match_after_transcode():
    from contextlib import ExitStack
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    import backend.api.main as api_main

    client = TestClient(api_main.app)
    orig_val = getattr(api_main.settings, "auto_ai_match_after_transcode", False)
    orig_file_organizer = api_main.file_organizer
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "save_settings"))
            res = client.post("/api/settings", json={"auto_ai_match_after_transcode": True})
        assert res.status_code == 200
        assert api_main.settings.auto_ai_match_after_transcode is True
        get_res = client.get("/api/settings")
        assert get_res.status_code == 200
        assert get_res.json()["auto_ai_match_after_transcode"] is True
    finally:
        api_main.settings.auto_ai_match_after_transcode = orig_val
        api_main.file_organizer = orig_file_organizer


@pytest.mark.asyncio
async def test_process_ripped_tracks_auto_ai_match_after_transcode(tmp_path):
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    import backend.api.main as api_main
    from backend.intelligence.gemini_matcher import IdentificationResult
    from backend.services.pipeline import process_ripped_tracks

    raw_dir = tmp_path / "raw" / "autoai_job1_SHOW_S01"
    raw_dir.mkdir(parents=True)
    f1 = raw_dir / "title_t00.mkv"
    f2 = raw_dir / "title_t01.mkv"
    f1.write_bytes(b"0" * 1024)
    f2.write_bytes(b"0" * 1024)

    canonical_eps = [
        {"season": 1, "episode": 1, "title": "First Cake", "runtime": 11},
        {"season": 1, "episode": 2, "title": "Second Prank", "runtime": 11},
    ]

    job_id = "autoai_job1"
    await api_main.job_store.create_job(job_id=job_id, disc_label="MY SHOW SEASON 1 DISC 1", disc_type="DVD", device="/dev/sr0")

    match_calls = []

    async def fake_match_track(**kwargs):
        match_calls.append(dict(kwargs))
        idx = kwargs["track_index"]
        if idx == 0:
            return IdentificationResult(
                show_title="My Show",
                season=1,
                episode=1,
                episode_title="First Cake",
                confidence=0.97,
                reasoning="Matched title card frame 'First Cake'",
                media_type="tv",
            )
        return IdentificationResult(
            show_title="My Show",
            season=1,
            episode=2,
            episode_title="Second Prank",
            confidence=0.96,
            reasoning="Matched subtitle dialogue",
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

        fake_matcher = SimpleNamespace(model_name="gemini-test", match_track=AsyncMock(side_effect=fake_match_track))

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=680))
            stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 720, "height": 480}]}))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[tmp_path / "frame0.jpg"]))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value="hello dialogue"))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("My Show", 1, 1)))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=canonical_eps))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "My Show", "year": 2010}))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=[]))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))

            await process_ripped_tracks(job_id, "MY SHOW SEASON 1 DISC 1", "DVD", raw_dir, device_path="/dev/sr0")

        assert len(match_calls) == 2
        tracks = sorted(await api_main.job_store.get_tracks_for_job(job_id), key=lambda t: t["track_index"])
        assert len(tracks) == 2
        assert tracks[0]["canonical_episode"] == 1
        assert tracks[0]["canonical_title"] == "First Cake"
        assert tracks[0]["ai_matched"] == 1
        assert tracks[1]["canonical_episode"] == 2
        assert tracks[1]["canonical_title"] == "Second Prank"
        assert tracks[1]["ai_matched"] == 1
        # Because ai_match_lock serializes claims, whichever track matched second sees the first track's claim
        assert match_calls[0]["already_claimed_episodes"] is None
        second_claims = match_calls[1]["already_claimed_episodes"]
        expected_first_ep = "S01E01" if match_calls[0]["track_index"] == 0 else "S01E02"
        assert second_claims is not None and any(expected_first_ep in item for item in second_claims)

        # Disabled flag must skip per-track Gemini calls
        match_calls.clear()
        job_id_off = "autoai_job_off"
        raw_dir_off = tmp_path / "raw" / "autoai_job_off_SHOW_S01"
        raw_dir_off.mkdir(parents=True)
        (raw_dir_off / "title_t00.mkv").write_bytes(b"0" * 1024)
        await api_main.job_store.create_job(job_id=job_id_off, disc_label="MY SHOW SEASON 1 DISC 1", disc_type="DVD", device="/dev/sr0")
        api_main.settings.auto_ai_match_after_transcode = False
        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
            stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=680))
            stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 720, "height": 480}]}))
            stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("My Show", 1, 1)))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=canonical_eps))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "My Show", "year": 2010}))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=[]))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
            await process_ripped_tracks(job_id_off, "MY SHOW SEASON 1 DISC 1", "DVD", raw_dir_off, device_path="/dev/sr0")

        assert len(match_calls) == 0
        off_tracks = await api_main.job_store.get_tracks_for_job(job_id_off)
        assert len(off_tracks) == 1
        assert off_tracks[0]["ai_matched"] == 0
    finally:
        api_main.settings.staging_dir = orig_staging
        api_main.settings.transcode_enabled = orig_transcode
        api_main.settings.pre_transcode_ai_triage = orig_triage
        api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
        api_main.settings.gemini_api_key = orig_key
        api_main.settings.review_mode = orig_review


