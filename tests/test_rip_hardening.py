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


@pytest.mark.asyncio
async def test_mid_rip_stall_preserves_healthy_mkvs_and_unlinks_truncated(tmp_path: Path):
    import json
    from backend.core.ripper import MAKEMKV_META_FILENAME

    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")
    ripper.ACTIVE_RIP_TIMEOUT = 0.05

    f0 = tmp_path / "title_t00.mkv"
    f1 = tmp_path / "title_t01.mkv"
    f2 = tmp_path / "title_t02.mkv"
    f0.write_bytes(b"ok0")
    f1.write_bytes(b"ok1")
    f2.write_bytes(b"trunc2")

    lines = [
        b'TCOUNT:3\n',
        b'TINFO:0,9,0,"0:23:00"\n',
        b'TINFO:0,27,0,"title_t00.mkv"\n',
        b'TINFO:1,9,0,"0:23:00"\n',
        b'TINFO:1,27,0,"title_t01.mkv"\n',
        b'TINFO:2,9,0,"0:23:00"\n',
        b'TINFO:2,27,0,"title_t02.mkv"\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'PRGV:50000,50000,65536\n',
    ]
    t_clock = [1000.0]

    async def fake_readline():
        if lines:
            return lines.pop(0)
        # First timeout records last_file_bytes > 0; subsequent timeout advances past 180s grace
        t_clock[0] += 200.0
        raise asyncio.TimeoutError()

    fake_proc = MagicMock()
    fake_proc.pid = 77799
    fake_proc.returncode = None
    fake_proc.kill = MagicMock(side_effect=lambda: setattr(fake_proc, "returncode", -9))
    fake_proc.wait = AsyncMock(return_value=-9)
    fake_proc.stdout = MagicMock()
    fake_proc.stdout.readline = fake_readline

    durations = {
        "title_t00.mkv": 1375.0,
        "title_t01.mkv": 1382.0,
        "title_t02.mkv": 210.0,
    }

    with (
        patch.object(ripper, "_resolve_binary", return_value="/usr/bin/makemkvcon"),
        patch.object(ripper, "_get_dmesg_lines", return_value=[]),
        patch.object(ripper, "check_scrambled_errors", return_value=False),
        patch.object(MakeMKVRipper, "_probe_mkv_duration", side_effect=lambda p: durations[p.name]),
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
        patch("asyncio.sleep", new=AsyncMock()),
        patch("time.monotonic", side_effect=lambda: t_clock[0]),
    ):
        with pytest.raises(PartialExtractionError) as exc_info:
            await ripper.rip_disc("/dev/sr3", tmp_path)

    err = exc_info.value
    assert "MakeMKV stalled" in str(err)
    assert err.saved_files == [f0, f1]
    assert err.total_titles == 3
    assert err.failed_count == 1
    assert err.makemkv_titles == {0: 1380, 1: 1380, 2: 1380}
    assert f0.exists() and f1.exists()
    assert not f2.exists()
    sidecar = tmp_path / MAKEMKV_META_FILENAME
    assert sidecar.exists()
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    assert meta["title_t00.mkv"]["duration_seconds"] == 1380
    assert meta["title_t01.mkv"]["duration_seconds"] == 1380


