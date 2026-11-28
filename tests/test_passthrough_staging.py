import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from backend.api import main as api_main


def test_passthrough_4k_disc_reaches_staging_without_transcode(tmp_path):
    staging_dir = tmp_path / "staging"
    raw_dir = staging_dir / "raw" / "job4k_OPPENHEIMER"
    raw_dir.mkdir(parents=True)
    raw_mkv = raw_dir / "OPPENHEIMER_t00.mkv"
    raw_mkv.write_bytes(b"fake-4k-remux-stream")

    job_updates = []
    track_updates = {}

    async def fake_add_track(track_id, job_id, track_index, duration_seconds, raw_filename, raw_path):
        track_updates[track_id] = {
            "id": track_id,
            "job_id": job_id,
            "track_index": track_index,
            "duration_seconds": duration_seconds,
            "raw_filename": raw_filename,
            "raw_path": raw_path,
            "status": "ripped",
        }

    async def fake_update_track(track_id, **kwargs):
        track_updates.setdefault(track_id, {})["id"] = track_id
        track_updates[track_id].update(kwargs)

    async def fake_update_job(job_id, **kwargs):
        job_updates.append((job_id, kwargs))

    mock_job_store = MagicMock()
    mock_job_store.get_job = AsyncMock(return_value={"id": "job4k", "disc_type": "4K"})
    mock_job_store.update_job = AsyncMock(side_effect=fake_update_job)
    mock_job_store.get_track = AsyncMock(return_value=None)
    mock_job_store.add_track = AsyncMock(side_effect=fake_add_track)
    mock_job_store.update_track = AsyncMock(side_effect=fake_update_track)
    mock_job_store.get_transcoding_tracks = AsyncMock(return_value=[])
    mock_job_store.get_staged_tracks = AsyncMock(side_effect=lambda: [
        t for t in track_updates.values() if t.get("status") == "staged"
    ])

    mock_media = MagicMock()
    mock_media.get_duration = AsyncMock(return_value=10800)
    mock_media.extract_thumbnail = AsyncMock(return_value=True)
    mock_media.probe = AsyncMock(side_effect=AssertionError("probe should not run for passthrough"))

    mock_meta = MagicMock()
    mock_meta.clean_disc_title = MagicMock(return_value=("Oppenheimer", None, None))
    mock_meta.get_canonical_episodes = AsyncMock(return_value=[])
    mock_meta.search_show = AsyncMock(return_value=None)
    mock_meta.is_show_animated = AsyncMock(return_value=False)
    mock_meta.map_disc_tracks_deterministically = MagicMock(return_value=[])

    mock_transcoder = MagicMock()
    mock_transcoder.transcode_track = AsyncMock(side_effect=AssertionError("transcode_track must not run for passthrough"))

    mock_drive_mgr = MagicMock()
    mock_drive_mgr.get_profile_override = MagicMock(return_value="uhd_4k")

    mock_organizer = MagicMock()
    mock_organizer.build_destination_path = MagicMock(return_value=tmp_path / "library" / "Oppenheimer.mkv")

    mock_settings = MagicMock()
    mock_settings.staging_dir = staging_dir
    mock_settings.transcode_enabled = True
    mock_settings.quality_profile = "auto"
    mock_settings.skip_play_all_tracks = True
    mock_settings.exclude_extras = False
    mock_settings.review_mode = True
    mock_settings.auto_export_threshold = 0.95
    mock_settings.plex_refresh_on_export = False
    mock_settings.handbrake_preset = "H.265 MKV 1080p30"
    mock_settings.handbrake_quality = 22
    mock_settings.include_commentary_tracks = False

    async def _run():
        with (
            patch.object(api_main, "settings", mock_settings),
            patch.object(api_main, "job_store", mock_job_store),
            patch.object(api_main, "media_analyzer", mock_media),
            patch.object(api_main, "metadata_fetcher", mock_meta),
            patch.object(api_main, "transcoder", mock_transcoder),
            patch.object(api_main, "drive_manager", mock_drive_mgr),
            patch.object(api_main, "file_organizer", mock_organizer),
            patch.object(api_main, "emit_log", new=AsyncMock()),
            patch.object(api_main, "broadcast_ws", new=AsyncMock()),
            patch.object(api_main, "_probe_video_size", return_value=(3840, 2160)),
        ):
            await api_main.process_ripped_tracks("job4k", "OPPENHEIMER", "4K", raw_dir, "/dev/sr7")

    asyncio.run(_run())

    expected_staged_file = staging_dir / "transcoded" / "job4k_OPPENHEIMER_t00.mkv"
    assert expected_staged_file.exists(), "Passthrough 4K MKV must be moved to staging/transcoded/"
    assert not raw_dir.exists(), "Empty raw folder should be removed only after passthrough move succeeds"

    t01 = track_updates["job4k_t01"]
    assert t01["status"] == "staged"
    assert t01["transcode_path"] == str(expected_staged_file)
    assert any(u.get("status") == "completed" for _, u in job_updates)
    mock_transcoder.transcode_track.assert_not_called()


