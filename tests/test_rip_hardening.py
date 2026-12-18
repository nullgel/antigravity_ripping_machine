import asyncio
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api import main as api_main
from backend.api.schemas import DriveInfo
from backend.core.drive_manager import (
    CDS_DISC_OK,
    CDS_DRIVE_NOT_READY,
    CDS_NO_DISC,
    CDS_TRAY_OPEN,
    DriveManager,
    DriveState,
)
from backend.core.ripper import HardwareCSSError, MakeMKVRipper, PartialExtractionError
from backend.services.pipeline import _is_drive_ejected, run_disc_pipeline


def test_check_scrambled_errors_timestamps_and_backcompat():
    ripper = MakeMKVRipper()
    pre_rip_lines = [
        "[ 100.000000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
        "[ 101.000000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
    ]
    marker = MakeMKVRipper._get_dmesg_marker(pre_rip_lines)
    assert marker == (101.0, 2)

    # Ring buffer wraps so len(lines) stays 2, but timestamps <= 101.0 are ignored
    wrapped_no_new = [
        "[ 100.500000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
        "[ 101.000000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
    ]
    with patch.object(ripper, "_get_dmesg_lines", return_value=wrapped_no_new):
        assert ripper.check_scrambled_errors("/dev/sr4", marker) is False

    # Post-start scrambled error (ts > 101.0) is detected even when ring buffer has same line count
    post_start = [
        "[ 101.000000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
        "[ 105.250000] sr 0:0:4:0: [sr4] Add. Sense: Read of scrambled sector without authentication",
    ]
    with patch.object(ripper, "_get_dmesg_lines", return_value=post_start):
        assert ripper.check_scrambled_errors("/dev/sr4", marker) is True

    # Integer since_line_count remains backwards-compatible
    with patch.object(ripper, "_get_dmesg_lines", return_value=pre_rip_lines):
        assert ripper.check_scrambled_errors("/dev/sr4", since_line_count=2) is False
        assert ripper.check_scrambled_errors("/dev/sr4", since_line_count=1) is True


@pytest.mark.asyncio
async def test_hardware_css_error_preserves_saved_files_and_avoids_self_referral(tmp_path: Path):
    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")
    saved_mkv = tmp_path / "title_t00.mkv"
    saved_mkv.write_bytes(b"\x00" * (12 * 1024 * 1024))

    fake_proc = MagicMock()
    fake_proc.returncode = 11
    fake_proc.wait = AsyncMock(return_value=11)
    fake_proc.stdout = AsyncMock()
    fake_proc.stdout.readline = AsyncMock(
        side_effect=[
            b'MSG:5003,0,0,"Failed to save title 1 to file title_t01.mkv"\n',
            b"",
        ]
    )

    with (
        patch.object(ripper, "_resolve_binary", return_value="/usr/bin/makemkvcon"),
        patch.object(ripper, "_get_dmesg_lines", return_value=["[ 50.0] kernel ready"]),
        patch.object(ripper, "check_scrambled_errors", return_value=True),
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
    ):
        with pytest.raises(HardwareCSSError) as exc_info:
            await ripper.rip_disc(device="/dev/sr1", output_dir=tmp_path)

    err = exc_info.value
    assert isinstance(err, RuntimeError)
    assert isinstance(err, PartialExtractionError)
    assert "Hardware CSS Error on /dev/sr1" in str(err)
    assert "(e.g. /dev/sr0 or /dev/sr1)" not in str(err)
    assert err.saved_files == [saved_mkv]


def test_is_drive_ejected_does_not_abort_on_drive_not_ready(tmp_path: Path):
    dev = "/dev/sr3"
    dm = DriveManager(default_device=dev)
    dm._drives = {
        dev: DriveInfo(device_path=dev, disc_label="MY_DVD", disc_type="DVD", state=DriveState.BUSY.value)
    }

    with patch.object(api_main, "drive_manager", dm):
        with (
            patch("os.path.exists", return_value=True),
            patch("os.open", return_value=99),
            patch("os.close"),
            patch("fcntl.ioctl", return_value=CDS_DRIVE_NOT_READY),
        ):
            assert _is_drive_ejected(dev) is False

        with (
            patch("os.path.exists", return_value=True),
            patch("os.open", return_value=99),
            patch("os.close"),
            patch("fcntl.ioctl", return_value=CDS_TRAY_OPEN),
        ):
            assert _is_drive_ejected(dev) is True

        with (
            patch("os.path.exists", return_value=True),
            patch("os.open", return_value=99),
            patch("os.close"),
            patch("fcntl.ioctl", return_value=CDS_NO_DISC),
        ):
            assert _is_drive_ejected(dev) is True


