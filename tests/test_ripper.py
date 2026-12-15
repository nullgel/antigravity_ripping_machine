import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock
from backend.core.ripper import MakeMKVRipper

def test_check_scrambled_errors_detection():
    ripper = MakeMKVRipper()
    
    mock_dmesg = [
        "Linux version 6.6.44",
        "sr 0:0:59:0: [sr2] tag#703 Add. Sense: Read of scrambled sector without authentication",
        "Buffer I/O error on dev sr2, logical block 1979014, async page read"
    ]
    
    with patch.object(ripper, "_get_dmesg_lines", return_value=mock_dmesg):
        assert ripper.check_scrambled_errors("/dev/sr2") is True
        assert ripper.check_scrambled_errors("/dev/sr6") is False
        assert ripper.check_scrambled_errors("/dev/sr7") is False

def test_check_scrambled_errors_since_baseline():
    ripper = MakeMKVRipper()
    
    # Error occurred in old logs before baseline
    mock_dmesg = [
        "sr 0:0:59:0: [sr2] tag#703 Add. Sense: Read of scrambled sector without authentication",
        "some normal log 1",
        "some normal log 2"
    ]
    
    with patch.object(ripper, "_get_dmesg_lines", return_value=mock_dmesg):
        # If baseline is after the error line (line 1), it shouldn't trigger for a new session
        assert ripper.check_scrambled_errors("/dev/sr2", since_line_count=1) is False
        # If baseline is 0 (from start), it finds it
        assert ripper.check_scrambled_errors("/dev/sr2", since_line_count=0) is True