def test_track_error_preserves_raw_dir_and_marks_job_failed(tmp_path):
    staging_dir = tmp_path / "staging"
    raw_dir = staging_dir / "raw" / "job_err_DISC"
    raw_dir.mkdir(parents=True)
    raw_mkv = raw_dir / "DISC_t00.mkv"
    raw_mkv.write_bytes(b"raw-data")

    job_updates = []

    mock_job_store = MagicMock()
    mock_job_store.get_job = AsyncMock(return_value={"id": "job_err", "disc_type": "4K"})
    mock_job_store.update_job = AsyncMock(side_effect=lambda jid, **kw: job_updates.append((jid, kw)))
    mock_job_store.get_track = AsyncMock(return_value=None)
    mock_job_store.add_track = AsyncMock()
    mock_job_store.update_track = AsyncMock()
    mock_job_store.get_transcoding_tracks = AsyncMock(return_value=[])
    mock_job_store.get_staged_tracks = AsyncMock(return_value=[])

    mock_media = MagicMock()
    mock_media.get_duration = AsyncMock(return_value=3600)
    mock_media.extract_thumbnail = AsyncMock(side_effect=RuntimeError("simulated thumbnail failure"))

    mock_meta = MagicMock()
    mock_meta.clean_disc_title = MagicMock(return_value=("Test", None, None))
    mock_meta.get_canonical_episodes = AsyncMock(return_value=[])
    mock_meta.search_show = AsyncMock(return_value=None)
    mock_meta.is_show_animated = AsyncMock(return_value=False)
    mock_meta.map_disc_tracks_deterministically = MagicMock(return_value=[])

    mock_drive_mgr = MagicMock()
    mock_drive_mgr.get_profile_override = MagicMock(return_value="uhd_4k")

    mock_settings = MagicMock()
    mock_settings.staging_dir = staging_dir
    mock_settings.transcode_enabled = True
    mock_settings.quality_profile = "auto"
    mock_settings.skip_play_all_tracks = True
    mock_settings.exclude_extras = False
    mock_settings.review_mode = True
    mock_settings.plex_refresh_on_export = False
    mock_settings.handbrake_preset = "H.265 MKV 1080p30"
    mock_settings.handbrake_quality = 22
    mock_settings.include_commentary_tracks = False

    async def _run():
        with (
            patch.object(api_main, "settings", mock_settings),
            patch.object(api_main, "job_store", mock_job_store),
            patch.object(api_main, "media_analyzer", mock_media),
            patch.object(api_main, "metadata_fetcher", mock_meta),
            patch.object(api_main, "drive_manager", mock_drive_mgr),
            patch.object(api_main, "emit_log", new=AsyncMock()),
            patch.object(api_main, "broadcast_ws", new=AsyncMock()),
            patch.object(api_main, "_probe_video_size", return_value=(3840, 2160)),
        ):
            await api_main.process_ripped_tracks("job_err", "DISC", "4K", raw_dir, "/dev/sr7")

    asyncio.run(_run())

    moved_file = staging_dir / "transcoded" / "job_err_DISC_t00.mkv"
    assert moved_file.exists() or raw_dir.exists()
    assert raw_dir.exists(), "raw_output_dir must be preserved when track errors occur"
    assert any(u.get("status") == "failed" for _, u in job_updates)
    assert not any(u.get("status") == "completed" for _, u in job_updates)