@pytest.mark.asyncio
async def test_open_phase_stall_with_no_mkvs_raises_plain_runtime_error(tmp_path: Path):
    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")
    ripper.DISC_OPEN_TIMEOUT = 0.05

    fake_proc = MagicMock()
    fake_proc.pid = 77800
    fake_proc.returncode = None
    fake_proc.kill = MagicMock(side_effect=lambda: setattr(fake_proc, "returncode", -9))
    fake_proc.wait = AsyncMock(return_value=-9)
    fake_proc.stdout = MagicMock()
    fake_proc.stdout.readline = AsyncMock(side_effect=asyncio.TimeoutError())

    with (
        patch.object(ripper, "_resolve_binary", return_value="/usr/bin/makemkvcon"),
        patch.object(ripper, "_get_dmesg_lines", return_value=[]),
        patch.object(ripper, "check_scrambled_errors", return_value=False),
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        with pytest.raises(RuntimeError, match="MakeMKV stalled") as exc_info:
            await ripper.rip_disc("/dev/sr3", tmp_path)

    assert type(exc_info.value) is RuntimeError


@pytest.mark.asyncio
async def test_run_disc_pipeline_salvages_immediately_on_mid_rip_stall(tmp_path: Path):
    dev = "/dev/sr3"
    drv = DriveInfo(device_path=dev, disc_label="SIMPSONSS3D4", disc_type="DVD", state=DriveState.BUSY.value)
    ripper = MakeMKVRipper()

    f1 = tmp_path / "title_t00.mkv"
    f2 = tmp_path / "title_t01.mkv"
    f3 = tmp_path / "title_t02_salvaged.mkv"
    f1.write_bytes(b"ok1")
    f2.write_bytes(b"ok2")
    f3.write_bytes(b"salvaged3")

    rip_mock = AsyncMock(
        side_effect=PartialExtractionError(
            "MakeMKV stalled on /dev/sr3: No response received for 360s during 'Saving to MKV file'.",
            saved_files=[f1, f2],
            failed_count=1,
            total_titles=3,
            makemkv_titles={0: 1375, 1: 1375, 2: 1380},
        )
    )
    salvage_mock = AsyncMock(return_value=[f3])

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_on_finish", False))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_already_ripped", False))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-stall"))
        stack.enter_context(patch.object(api_main.drive_manager, "get_drive_ioctl_status", return_value=CDS_DISC_OK))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("The Simpsons", None, None)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
        stack.enter_context(patch.object(api_main.transcoder, "salvage_failed_dvd_titles", new=salvage_mock))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=lambda coro, **kw: coro.close() if hasattr(coro, "close") else None))
        stack.enter_context(patch("backend.services.pipeline.asyncio.sleep", new=AsyncMock()))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_mock))
        await run_disc_pipeline("SIMPSONSS3D4", "DVD", dev)

    assert rip_mock.await_count == 1
    salvage_mock.assert_awaited_once()
    salvage_kwargs = salvage_mock.await_args.kwargs
    assert salvage_kwargs["saved_files"] == [f1, f2]
    assert salvage_kwargs["makemkv_titles"] == {0: 1375, 1: 1375, 2: 1380}
    assert f1.exists() and f2.exists() and f3.exists()