@pytest.mark.asyncio
async def test_run_disc_pipeline_retries_hardware_css_once(tmp_path: Path):
    dev = "/dev/sr1"
    drv = DriveInfo(device_path=dev, disc_label="7000080018_1", disc_type="DVD", state=DriveState.BUSY.value)
    orig_sleep = asyncio.sleep

    async def fast_sleep(_delay):
        await orig_sleep(0)

    def _base_patches(stack: ExitStack, ripper_inst: MakeMKVRipper):
        stack.enter_context(patch.object(api_main, "ripper", ripper_inst))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_on_finish", False))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_already_ripped", False))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-css"))
        stack.enter_context(patch.object(api_main.drive_manager, "get_drive_ioctl_status", return_value=CDS_DISC_OK))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Test Show", None, None)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=False)))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=lambda coro, **kw: coro.close() if hasattr(coro, "close") else None))
        stack.enter_context(patch("backend.services.pipeline.asyncio.sleep", side_effect=fast_sleep))

    # Case A: Attempt 1 raises HardwareCSSError with 5 files, Attempt 2 succeeds
    ripper_a = MakeMKVRipper()
    ok_mkv = tmp_path / "staging_ok.mkv"
    ok_mkv.write_bytes(b"\x00" * 1024)
    rip_mock_a = AsyncMock(
        side_effect=[
            HardwareCSSError("Hardware CSS Error on /dev/sr1: dropped mid-disc", saved_files=[ok_mkv]),
            [ok_mkv],
        ]
    )
    with ExitStack() as stack:
        _base_patches(stack, ripper_a)
        stack.enter_context(patch.object(ripper_a, "rip_disc", new=rip_mock_a))
        await run_disc_pipeline("7000080018_1", "DVD", dev)
    assert rip_mock_a.await_count == 2

    # Case B: Attempt 1 and Attempt 2 both raise HardwareCSSError -> fails fast after Attempt 2 (no Attempt 3)
    ripper_b = MakeMKVRipper()
    rip_mock_b = AsyncMock(
        side_effect=HardwareCSSError("Hardware CSS Error on /dev/sr1: persistent", saved_files=[])
    )
    with ExitStack() as stack:
        _base_patches(stack, ripper_b)
        stack.enter_context(patch.object(ripper_b, "rip_disc", new=rip_mock_b))
        await run_disc_pipeline("7000080018_1", "DVD", dev)
    assert rip_mock_b.await_count == 2


@pytest.mark.asyncio
async def test_run_disc_pipeline_open_failure_skips_salvage_and_waits_ready(tmp_path: Path):
    dev = "/dev/sr3"
    drv = DriveInfo(device_path=dev, disc_label="DISC", disc_type="DVD", state=DriveState.BUSY.value)
    ripper = MakeMKVRipper()
    orig_sleep = asyncio.sleep
    sleep_delays: list[float] = []

    async def capture_sleep(delay):
        sleep_delays.append(delay)
        await orig_sleep(0)

    rip_mock = AsyncMock(side_effect=PartialExtractionError("MakeMKV failed on /dev/sr3: Failed to open disc"))
    salvage_mock = AsyncMock(return_value=[])
    wait_mock = AsyncMock(return_value=True)

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_on_finish", False))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-open"))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Disc", None, None)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=False)))
        stack.enter_context(patch("backend.services.pipeline._wait_for_drive_ready", new=wait_mock))
        stack.enter_context(patch.object(api_main.transcoder, "salvage_failed_dvd_titles", new=salvage_mock))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=lambda coro, **kw: coro.close() if hasattr(coro, "close") else None))
        stack.enter_context(patch("backend.services.pipeline.asyncio.sleep", side_effect=capture_sleep))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_mock))
        await run_disc_pipeline("DISC", "DVD", dev)

    assert rip_mock.await_count == 3
    salvage_mock.assert_not_awaited()
    assert wait_mock.await_count == 2
    assert sleep_delays == [8.0, 8.0]
