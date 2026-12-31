from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api.routers import drives as drives_router
from backend.api.schemas import DriveActionRequest
from backend.core.drive_manager import DriveManager, DriveState
from backend.core.ripper import RipCancelledError
from backend.services import pipeline


def _make_drive_manager(dev: str = "/dev/sr4", label: str = "SIMPSONS_S9D4", dtype: str = "DVD") -> DriveManager:
    with patch("glob.glob", return_value=[dev]), patch("pathlib.Path.exists", return_value=False):
        dm = DriveManager(default_device=dev)
    drive = dm.get_drive(dev)
    drive.state = DriveState.DISC_DETECTED.value
    drive.disc_label = label
    drive.disc_type = dtype
    return dm


def test_drive_manager_retry_selection_lifecycle():
    dev = "/dev/sr4"
    dm = _make_drive_manager(dev, "SIMPSONS_S9D4")

    dm.set_retry_selection(dev, "SIMPSONS_S9D4", [4, 5], "handbrake")
    drive = dm.get_drive(dev)
    assert drive.retry_selected_titles == [4, 5]
    assert drive.retry_title_backend == "handbrake"
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == ([4, 5], "handbrake")

    # Guard against disc-label mismatch
    assert dm.get_retry_selection(dev, "OTHER_DISC") == (None, None)

    # Return a defensive copy
    titles, _ = dm.get_retry_selection(dev, "SIMPSONS_S9D4")
    titles.append(99)
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == ([4, 5], "handbrake")

    # Preserved across clear_drive_error and close_tray
    dm.set_drive_error(dev, "HandBrake stalled")
    dm.clear_drive_error(dev)
    with patch("subprocess.run", return_value=MagicMock(returncode=0)):
        assert dm.close_tray(dev) is True
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == ([4, 5], "handbrake")

    # Cleared on eject
    with patch("os.path.exists", return_value=False), patch("subprocess.run", return_value=MagicMock(returncode=0)):
        assert dm.unlock_and_eject(dev) is True
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == (None, None)
    assert dm.get_drive(dev).retry_selected_titles is None
    assert dm.get_drive(dev).retry_title_backend is None


@pytest.mark.asyncio
async def test_retry_drive_rip_preserves_selection_and_honors_override():
    dev = "/dev/sr4"
    dm = _make_drive_manager(dev, "SIMPSONS_S9D4", "DVD")
    dm.set_retry_selection(dev, "SIMPSONS_S9D4", [4], "handbrake")
    dm.get_hardware_status = MagicMock(return_value=(DriveState.DISC_DETECTED, "SIMPSONS_S9D4", "DVD"))

    fake_api = SimpleNamespace(
        drive_manager=dm,
        emit_log=AsyncMock(),
        broadcast_ws=AsyncMock(),
        run_disc_pipeline=AsyncMock(),
    )

    class _BgTasks:
        def __init__(self):
            self.calls = []

        def add_task(self, fn, *args, **kwargs):
            self.calls.append((fn, args, kwargs))

    with patch.object(drives_router, "_api", return_value=fake_api):
        # Same disc label preserves saved selective titles & backend
        bg = _BgTasks()
        res = await drives_router.retry_drive_rip(bg, DriveActionRequest(device_path=dev))
        assert res["selected_titles"] == [4]
        assert bg.calls[0][2] == {"selected_titles": [4], "title_backend": "handbrake"}

        # Different disc label falls back to full-disc rip
        dm.get_hardware_status = MagicMock(return_value=(DriveState.DISC_DETECTED, "OTHER_DISC", "DVD"))
        bg2 = _BgTasks()
        res2 = await drives_router.retry_drive_rip(bg2, DriveActionRequest(device_path=dev))
        assert res2["selected_titles"] is None
        assert bg2.calls[0][2] == {"selected_titles": None, "title_backend": None}

        # Explicit request override takes precedence
        dm.get_hardware_status = MagicMock(return_value=(DriveState.DISC_DETECTED, "SIMPSONS_S9D4", "DVD"))
        bg3 = _BgTasks()
        res3 = await drives_router.retry_drive_rip(
            bg3,
            DriveActionRequest(device_path=dev, selected_titles=[7], title_backend="makemkv"),
        )
        assert res3["selected_titles"] == [7]
        assert bg3.calls[0][2] == {"selected_titles": [7], "title_backend": "makemkv"}


def _build_pipeline_api(tmp_path: Path, dm: DriveManager):
    profile = SimpleNamespace(preset="H.265 MKV 1080p30", quality=20)
    return SimpleNamespace(
        drive_manager=dm,
        active_pipeline_drives=set(),
        ripper=SimpleNamespace(clear_cancelled=MagicMock(), is_cancelled=MagicMock(return_value=False)),
        transcoder=SimpleNamespace(
            rip_dvd_titles=AsyncMock(),
            salvage_ripper=SimpleNamespace(_needs_scsi_css_unlock=MagicMock(return_value=False)),
        ),
        metadata_fetcher=SimpleNamespace(clean_disc_title=lambda _lbl: ("The Simpsons", 9, None)),
        settings=SimpleNamespace(
            staging_dir=tmp_path,
            max_read_speed=0,
            auto_eject_on_finish=False,
            min_title_length_seconds=120,
            handbrake_quality=20,
            include_commentary_tracks=False,
            quality_profile="dvd_animation",
        ),
        job_store=SimpleNamespace(
            create_job=AsyncMock(),
            update_job=AsyncMock(),
            record_drive_rip_result=AsyncMock(),
            get_staged_tracks=AsyncMock(return_value=[]),
        ),
        emit_log=AsyncMock(),
        broadcast_ws=AsyncMock(),
        _is_drive_ejected=MagicMock(return_value=False),
        is_generic_disc_label=MagicMock(return_value=False),
        _profile_obj=profile,
    )


