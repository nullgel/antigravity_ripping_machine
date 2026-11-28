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

    # Test assignment mutation
    s.staging_dir = "/tmp/new_staging"
    s.min_title_length_seconds = 180
    s.exclude_extras = False
    s.max_read_speed = 8
    s.quality_profile = "dvd_animation"
    s.include_commentary_tracks = True
    s.pre_transcode_ai_triage = False
    assert isinstance(s.staging_dir, Path)
    assert s.staging_dir == Path("/tmp/new_staging")
    assert s.min_title_length_seconds == 180
    assert s.exclude_extras is False
    assert s.max_read_speed == 8
    assert s.quality_profile == "dvd_animation"
    assert s.include_commentary_tracks is True
    assert s.pre_transcode_ai_triage is False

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