@pytest.mark.asyncio
async def test_ripper_progress_phase1_disc_opening_does_not_spike_100(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'PRGC:5018,0,"Opening DVD disc"\n',
        b'PRGV:32768,32768,65536\n',
        b'PRGV:65536,65536,65536\n',  # Phase 1 completes: MUST NOT emit 100%
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'PRGV:0,0,65536\n',
        b'PRGV:6553,6553,65536\n',   # ~10%
        b'Saving to title_00.mkv\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    reported_progresses = []
    def callback(pct, op, eta):
        reported_progresses.append((pct, op, eta))

    # Create dummy output file so ripper considers it a success
    out_file = tmp_path / "title_00.mkv"
    out_file.write_bytes(b"dummy")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            files = await ripper.rip_disc("/dev/sr0", tmp_path, progress_callback=callback)

    assert len(files) == 1
    # Check that while opening disc, progress stayed at 0.0% and ETA was None
    opening_progresses = [pct for pct, op, eta in reported_progresses if "Opening" in op]
    assert all(pct == 0.0 for pct in opening_progresses), f"Opening disc had non-zero progress: {opening_progresses}"

    # Check saving progresses
    saving_progresses = [pct for pct, op, eta in reported_progresses if "Saving" in op]
    # The last saving progress should be ~10%
    assert saving_progresses[-1] > 0.0
    # Must never have spiked to 100% during the rip
    assert all(pct < 100.0 for pct, op, eta in reported_progresses)


@pytest.mark.asyncio
async def test_ripper_progress_saving_is_monotonic(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'PRGV:1000,1000,65536\n',
        b'PRGV:2000,2000,65536\n',
        # Simulated out-of-order or title reset from stdout
        b'PRGV:500,1500,65536\n',
        b'PRGV:3000,3000,65536\n',
        b'Saving to title_01.mkv\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    reported_progresses = []
    def callback(pct, op, eta):
        reported_progresses.append(pct)

    out_file = tmp_path / "title_01.mkv"
    out_file.write_bytes(b"dummy")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            await ripper.rip_disc("/dev/sr0", tmp_path, progress_callback=callback)

    # Progress values must be strictly non-decreasing
    for i in range(1, len(reported_progresses)):
        assert reported_progresses[i] >= reported_progresses[i - 1], (
            f"Progress decreased: {reported_progresses[i-1]} -> {reported_progresses[i]}"
        )


@pytest.mark.asyncio
async def test_ripper_raises_on_scrambled_sector_with_partial_files(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'TCOUNT:2\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b'MSG:2003,0,1,"Read of scrambled sector without authentication"\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    out_file = tmp_path / "title_00.mkv"
    out_file.write_bytes(b"dummy")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with pytest.raises(RuntimeError) as exc_info:
                await ripper.rip_disc("/dev/sr3", tmp_path)
            assert "Hardware CSS Error" in str(exc_info.value)
            assert "/dev/sr3" in str(exc_info.value)


@pytest.mark.asyncio
async def test_ripper_succeeds_even_if_dmesg_has_scrambled_noise(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'TCOUNT:1\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    out_file = tmp_path / "title_00.mkv"
    out_file.write_bytes(b"dummy")

    mock_dmesg = [
        "sr 0:0:59:0: [sr0] tag#703 Add. Sense: Read of scrambled sector without authentication",
    ]

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with patch.object(ripper, "_get_dmesg_lines", return_value=mock_dmesg):
                files = await ripper.rip_disc("/dev/sr0", tmp_path)
                assert len(files) == 1


@pytest.mark.asyncio
async def test_ripper_raises_on_failed_titles(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b'MSG:5003,0,1,"Failed to save title 1 to file title_01.mkv"\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    out_file = tmp_path / "title_00.mkv"
    out_file.write_bytes(b"dummy")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with pytest.raises(RuntimeError) as exc_info:
                await ripper.rip_disc("/dev/sr7", tmp_path)
            assert "title(s) failed to save" in str(exc_info.value)


@pytest.mark.asyncio
async def test_ripper_raises_on_missing_qualifying_titles(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'TCOUNT:4\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b'Saving to title_01.mkv\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    (tmp_path / "title_00.mkv").write_bytes(b"dummy")
    (tmp_path / "title_01.mkv").write_bytes(b"dummy")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with pytest.raises(RuntimeError) as exc_info:
                await ripper.rip_disc("/dev/sr3", tmp_path)
            assert "Incomplete extraction" in str(exc_info.value)
            assert "2 missing" in str(exc_info.value)


@pytest.mark.asyncio
async def test_ripper_eta_responsive_recovery(tmp_path):
    ripper = MakeMKVRipper()
    lines = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'PRGV:655,655,65536\n',      # ~1%
        b'PRGV:1310,1310,65536\n',    # ~2%
        b'PRGV:13107,13107,65536\n',  # ~20%
        b'PRGV:19660,19660,65536\n',  # ~30%
        b'PRGV:32768,32768,65536\n',  # ~50%
        b'Saving to title_00.mkv\n',
        b''
    ]

    cur_time = [1000.0]
    async def mock_readline():
        if not lines:
            return b''
        cur_time[0] += 12.0
        return lines.pop(0)

    mock_proc = AsyncMock()
    mock_proc.stdout.readline = mock_readline
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    (tmp_path / "title_00.mkv").write_bytes(b"dummy")

    reported_etas = []
    def callback(pct, op, eta):
        reported_etas.append((pct, eta))

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with patch("time.monotonic", side_effect=lambda: cur_time[0]):
                await ripper.rip_disc("/dev/sr0", tmp_path, progress_callback=callback)

    valid_etas = [eta for pct, eta in reported_etas if eta is not None]
    assert len(valid_etas) > 0
    # The calculated ETA should be reasonable (< 500s) and not inflated to thousands of seconds
    assert valid_etas[-1] < 500
    # ETA should decrease as progress advances at sustained speed
    assert valid_etas[-1] <= valid_etas[0]


@pytest.mark.asyncio
async def test_ripper_optical_read_speed_telemetry(tmp_path):
    import io

    ripper = MakeMKVRipper()
    lines = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'PRGV:655,655,65536\n',      # ~1%
        b'PRGV:6553,6553,65536\n',    # ~10%
        b'PRGV:13107,13107,65536\n',  # ~20%
        b'Saving to title_00.mkv\n',
        b''
    ]

    cur_time = [1000.0]
    byte_count = [0]

    async def mock_readline():
        if not lines:
            return b''
        cur_time[0] += 1.0
        byte_count[0] += 11 * 1024 * 1024  # ~11 MB/s
        return lines.pop(0)

    mock_proc = AsyncMock()
    mock_proc.pid = 99999
    mock_proc.stdout.readline = mock_readline
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    (tmp_path / "title_00.mkv").write_bytes(b"dummy")

    speeds = []
    def callback(pct, op, eta, speed_mb=None, speed_mult=None):
        if speed_mb is not None:
            speeds.append((speed_mb, speed_mult))

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with patch("time.monotonic", side_effect=lambda: cur_time[0]):
                with patch.object(Path, "exists", return_value=True):
                    with patch("builtins.open", side_effect=lambda *a, **k: io.StringIO(f"rchar: {byte_count[0]}\n")):
                        with patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
                            await ripper.rip_disc("/dev/sr0", tmp_path, progress_callback=callback, disc_type="DVD")

    assert len(speeds) > 0
    last_speed_mb, last_speed_mult = speeds[-1]
    # ~11 MB/s
    assert 9.0 <= last_speed_mb <= 13.0
    # ~8x DVD (11 / 1.385 = 7.94)
    assert 6.5 <= last_speed_mult <= 9.5


@pytest.mark.asyncio
async def test_ripper_partial_extraction_error_preserves_saved_and_durations(tmp_path):
    from backend.core.ripper import PartialExtractionError

    ripper = MakeMKVRipper()
    lines = [
        b'TCOUNT:4\n',
        b'TINFO:0,9,0,"0:22:30"\n',
        b'TINFO:1,9,0,"0:22:45"\n',
        b'TINFO:2,9,0,"0:22:20"\n',
        b'TINFO:3,9,0,"1:30:00"\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'MSG:5003,0,1,"Failed to save title 1 to file GRAVITY_t01.mkv"\n',
        b'MSG:1003,0,1,"Encountered 22 errors of type \'Read Error\'"\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    (tmp_path / "GRAVITY_t00.mkv").write_bytes(b"ok0")
    (tmp_path / "GRAVITY_t02.mkv").write_bytes(b"ok2")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
        with patch("asyncio.sleep", AsyncMock()):
            with patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
                with pytest.raises(PartialExtractionError) as exc_info:
                    await ripper.rip_disc("/dev/sr8", tmp_path)

    err = exc_info.value
    assert err.is_read_error is True
    assert err.failed_count == 1
    assert err.total_titles == 4
    assert [p.name for p in err.saved_files] == ["GRAVITY_t00.mkv", "GRAVITY_t02.mkv"]
    assert err.makemkv_titles == {0: 1350, 1: 1365, 2: 1340, 3: 5400}


@pytest.mark.asyncio
async def test_ripper_captures_makemkv_playlist_and_segment_sidecar(tmp_path):
    import json
    from backend.core.ripper import MAKEMKV_META_FILENAME

    ripper = MakeMKVRipper()
    lines = [
        b'TCOUNT:4\n',
        b'TINFO:12,8,0,"37"\n',
        b'TINFO:12,9,0,"1:33:37"\n',
        b'TINFO:12,16,0,"00800.mpls"\n',
        b'TINFO:12,25,0,"11"\n',
        b'TINFO:12,26,0,"101,105,109"\n',
        b'TINFO:12,27,0,"Brave_t12.mkv"\n',
        b'TINFO:14,8,0,"37"\n',
        b'TINFO:14,9,0,"1:34:12"\n',
        b'TINFO:14,16,0,"00801.mpls"\n',
        b'TINFO:14,25,0,"11"\n',
        b'TINFO:14,26,0,"102,105,110"\n',
        b'TINFO:14,27,0,"Brave_t14.mkv"\n',
        b'TINFO:15,8,0,"37"\n',
        b'TINFO:15,9,0,"1:34:12"\n',
        b'TINFO:15,16,0,"00802.mpls"\n',
        b'TINFO:15,25,0,"11"\n',
        b'TINFO:15,26,0,"103,105,111"\n',
        b'TINFO:15,27,0,"Brave_t15.mkv"\n',
        b'TINFO:19,8,0,"0"\n',
        b'TINFO:19,9,0,"1:19:25"\n',
        b'TINFO:19,16,0,"00105.m2ts"\n',
        b'TINFO:19,25,0,"1"\n',
        b'TINFO:19,26,0,"105"\n',
        b'TINFO:19,27,0,"Brave_t19.mkv"\n',
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b''
    ]

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = lines
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    for fname in ("Brave_t12.mkv", "Brave_t14.mkv", "Brave_t15.mkv", "Brave_t19.mkv"):
        (tmp_path / fname).write_bytes(b"mkv")

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
        saved = await ripper.rip_disc("/dev/sr6", tmp_path)

    assert len(saved) == 4
    sidecar_path = tmp_path / MAKEMKV_META_FILENAME
    assert sidecar_path.exists()
    meta = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert meta["Brave_t12.mkv"]["source_file"] == "00800.mpls"
    assert meta["Brave_t12.mkv"]["chapters"] == 37
    assert meta["Brave_t12.mkv"]["segment_map"] == ["101", "105", "109"]
    assert meta["Brave_t14.mkv"]["source_file"] == "00801.mpls"
    assert meta["Brave_t19.mkv"]["source_file"] == "00105.m2ts"
    assert meta["Brave_t19.mkv"]["chapters"] == 0
    assert meta["Brave_t19.mkv"]["segment_map"] == ["105"]


@pytest.mark.asyncio
async def test_ripper_aborts_startup_spinlock_with_zero_read_bytes_and_allows_real_disc_reads(tmp_path):
    import asyncio
    import builtins
    import io

    ripper = MakeMKVRipper()
    orig_exists = Path.exists
    orig_open = builtins.open

    def make_io_patches(pid_val: int, io_text: str):
        target_io = f"/proc/{pid_val}/io"

        def patched_exists(p):
            if str(p) == target_io:
                return True
            return orig_exists(p)

        def patched_open(file, *args, **kwargs):
            if str(file) == target_io:
                return io.StringIO(io_text)
            return orig_open(file, *args, **kwargs)

        return patched_exists, patched_open

    # 1. Startup spin-lock (rchar ~6.7 MB from libraries, read_bytes == 0) aborts immediately
    spin_dir = tmp_path / "spin"
    spin_proc = AsyncMock()
    spin_proc.pid = 99998
    spin_proc.returncode = None

    def _kill_spin():
        spin_proc.returncode = -9

    spin_proc.kill = MagicMock(side_effect=_kill_spin)
    spin_proc.wait = AsyncMock(return_value=-9)
    spin_proc.stdout.readline = AsyncMock(side_effect=asyncio.TimeoutError())

    spin_ops: list[str] = []

    def spin_cb(pct, op, eta, speed_mb=None, speed_mult=None):
        spin_ops.append(op)

    spin_exists, spin_open = make_io_patches(99998, "rchar: 6776742\nwchar: 980\nread_bytes: 0\n")
    with patch("asyncio.create_subprocess_exec", return_value=spin_proc), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("backend.core.ripper.MakeMKVRipper.check_scrambled_errors", return_value=False), \
         patch.object(Path, "exists", autospec=True, side_effect=spin_exists), \
         patch("builtins.open", side_effect=spin_open):
        with pytest.raises(RuntimeError, match="MakeMKV stalled"):
            await ripper.rip_disc("/dev/sr5", spin_dir, progress_callback=spin_cb)

    spin_proc.kill.assert_called_once()
    assert not any("Scanning disc structure" in op for op in spin_ops)

    # 2. Genuine disc scan (read_bytes grew > 1 MB) continues cleanly
    scan_dir = tmp_path / "scan"
    scan_dir.mkdir(parents=True, exist_ok=True)
    (scan_dir / "title_00.mkv").write_bytes(b"ok")

    scan_proc = AsyncMock()
    scan_proc.pid = 99997
    scan_proc.returncode = None
    scan_proc.kill = MagicMock()

    async def scan_wait():
        scan_proc.returncode = 0
        return 0

    scan_proc.wait = scan_wait
    scan_proc.stdout.readline = AsyncMock(
        side_effect=[
            asyncio.TimeoutError(),
            b'PRGC:5028,0,"Saving to MKV file"\n',
            b'Saving to title_00.mkv\n',
            b'',
        ]
    )

    scan_ops: list[str] = []

    def scan_cb(pct, op, eta, speed_mb=None, speed_mult=None):
        scan_ops.append(op)

    scan_exists, scan_open = make_io_patches(99997, "rchar: 12600000\nwchar: 1024\nread_bytes: 12582912\n")
    with patch("asyncio.create_subprocess_exec", return_value=scan_proc), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch.object(Path, "exists", autospec=True, side_effect=scan_exists), \
         patch("builtins.open", side_effect=scan_open):
        saved = await ripper.rip_disc("/dev/sr2", scan_dir, progress_callback=scan_cb)

    assert [p.name for p in saved] == ["title_00.mkv"]
    scan_proc.kill.assert_not_called()
    assert any("Scanning disc structure (12 MB read)" in op for op in scan_ops)


@pytest.mark.asyncio
async def test_ripper_passes_noscan_and_sdf_stop_env(tmp_path):
    ripper = MakeMKVRipper(sdf_stop="TEST-DRIVE_REV1_SERIAL001")

    info_proc = AsyncMock()
    info_proc.communicate = AsyncMock(return_value=(b'CINFO:2,0,"TEST_DISC"\nTCOUNT:0\n', b""))

    rip_proc = AsyncMock()
    rip_proc.stdout.readline.side_effect = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b'',
    ]
    rip_proc.wait = AsyncMock(return_value=0)
    rip_proc.returncode = 0
    (tmp_path / "title_00.mkv").write_bytes(b"mkv")

    calls = []

    async def fake_exec(*args, **kwargs):
        calls.append((list(args), kwargs.get("env", {})))
        return info_proc if "info" in args else rip_proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
        await ripper.get_disc_info("/dev/sr6")
        await ripper.rip_disc("/dev/sr7", tmp_path)

    assert len(calls) == 2
    assert "--noscan" in calls[0][0] and "info" in calls[0][0]
    assert "--noscan" in calls[1][0] and "mkv" in calls[1][0]
    assert calls[0][1].get("SDF_STOP") == "TEST-DRIVE_REV1_SERIAL001"
    assert calls[1][1].get("SDF_STOP") == "TEST-DRIVE_REV1_SERIAL001"


@pytest.mark.asyncio
async def test_ripper_aborts_open_phase_when_stdout_trickles_past_max_duration(tmp_path):
    # 1. Non-scrambled open stall exceeds MAX_DISC_OPEN_DURATION despite continuous MSG/PRGC stdout
    ripper = MakeMKVRipper()
    ripper.MAX_DISC_OPEN_DURATION = 300.0

    trickle_lines = [
        b'PRGC:3102,0,"Processing title sets"\n',
        b'MSG:3007,0,0,"Using direct disc access mode","Using direct disc access mode"\n',
        b'MSG:4004,0,2,"The source file is corrupt or invalid"\n',
    ]
    t_norm = [1000.0]

    async def norm_readline():
        line = trickle_lines.pop(0)
        if not trickle_lines:
            t_norm[0] = 1305.0
        else:
            t_norm[0] += 50.0
        return line

    proc_normal = AsyncMock()
    proc_normal.pid = 88881
    proc_normal.returncode = None
    proc_normal.kill = MagicMock(side_effect=lambda: setattr(proc_normal, "returncode", -9))
    proc_normal.wait = AsyncMock(return_value=-9)
    proc_normal.stdout.readline = norm_readline

    with patch("asyncio.create_subprocess_exec", return_value=proc_normal), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("backend.core.ripper.MakeMKVRipper.check_scrambled_errors", return_value=False), \
         patch("time.monotonic", side_effect=lambda: t_norm[0]):
        with pytest.raises(RuntimeError, match="Opening disc exceeded 300s at 0.0%"):
            await ripper.rip_disc("/dev/sr5", tmp_path / "open_normal")
    proc_normal.kill.assert_called_once()

    # 2. Scrambled-sector error during slow open phase raises Hardware CSS Error on MAX_DISC_OPEN_DURATION
    css_lines = [
        b'PRGC:3102,0,"Processing title sets"\n',
        b'MSG:2003,0,1,"Read of scrambled sector without authentication"\n',
        b'MSG:4004,0,2,"The source file is corrupt or invalid"\n',
    ]
    t_css = [2000.0]

    async def css_readline():
        line = css_lines.pop(0)
        if not css_lines:
            t_css[0] = 2305.0
        else:
            t_css[0] += 50.0
        return line

    proc_css = AsyncMock()
    proc_css.pid = 88882
    proc_css.returncode = None
    proc_css.kill = MagicMock(side_effect=lambda: setattr(proc_css, "returncode", -9))
    proc_css.wait = AsyncMock(return_value=-9)
    proc_css.stdout.readline = css_readline

    with patch("asyncio.create_subprocess_exec", return_value=proc_css), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("backend.core.ripper.MakeMKVRipper.check_scrambled_errors", return_value=False), \
         patch("time.monotonic", side_effect=lambda: t_css[0]):
        with pytest.raises(RuntimeError, match="Hardware CSS Error"):
            await ripper.rip_disc("/dev/sr5", tmp_path / "open_css")
    proc_css.kill.assert_called_once()


def test_apply_registration_key_persists_and_preserves_sdf_stop(tmp_path):
    fake_home = tmp_path / "home"
    fake_cfg = tmp_path / "config"
    ripper = MakeMKVRipper()

    reg_proc = MagicMock(returncode=0, stdout="ok")
    with patch("backend.core.ripper.Path.home", return_value=fake_home), \
         patch("backend.core.ripper.os.getuid", return_value=1000), \
         patch("backend.core.ripper.subprocess.run", return_value=reg_proc) as mock_run:
        ok = ripper.apply_registration_key("M-TEST-KEY-123", config_dir=fake_cfg, sdf_stop="DRIVE_A_1.0_SER1")

    assert ok is True
    assert ripper.sdf_stop == "DRIVE_A_1.0_SER1"
    mock_run.assert_called_once()
    conf = (fake_cfg / ".MakeMKV" / "settings.conf").read_text(encoding="utf-8")
    assert 'app_Key = "M-TEST-KEY-123"' in conf
    assert 'sdf_Stop = "DRIVE_A_1.0_SER1"' in conf

    # Updating key alone with sdf_stop=None must preserve existing sdf_Stop
    with patch("backend.core.ripper.Path.home", return_value=fake_home), \
         patch("backend.core.ripper.os.getuid", return_value=1000), \
         patch("backend.core.ripper.subprocess.run", return_value=reg_proc):
        assert ripper.apply_registration_key("M-TEST-KEY-456", config_dir=fake_cfg, sdf_stop=None) is True
    conf2 = (fake_cfg / ".MakeMKV" / "settings.conf").read_text(encoding="utf-8")
    assert 'app_Key = "M-TEST-KEY-456"' in conf2
    assert 'sdf_Stop = "DRIVE_A_1.0_SER1"' in conf2

    # Updating sdf_stop alone with empty key must preserve app_Key and skip makemkvcon reg
    with patch("backend.core.ripper.Path.home", return_value=fake_home), \
         patch("backend.core.ripper.os.getuid", return_value=1000), \
         patch("backend.core.ripper.subprocess.run") as mock_run_none:
        assert ripper.apply_registration_key("", config_dir=fake_cfg, sdf_stop="DRIVE_B_2.0_SER2") is True
    mock_run_none.assert_not_called()
    conf3 = (fake_cfg / ".MakeMKV" / "settings.conf").read_text(encoding="utf-8")
    assert 'app_Key = "M-TEST-KEY-456"' in conf3
    assert 'sdf_Stop = "DRIVE_B_2.0_SER2"' in conf3
    assert ripper.sdf_stop == "DRIVE_B_2.0_SER2"


@pytest.mark.asyncio
async def test_ripper_cancel_raises_rip_cancelled_error_even_with_partial_files(tmp_path):
    from backend.core.ripper import RipCancelledError

    ripper = MakeMKVRipper()
    (tmp_path / "Star_Trek_Into_Darkness_t00.mkv").write_bytes(b"partial-truncated-mkv")

    mock_proc = AsyncMock()
    mock_proc.stdout.readline.side_effect = [
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to Star_Trek_Into_Darkness_t00.mkv\n',
        b'',
    ]
    mock_proc.terminate = MagicMock()
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=-15)
    mock_proc.returncode = -15

    with patch("asyncio.create_subprocess_exec", return_value=mock_proc), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
        with pytest.raises(RipCancelledError, match="cancelled"):
            await ripper.rip_disc("/dev/sr8", tmp_path)


@pytest.mark.asyncio
async def test_ripper_cancel_without_active_process_sets_cancelled_flag():
    ripper = MakeMKVRipper()
    assert ripper.is_cancelled("/dev/sr6") is False
    await ripper.cancel("/dev/sr6")
    assert ripper.is_cancelled("/dev/sr6") is True
    ripper.clear_cancelled("/dev/sr6")
    assert ripper.is_cancelled("/dev/sr6") is False


@pytest.mark.asyncio
async def test_ripper_heavy_open_stage_gets_extended_timeout_and_substage_label(tmp_path):
    import asyncio
    import io

    ripper = MakeMKVRipper()
    assert ripper.HEAVY_DISC_OPEN_TIMEOUT == 240.0
    assert ripper.HEAVY_MAX_DISC_OPEN_DURATION == 600.0

    # Part 1: At 350s elapsed during 'Analyzing seamless segments', read_bytes growth continues (does not hit 300s cap)
    ok_dir = tmp_path / "heavy_ok"
    ok_dir.mkdir(parents=True, exist_ok=True)
    (ok_dir / "title_00.mkv").write_bytes(b"ok")

    proc_ok = AsyncMock()
    proc_ok.pid = 77701
    proc_ok.returncode = None
    proc_ok.kill = MagicMock()

    async def wait_ok():
        proc_ok.returncode = 0
        return 0

    proc_ok.wait = wait_ok
    t_clock = [1000.0]
    read_events = [
        b'PRGC:3102,0,"Analyzing seamless segments"\n',
        asyncio.TimeoutError(),
        b'PRGC:5028,0,"Saving to MKV file"\n',
        b'Saving to title_00.mkv\n',
        b'',
    ]
    recorded_wait_timeouts: list[float] = []
    real_wait_for = asyncio.wait_for

    async def fake_wait_for(coro, timeout=None):
        recorded_wait_timeouts.append(timeout)
        return await real_wait_for(coro, timeout=timeout)

    async def ok_readline():
        item = read_events.pop(0)
        if isinstance(item, Exception):
            t_clock[0] = 1350.0  # Past 300s default cap, within 600s heavy cap
            raise item
        return item

    proc_ok.stdout.readline = ok_readline
    orig_exists = Path.exists
    orig_open = open
    ops_ok: list[str] = []

    def fake_exists(p):
        if str(p) == f"/proc/{proc_ok.pid}/io":
            return True
        return orig_exists(p)

    def fake_open(file, *args, **kwargs):
        if str(file) == f"/proc/{proc_ok.pid}/io":
            return io.StringIO("rchar: 2000000\nwchar: 4096\nread_bytes: 52428800\nwrite_bytes: 0\n")
        return orig_open(file, *args, **kwargs)

    with patch("asyncio.create_subprocess_exec", return_value=proc_ok), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("asyncio.wait_for", side_effect=fake_wait_for), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("time.monotonic", side_effect=lambda: t_clock[0]), \
         patch.object(Path, "exists", autospec=True, side_effect=fake_exists), \
         patch("builtins.open", side_effect=fake_open):
        saved = await ripper.rip_disc(
            "/dev/sr0",
            ok_dir,
            progress_callback=lambda pct, op, eta, *_rest: ops_ok.append(op),
        )

    assert [p.name for p in saved] == ["title_00.mkv"]
    proc_ok.kill.assert_not_called()
    assert 240.0 in recorded_wait_timeouts
    assert any("Analyzing seamless segments (50 MB read)" in op for op in ops_ok)

    # Part 2: Past 600s hard cap even with 'Analyzing seamless segments', aborts cleanly
    fail_dir = tmp_path / "heavy_timeout"
    fail_dir.mkdir(parents=True, exist_ok=True)
    proc_fail = AsyncMock()
    proc_fail.pid = 77702
    proc_fail.returncode = None
    proc_fail.kill = MagicMock(side_effect=lambda: setattr(proc_fail, "returncode", -9))
    proc_fail.wait = AsyncMock(return_value=-9)
    t_fail = [2000.0]
    fail_events = [
        b'PRGC:3102,0,"Analyzing seamless segments"\n',
        asyncio.TimeoutError(),
    ]

    async def fail_readline():
        item = fail_events.pop(0)
        if isinstance(item, Exception):
            t_fail[0] = 2605.0
            raise item
        return item

    proc_fail.stdout.readline = fail_readline
    with patch("asyncio.create_subprocess_exec", return_value=proc_fail), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("backend.core.ripper.MakeMKVRipper.check_scrambled_errors", return_value=False), \
         patch("time.monotonic", side_effect=lambda: t_fail[0]):
        with pytest.raises(RuntimeError, match="Opening disc exceeded 600s at 0.0%"):
            await ripper.rip_disc("/dev/sr0", fail_dir)
    proc_fail.kill.assert_called_once()


@pytest.mark.asyncio
async def test_ripper_decrypting_stage_tracks_state_io_while_opening_disc_still_aborts(tmp_path):
    import asyncio
    import io

    ripper = MakeMKVRipper()
    dec_dir = tmp_path / "decrypt"
    dec_dir.mkdir(parents=True, exist_ok=True)
    (dec_dir / "title_00.mkv").write_bytes(b"ok")

    proc_dec = AsyncMock()
    proc_dec.pid = 77703
    proc_dec.returncode = None
    proc_dec.kill = MagicMock()

    async def wait_dec():
        proc_dec.returncode = 0
        return 0

    proc_dec.wait = wait_dec
    proc_dec.stdout.readline = AsyncMock(
        side_effect=[
            b'PRGC:3100,0,"Decrypting data"\n',
            asyncio.TimeoutError(),
            b'PRGC:5028,0,"Saving to MKV file"\n',
            b'Saving to title_00.mkv\n',
            b'',
        ]
    )

    io_reads = iter([
        "rchar: 6000000\nwchar: 100000\nread_bytes: 0\nwrite_bytes: 1024\n",   # Initial PRGC seed
        "rchar: 6000000\nwchar: 100000\nread_bytes: 0\nwrite_bytes: 132096\n", # +128 KB write_bytes at timeout
    ])
    orig_exists = Path.exists
    orig_open = open
    ops_dec: list[str] = []

    def fake_exists(p):
        if str(p) == f"/proc/{proc_dec.pid}/io":
            return True
        return orig_exists(p)

    def fake_open(file, *args, **kwargs):
        if str(file) == f"/proc/{proc_dec.pid}/io":
            return io.StringIO(next(io_reads))
        return orig_open(file, *args, **kwargs)

    with patch("asyncio.create_subprocess_exec", return_value=proc_dec), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch.object(Path, "exists", autospec=True, side_effect=fake_exists), \
         patch("builtins.open", side_effect=fake_open):
        saved = await ripper.rip_disc(
            "/dev/sr1",
            dec_dir,
            progress_callback=lambda pct, op, eta, *_rest: ops_dec.append(op),
        )

    assert [p.name for p in saved] == ["title_00.mkv"]
    proc_dec.kill.assert_not_called()
    assert any("Decrypting data (active)" in op for op in ops_dec)

    # Non-heavy 'Opening disc' does NOT excuse read_bytes==0 even if write_bytes grows
    spin_dir = tmp_path / "open_nonheavy"
    spin_dir.mkdir(parents=True, exist_ok=True)
    proc_open = AsyncMock()
    proc_open.pid = 77704
    proc_open.returncode = None
    proc_open.kill = MagicMock(side_effect=lambda: setattr(proc_open, "returncode", -9))
    proc_open.wait = AsyncMock(return_value=-9)
    proc_open.stdout.readline = AsyncMock(side_effect=asyncio.TimeoutError())

    def fake_open_exists(p):
        if str(p) == f"/proc/{proc_open.pid}/io":
            return True
        return orig_exists(p)

    def fake_open_io(file, *args, **kwargs):
        if str(file) == f"/proc/{proc_open.pid}/io":
            return io.StringIO("rchar: 6000000\nwchar: 200000\nread_bytes: 0\nwrite_bytes: 262144\n")
        return orig_open(file, *args, **kwargs)

    with patch("asyncio.create_subprocess_exec", return_value=proc_open), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"), \
         patch("backend.core.ripper.MakeMKVRipper.check_scrambled_errors", return_value=False), \
         patch.object(Path, "exists", autospec=True, side_effect=fake_open_exists), \
         patch("builtins.open", side_effect=fake_open_io):
        with pytest.raises(RuntimeError, match="MakeMKV stalled"):
            await ripper.rip_disc("/dev/sr1", spin_dir)
    proc_open.kill.assert_called_once()


@pytest.mark.asyncio
async def test_ripper_selective_title_spec_and_disc_info_enrichment(tmp_path):
    ripper = MakeMKVRipper()

    info_stdout = (
        b'CINFO:2,0,"REGULAR_SHOW"\n'
        b'TINFO:2,2,0,"Episode 2"\n'
        b'TINFO:2,8,0,"3"\n'
        b'TINFO:2,9,0,"0:11:21"\n'
        b'TINFO:2,10,0,"350 MB"\n'
    )
    info_proc = AsyncMock()
    info_proc.communicate = AsyncMock(return_value=(info_stdout, b""))

    rip_proc = AsyncMock()
    rip_proc.pid = 77710
    rip_proc.returncode = None
    rip_proc.stdout.readline = AsyncMock(
        side_effect=[
            b'TCOUNT:17\n',
            b'PRGC:5028,0,"Saving to MKV file"\n',
            b'Saving to title_t03.mkv\n',
            b'',
        ]
    )

    async def wait_ok():
        rip_proc.returncode = 0
        return 0

    rip_proc.wait = wait_ok
    out_dir = tmp_path / "sel"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "title_t03.mkv").write_bytes(b"ok")

    cmds: list[list[str]] = []

    async def fake_exec(*args, **_kwargs):
        cmds.append(list(args))
        return info_proc if "info" in args else rip_proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec), \
         patch("asyncio.sleep", AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
        info = await ripper.get_disc_info("/dev/sr7", min_length_seconds=300)
        saved = await ripper.rip_disc("/dev/sr7", out_dir, min_length_seconds=300, title_spec="3")

    assert "--minlength=300" in cmds[0]
    assert info["titles"][0]["index"] == 2
    assert info["titles"][0]["duration_seconds"] == 681
    assert info["titles"][0]["chapters"] == 3
    assert "3" in cmds[1] and "all" not in cmds[1]
    assert [p.name for p in saved] == ["title_t03.mkv"]


@pytest.mark.asyncio
async def test_ripper_kills_subprocess_if_initial_progress_callback_raises(tmp_path):
    ripper = MakeMKVRipper()
    mock_proc = MagicMock()
    mock_proc.pid = 88811
    mock_proc.returncode = None
    mock_proc.stdout = AsyncMock()
    mock_proc.kill = MagicMock()

    async def wait_after_kill():
        mock_proc.returncode = -9
        return -9

    mock_proc.wait = AsyncMock(side_effect=wait_after_kill)

    def bad_callback(_pct, _op, _eta):
        raise RuntimeError("boom in progress callback")

    with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=mock_proc)), \
         patch("asyncio.sleep", new=AsyncMock()), \
         patch("backend.core.ripper.MakeMKVRipper._resolve_binary", return_value="makemkvcon"):
        with pytest.raises(RuntimeError, match="boom in progress callback"):
            await ripper.rip_disc("/dev/sr5", tmp_path, progress_callback=bad_callback)

    mock_proc.kill.assert_called_once()
    mock_proc.wait.assert_awaited_once()
    assert "/dev/sr5" not in ripper._active_processes