@pytest.mark.asyncio
async def test_pipeline_keeps_retry_selection_on_failure_and_clears_on_success_or_cancel(tmp_path: Path):
    dev = "/dev/sr4"
    dm = _make_drive_manager(dev, "SIMPSONS_S9D4", "DVD")
    dm.lock_tray = MagicMock()
    dm.unlock_tray = MagicMock()
    dm.set_drive_read_speed = MagicMock()
    dm.ensure_dvd_region = MagicMock()
    dm.get_disc_fingerprint = MagicMock(return_value="fp123")
    dm.record_completed_disc = MagicMock()
    dm.set_drive_busy = MagicMock()

    fake_api = _build_pipeline_api(tmp_path, dm)
    fake_api.transcoder.rip_dvd_titles = AsyncMock(side_effect=RuntimeError("HandBrake stalled"))

    # 1. Extraction failure keeps retry selection intact
    with patch.object(pipeline, "_api", return_value=fake_api), \
         patch.object(pipeline, "_check_pre_rip_animated", new=AsyncMock(return_value=False)), \
         patch.object(pipeline, "spawn", side_effect=lambda coro, **_kw: coro.close()), \
         patch.object(pipeline.asyncio, "sleep", new=AsyncMock()):
        await pipeline.run_disc_pipeline(
            "SIMPSONS_S9D4", "DVD", dev, selected_titles=[4], title_backend="handbrake"
        )
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == ([4], "handbrake")
    assert dm.get_drive(dev).last_error == "HandBrake stalled"

    # 2. Manual eject / RipCancelledError clears retry selection
    fake_api.transcoder.rip_dvd_titles = AsyncMock(side_effect=RipCancelledError("ejected"))
    with patch.object(pipeline, "_api", return_value=fake_api), \
         patch.object(pipeline, "_check_pre_rip_animated", new=AsyncMock(return_value=False)), \
         patch.object(pipeline, "spawn", side_effect=lambda coro, **_kw: coro.close()), \
         patch.object(pipeline.asyncio, "sleep", new=AsyncMock()):
        await pipeline.run_disc_pipeline(
            "SIMPSONS_S9D4", "DVD", dev, selected_titles=[4], title_backend="handbrake"
        )
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == (None, None)

    # 3. Extraction success clears retry selection
    out_file = tmp_path / "ok.mkv"
    out_file.write_bytes(b"data")
    fake_api.transcoder.rip_dvd_titles = AsyncMock(return_value=[out_file])
    with patch.object(pipeline, "_api", return_value=fake_api), \
         patch.object(pipeline, "_check_pre_rip_animated", new=AsyncMock(return_value=False)), \
         patch.object(pipeline, "spawn", side_effect=lambda coro, **_kw: coro.close()), \
         patch.object(pipeline.asyncio, "sleep", new=AsyncMock()):
        await pipeline.run_disc_pipeline(
            "SIMPSONS_S9D4", "DVD", dev, selected_titles=[4], title_backend="handbrake"
        )
    assert dm.get_retry_selection(dev, "SIMPSONS_S9D4") == (None, None)


@pytest.mark.asyncio
async def test_concurrent_title_scans_coalesce_per_drive():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch
    from backend.api.routers import drives as drives_router

    dev = "/dev/sr4"
    drives_router._INFLIGHT_TITLE_SCANS.clear()

    drive_obj = SimpleNamespace(
        device_path=dev,
        state=drives_router.DriveState.DISC_DETECTED.value,
        disc_label="SIMPSONS_SEASON_18_D4",
        disc_type="DVD",
    )
    dm = MagicMock()
    dm.get_drive.return_value = drive_obj
    dm.get_hardware_status.return_value = (
        drives_router.DriveState.DISC_DETECTED,
        "SIMPSONS_SEASON_18_D4",
        "DVD",
    )

    gate = asyncio.Event()
    call_count = 0

    async def slow_get_disc_info(device_path: str, min_length_seconds: int = 120):
        nonlocal call_count
        call_count += 1
        await gate.wait()
        return {
            "titles": [
                {"index": 0, "name": "Title 0", "duration_seconds": 1314, "chapters": 5},
                {"index": 1, "name": "Title 1", "duration_seconds": 1305, "chapters": 5},
            ]
        }

    fake_api = SimpleNamespace(
        drive_manager=dm,
        active_pipeline_drives=set(),
        settings=SimpleNamespace(min_title_length_seconds=300),
        transcoder=SimpleNamespace(salvage_ripper=SimpleNamespace(_needs_scsi_css_unlock=lambda _d: True)),
        ripper=SimpleNamespace(get_disc_info=AsyncMock(side_effect=slow_get_disc_info)),
    )

    with (
        patch.object(drives_router, "_api", return_value=fake_api),
        patch.object(
            drives_router,
            "annotate_titles_with_rip_history",
            new=AsyncMock(return_value={"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}),
        ),
    ):
        t1 = asyncio.create_task(drives_router.scan_drive_titles(device_path=dev))
        t2 = asyncio.create_task(drives_router.scan_drive_titles(device_path=dev))
        await asyncio.sleep(0.05)
        gate.set()
        r1, r2 = await asyncio.gather(t1, t2)

        assert call_count == 1
        assert r1 == r2
        assert len(r1["titles"]) == 2
        assert dev not in drives_router._INFLIGHT_TITLE_SCANS

        # Subsequent call after completion runs a fresh scan
        r3 = await drives_router.scan_drive_titles(device_path=dev)
        assert call_count == 2
        assert len(r3["titles"]) == 2