@pytest.mark.asyncio
async def test_makemkv_error_summary_filters_startup_and_version_banners(tmp_path: Path):
    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")

    fake_proc = MagicMock()
    fake_proc.pid = 77901
    fake_proc.returncode = 1
    fake_proc.wait = AsyncMock(return_value=1)
    fake_proc.stdout = AsyncMock()
    fake_proc.stdout.readline = AsyncMock(
        side_effect=[
            b'MSG:1005,0,1,"MakeMKV v1.18.4 linux(x64-release) started"\n',
            b'MSG:5042,0,0,"The new version 2.1.0 is available for download at http://www.makemkv.com/download/"\n',
            b'MSG:3007,0,0,"Using direct disc access mode"\n',
            b'MSG:5010,0,0,"Failed to open disc"\n',
            b"",
        ]
    )

    with (
        patch.object(ripper, "_resolve_binary", return_value="/usr/bin/makemkvcon"),
        patch.object(ripper, "_get_dmesg_lines", return_value=[]),
        patch.object(ripper, "check_scrambled_errors", return_value=False),
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        with pytest.raises(PartialExtractionError) as exc_info:
            await ripper.rip_disc("/dev/sr3", tmp_path)

    msg = str(exc_info.value)
    assert "Failed to open disc" in msg
    assert "started" not in msg.lower()
    assert "is available for download" not in msg.lower()


@pytest.mark.asyncio
async def test_rip_disc_stall_after_scsi_medium_error_tags_read_error(tmp_path: Path):
    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")
    ripper.DISC_OPEN_TIMEOUT = 0.05

    lines = [
        b'MSG:2003,0,3,"Error \'Scsi error - MEDIUM ERROR:L-EC UNCORRECTABLE ERROR\' occurred while reading"\n',
        b'PRGC:3103,0,"Processing titles"\n',
    ]
    line_idx = 0

    async def _fake_readline():
        nonlocal line_idx
        if line_idx < len(lines):
            val = lines[line_idx]
            line_idx += 1
            return val
        await asyncio.sleep(5.0)
        return b""

    fake_proc = MagicMock()
    fake_proc.pid = 77902
    fake_proc.returncode = None
    fake_proc.terminate = MagicMock()
    fake_proc.kill = MagicMock()
    fake_proc.wait = AsyncMock(return_value=-15)
    fake_proc.stdout = AsyncMock()
    fake_proc.stdout.readline = _fake_readline

    with (
        patch.object(ripper, "_resolve_binary", return_value="/usr/bin/makemkvcon"),
        patch.object(ripper, "_get_dmesg_lines", return_value=[]),
        patch.object(ripper, "check_scrambled_errors", return_value=False),
        patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=fake_proc)),
    ):
        with pytest.raises(RuntimeError) as exc_info:
            await ripper.rip_disc("/dev/sr6", tmp_path)

    msg = str(exc_info.value)
    assert "MakeMKV stalled" in msg
    assert "SCSI medium/read error detected" in msg


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "err_msg,expected_attempts,expected_speeds",
    [
        (
            "MakeMKV stalled on /dev/sr6: No response received for 120s during 'Processing titles'. "
            "The disc may be unreadable or copy-protected. (SCSI medium/read error detected)",
            2,
            [0, 8],
        ),
        (
            "MakeMKV stalled on /dev/sr6: No response received for 120s during 'Processing titles'. "
            "The disc may be unreadable or copy-protected.",
            3,
            [0, 0, 0],
        ),
    ],
)
async def test_dvd_scan_stall_falls_back_to_handbrake_salvage(
    tmp_path: Path, err_msg: str, expected_attempts: int, expected_speeds: list[int]
):
    dev = "/dev/sr6"
    drv = DriveInfo(device_path=dev, sg_device="/dev/sg7", model="BD", vendor="HL-DT-ST", state="busy")
    ripper = MakeMKVRipper(makemkvcon_bin="/usr/bin/makemkvcon")
    salvaged_file = tmp_path / "salvaged_t00.mkv"
    salvaged_file.write_bytes(b"salvaged0")

    rip_mock = AsyncMock(side_effect=RuntimeError(err_msg))
    salvage_mock = AsyncMock(return_value=[salvaged_file])
    speed_calls: list[int] = []

    def _capture_speed(_dev: str, speed: int):
        speed_calls.append(speed)
        return True

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "max_read_speed", 0))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_on_finish", False))
        stack.enter_context(patch.object(api_main.settings, "auto_eject_already_ripped", False))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-scan-stall"))
        stack.enter_context(patch.object(api_main.drive_manager, "get_drive_ioctl_status", return_value=CDS_DISC_OK))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", side_effect=_capture_speed))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("The Simpsons", None, None)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
        stack.enter_context(patch.object(api_main.transcoder, "salvage_failed_dvd_titles", new=salvage_mock))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=lambda coro, **kw: coro.close() if hasattr(coro, "close") else None))
        stack.enter_context(patch("backend.services.pipeline.asyncio.sleep", new=AsyncMock()))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_mock))
        await run_disc_pipeline("SIMPSONS_S9D3", "DVD", dev)

    assert rip_mock.await_count == expected_attempts
    # Ignore final unlock/reset speed call if appended after extraction succeeds
    assert speed_calls[:expected_attempts] == expected_speeds
    salvage_mock.assert_awaited_once()
    assert salvage_mock.await_args.kwargs["saved_files"] == []
    assert salvaged_file.exists()
