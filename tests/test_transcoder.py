import asyncio
import pytest
import json
from unittest.mock import patch, AsyncMock
from backend.core.transcoder import HandBrakeTranscoder

@pytest.mark.asyncio
async def test_scan_dvd_titles():
    transcoder = HandBrakeTranscoder()
    
    sample_json = {
        "TitleList": [
            {
                "Index": 1,
                "Name": "Star Trek TNG S1E1",
                "Duration": {"Hours": 1, "Minutes": 31, "Seconds": 13}
            },
            {
                "Index": 2,
                "Name": "Short Promo",
                "Duration": {"Hours": 0, "Minutes": 1, "Seconds": 10}
            }
        ]
    }
    
    mock_stdout = f"Opening drive...\nJSON Title Set:\n{json.dumps(sample_json)}\nDone.".encode("utf-8")
    
    with patch("asyncio.create_subprocess_exec") as mock_exec:
        mock_proc = AsyncMock()
        mock_proc.communicate.return_value = (mock_stdout, b"")
        mock_proc.returncode = 0
        mock_exec.return_value = mock_proc
        
        # Minimum duration 120s should filter out the 70s promo and keep the 5473s title
        titles = await transcoder.scan_dvd_titles("/dev/sr2", min_duration_sec=120)
        assert len(titles) == 1
        assert titles[0]["index"] == 1
        assert titles[0]["duration_seconds"] == 5473


@pytest.mark.asyncio
async def test_rip_dvd_titles(tmp_path):
    transcoder = HandBrakeTranscoder()
    titles = [{"index": 1, "duration_seconds": 3600, "name": "Title 1"}]

    with patch.object(transcoder, "scan_dvd_titles", return_value=titles):
        with patch("asyncio.create_subprocess_exec") as mock_exec:
            mock_proc = AsyncMock()
            mock_proc.stdout.readline.side_effect = [
                b"Encoding: task 1 of 1, 50.0 % (120.0 fps, avg 115.0 fps, ETA 00h01m30s)\n",
                b""
            ]
            mock_proc.wait = AsyncMock(return_value=0)
            mock_proc.returncode = 0
            mock_exec.return_value = mock_proc

            out_dir = tmp_path / "raw"
            out_file = out_dir / "title_01.mkv"
            out_dir.mkdir(parents=True, exist_ok=True)
            # Create a mock file > 10MB so it's recognized as successfully ripped
            out_file.write_bytes(b"0" * (11 * 1024 * 1024))

            ripped = await transcoder.rip_dvd_titles("/dev/sr2", out_dir, min_duration_sec=120)
            assert len(ripped) == 1
            assert ripped[0] == out_file
            assert mock_exec.called
            # Ensure preset and audio passthrough were passed
            call_args = mock_exec.call_args[0]
            assert "--preset" in call_args
            assert "--aencoder" in call_args
            assert "copy" in call_args
            assert "--audio-copy-mask" in call_args
            assert "--audio-fallback" in call_args


@pytest.mark.asyncio
async def test_rip_dvd_titles_numa_pinning(tmp_path):
    mock_nodes = [
        {"node_id": 0, "cpulist": "0,2,4,6", "pool_spec": "+,-"},
        {"node_id": 1, "cpulist": "1,3,5,7", "pool_spec": "-,+"},
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=mock_nodes):
        with patch("shutil.which", return_value="/usr/bin/taskset"):
            tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=2)
            titles = [{"index": 1, "duration_seconds": 3600, "name": "Title 1"}]

            with patch.object(tx, "scan_dvd_titles", return_value=titles):
                with patch("asyncio.create_subprocess_exec") as mock_exec:
                    mock_proc = AsyncMock()
                    mock_proc.stdout.readline.side_effect = [
                        b"Encoding: task 1 of 1, 50.0 % (120.0 fps, avg 115.0 fps, ETA 00h01m30s)\n",
                        b""
                    ]
                    mock_proc.wait = AsyncMock(return_value=0)
                    mock_proc.returncode = 0
                    mock_exec.return_value = mock_proc

                    out_dir = tmp_path / "raw"
                    out_file = out_dir / "title_01.mkv"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out_file.write_bytes(b"0" * (11 * 1024 * 1024))

                    ripped = await tx.rip_dvd_titles("/dev/sr2", out_dir, min_duration_sec=120)
                    assert len(ripped) == 1
                    assert ripped[0] == out_file
                    assert mock_exec.called
                    call_args = mock_exec.call_args[0]
                    assert call_args[0] == "taskset"
                    assert call_args[1] == "-c"
                    assert call_args[2] == "0,2,4,6"
                    assert "--encopts" in call_args
                    enc_idx = call_args.index("--encopts")
                    assert "pools=+,-" in call_args[enc_idx + 1]
                    assert tx._cpu_slot_queue.qsize() == 2


def test_audio_passthrough_build_command(tmp_path):
    transcoder_default = HandBrakeTranscoder()
    cmd_default = transcoder_default.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv")
    assert "--aencoder" in cmd_default
    idx = cmd_default.index("--aencoder")
    assert cmd_default[idx + 1] == "copy"
    assert "--audio-copy-mask" in cmd_default
    assert "--audio-fallback" in cmd_default

    assert "--audio-lang-list" in cmd_default
    lang_idx = cmd_default.index("--audio-lang-list")
    assert cmd_default[lang_idx + 1] == "eng,und,any"
    assert "--first-audio" in cmd_default

    cmd_commentary = transcoder_default.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv", include_commentary=True)
    assert "--audio-lang-list" in cmd_commentary
    assert "--all-audio" in cmd_commentary

    transcoder_disabled = HandBrakeTranscoder(audio_passthrough=False)
    cmd_disabled = transcoder_disabled.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv")
    assert "--aencoder" not in cmd_disabled
    assert "--audio-copy-mask" not in cmd_disabled


def test_detelecine_and_encoder_tune(tmp_path):
    # Default builds command with --detelecine
    tx = HandBrakeTranscoder(encoder_type="cpu")
    cmd = tx.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv")
    assert "--detelecine" in cmd
    assert "--comb-detect" in cmd
    assert "--decomb" in cmd
    assert "--encoder-tune" not in cmd

    # CPU encoder with animated series hint
    cmd_anim = tx.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv", series_hint="Futurama")
    assert "--encoder-tune" in cmd_anim
    tune_idx = cmd_anim.index("--encoder-tune")
    assert cmd_anim[tune_idx + 1] == "animation"
    assert "--detelecine" not in cmd_anim
    assert "--comb-detect=permissive" in cmd_anim
    assert "--bwdif" in cmd_anim
    assert "--decomb" not in cmd_anim

    # CPU encoder with live-action series hint (Parks and Recreation)
    cmd_live = tx.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv", series_hint="Parks and Recreation")
    assert "--encoder-tune" not in cmd_live
    assert "--detelecine" in cmd_live
    assert "--comb-detect" in cmd_live
    assert "--decomb" in cmd_live

    # NVENC encoder ignores --encoder-tune
    tx_nvenc = HandBrakeTranscoder(encoder_type="nvenc")
    cmd_nvenc = tx_nvenc.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv", series_hint="Futurama")
    assert "--detelecine" not in cmd_nvenc
    assert "--encoder-tune" not in cmd_nvenc


def test_detect_numa_nodes():
    from backend.core.transcoder import detect_numa_nodes
    with patch("glob.glob", return_value=["/sys/devices/system/node/node0", "/sys/devices/system/node/node1"]):
        with patch("os.path.exists", return_value=True):
            def mock_open_file(path, *args, **kwargs):
                from unittest.mock import mock_open
                if "node0" in path:
                    return mock_open(read_data="0,2,4,6,8,10,12,14\n")()
                return mock_open(read_data="1,3,5,7,9,11,13,15\n")()

            with patch("builtins.open", side_effect=mock_open_file):
                nodes = detect_numa_nodes()
                assert len(nodes) == 2
                assert nodes[0]["node_id"] == 0
                assert nodes[0]["cpulist"] == "0,2,4,6,8,10,12,14"
                assert nodes[1]["node_id"] == 1
                assert nodes[1]["cpulist"] == "1,3,5,7,9,11,13,15"


def test_numa_build_command_pools(tmp_path):
    tx = HandBrakeTranscoder(encoder_type="cpu")
    slot = {"node_id": 0, "cpulist": "0,2,4", "pool_spec": "+,-"}
    cmd = tx.build_command(tmp_path / "in.mkv", tmp_path / "out.mkv", slot=slot)
    assert "--encopts" in cmd
    idx = cmd.index("--encopts")
    assert "pools=+,-" in cmd[idx + 1]


@pytest.mark.asyncio
async def test_transcode_track_numa_pinning(tmp_path):
    mock_nodes = [
        {"node_id": 0, "cpulist": "0,2,4,6", "pool_spec": "+,-"},
        {"node_id": 1, "cpulist": "1,3,5,7", "pool_spec": "-,+"},
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=mock_nodes):
        with patch("shutil.which", return_value="/usr/bin/taskset"):
            tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=2)
            assert tx._cpu_slot_queue.qsize() == 2

            in_file = tmp_path / "in.mkv"
            out_file = tmp_path / "out.mkv"
            in_file.touch()
            out_file.touch()

            on_start_called_with = []
            def mock_on_start(slot=None):
                on_start_called_with.append(slot)

            with patch("asyncio.create_subprocess_exec") as mock_exec:
                mock_proc = AsyncMock()
                mock_proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 100.0 % (120.0 fps, avg 115.0 fps, ETA 00h00m00s)\n",
                    b""
                ]
                mock_proc.wait = AsyncMock(return_value=0)
                mock_proc.returncode = 0
                mock_exec.return_value = mock_proc

                await tx.transcode_track(
                    in_file,
                    out_file,
                    preset="H.265 MKV 1080p30",
                    on_start=mock_on_start
                )

                assert mock_exec.called
                call_args = mock_exec.call_args[0]
                # taskset -c <cpulist> HandBrakeCLI ...
                assert call_args[0] == "taskset"
                assert call_args[1] == "-c"
                assert call_args[2] == "0,2,4,6"
                assert "--encopts" in call_args
                enc_idx = call_args.index("--encopts")
                assert "pools=+,-" in call_args[enc_idx + 1]

                # on_start received the slot
                assert len(on_start_called_with) == 1
                assert on_start_called_with[0]["node_id"] == 0

                # Slot was returned to queue
                assert tx._cpu_slot_queue.qsize() == 2


def test_remote_cpu_slot_creation():
    mock_nodes = [
        {"node_id": 0, "cpulist": "0,2,4,6"},
        {"node_id": 1, "cpulist": "1,3,5,7"},
    ]
    remote_nodes = [
        {
            "host": "192.0.2.22",
            "user": "worker",
            "name": "192.0.2.22 (Worker A)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "encopts": "asm=avx512",
            "enabled": True,
        },
        {
            "host": "192.0.2.21",
            "user": "worker",
            "name": "192.0.2.21 (Worker B)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "encopts": None,
            "enabled": True,
        },
        {
            "host": "192.0.2.20",
            "user": "worker",
            "name": "192.0.2.20 (Worker C)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "encopts": None,
            "enabled": True,
        },
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=mock_nodes):
        with patch("shutil.which", return_value="/usr/bin/taskset"):
            tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=5, remote_nodes=remote_nodes)
            assert len(tx._cpu_slots) == 5
            assert tx._cpu_slots[0]["remote"] is False
            assert tx._cpu_slots[0]["node_id"] == 0
            assert tx._cpu_slots[1]["remote"] is False
            assert tx._cpu_slots[1]["node_id"] == 1
            assert tx._cpu_slots[2]["remote"] is True
            assert tx._cpu_slots[2]["host"] == "192.0.2.22"
            assert tx._cpu_slots[2]["encopts"] == "asm=avx512"
            assert tx._cpu_slots[3]["remote"] is True
            assert tx._cpu_slots[3]["host"] == "192.0.2.21"
            assert tx._cpu_slots[3]["encopts"] is None
            assert tx._cpu_slots[4]["remote"] is True
            assert tx._cpu_slots[4]["host"] == "192.0.2.20"
            assert tx._cpu_slots[4]["encopts"] is None

            # Dynamically update remote nodes and verify queue rebuilds cleanly
            tx.set_cpu_concurrency(3)
            tx.set_remote_nodes([remote_nodes[1]])
            assert len(tx._cpu_slots) == 3
            assert tx._cpu_slot_queue.qsize() == 3
            assert tx._cpu_slots[2]["host"] == "192.0.2.21"


@pytest.mark.asyncio
async def test_remote_transcode_success_and_cleanup(tmp_path):
    remote_nodes = [
        {
            "host": "192.0.2.22",
            "user": "worker",
            "name": "192.0.2.22 (Worker A)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "encopts": "asm=avx512",
            "enabled": True,
        }
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=2, remote_nodes=remote_nodes)
        # Drain local slot 0 so next acquisition gets remote slot 1
        local_slot = await tx._cpu_slot_queue.get()
        assert local_slot["remote"] is False

        in_file = tmp_path / "in.mkv"
        out_file = tmp_path / "out.mkv"
        in_file.write_bytes(b"raw")

        calls = []

        async def fake_exec(*args, **kwargs):
            calls.append(args)
            proc = AsyncMock()
            proc.returncode = 0
            if args[0] == "scp" and str(args[-1]).endswith(".mkv.part"):
                # Simulate scp writing the encoded file to .mkv.part
                from pathlib import Path
                Path(args[-1]).write_bytes(b"encoded-hevc")
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "scp":
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "ssh" and "sudo docker exec -i" in args[-1]:
                proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 50.0 % (90.0 fps, avg 90.0 fps, ETA 00h01m00s)\n",
                    b"Encoding: task 1 of 1, 100.0 % (95.0 fps, avg 92.0 fps, ETA 00h00m00s)\n",
                    b"",
                ]
                proc.wait = AsyncMock(return_value=0)
            else:
                proc.communicate = AsyncMock(return_value=(b"", b""))
                proc.wait = AsyncMock(return_value=0)
            return proc

        progress_updates = []
        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            res = await tx.transcode_track(
                in_file,
                out_file,
                preset="H.265 MKV 1080p30",
                progress_callback=lambda pct, fps, eta: progress_updates.append((pct, fps, eta)),
            )

        assert res == out_file
        assert out_file.read_bytes() == b"encoded-hevc"
        assert len(progress_updates) == 2
        assert progress_updates[-1][0] == 100.0
        # Verify scp in (with keepalives), ssh docker exec with asm=avx512, scp out, and remote cleanup all ran
        assert calls[0][0] == "scp" and "ServerAliveInterval=15" in calls[0]
        assert calls[1][0] == "ssh" and "--encopts asm=avx512" in calls[1][-1]
        assert calls[2][0] == "scp" and "ServerAliveInterval=15" in calls[2]
        assert calls[3][0] == "ssh" and "pkill -f" in calls[3][-1]

        tx._cpu_slot_queue.put_nowait(local_slot)


@pytest.mark.asyncio
async def test_remote_transcode_fallback_to_local_on_failure(tmp_path):
    remote_nodes = [
        {
            "host": "192.0.2.22",
            "user": "worker",
            "name": "192.0.2.22 (Worker A)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "encopts": "asm=avx512",
            "enabled": True,
        }
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=2, remote_nodes=remote_nodes)
        local_slot = await tx._cpu_slot_queue.get()

        in_file = tmp_path / "in.mkv"
        out_file = tmp_path / "out.mkv"
        in_file.write_bytes(b"raw")

        async def fake_exec(*args, **kwargs):
            proc = AsyncMock()
            if args[0] == "scp":
                proc.returncode = 255
                proc.communicate = AsyncMock(return_value=(b"Connection timed out", b""))
            elif args[0] == "ssh":
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
                proc.wait = AsyncMock(return_value=0)
            else:
                # Local HandBrakeCLI fallback
                out_file.write_bytes(b"local-hevc")
                proc.returncode = 0
                proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 100.0 % (40.0 fps, avg 40.0 fps, ETA 00h00m00s)\n",
                    b"",
                ]
                proc.wait = AsyncMock(return_value=0)
            return proc

        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            res = await tx.transcode_track(in_file, out_file, preset="H.265 MKV 1080p30")

        assert res == out_file
        assert out_file.read_bytes() == b"local-hevc"
        assert tx._is_remote_host_in_cooldown("192.0.2.22") is True
        tx._cpu_slot_queue.put_nowait(local_slot)


@pytest.mark.asyncio
async def test_remote_worker_cooldown_skips_dead_node_and_hands_off_cleanly(tmp_path):
    """When one remote worker fails, it enters cooldown, a track fails over to another healthy node, and subsequent tracks skip the dead node."""
    remote_nodes = [
        {
            "host": "192.0.2.20",
            "user": "worker",
            "name": "192.0.2.20 (Worker C)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "enabled": True,
        },
        {
            "host": "192.0.2.22",
            "user": "worker",
            "name": "192.0.2.22 (Worker A)",
            "slots": 1,
            "work_dir": "/tmp/agrm-worker",
            "container": "agrm-handbrake-worker",
            "enabled": True,
        },
    ]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=3,
            remote_nodes=remote_nodes,
            remote_failure_cooldown_sec=60.0,
        )
        # Hold the single local slot so remote workers handle incoming tracks
        local_slot = await tx._cpu_slot_queue.get()

        in1 = tmp_path / "in1.mkv"
        out1 = tmp_path / "out1.mkv"
        in2 = tmp_path / "in2.mkv"
        out2 = tmp_path / "out2.mkv"
        in1.write_bytes(b"raw1")
        in2.write_bytes(b"raw2")

        attempted_hosts: list[str] = []

        async def fake_exec(*args, **kwargs):
            proc = AsyncMock()
            cmd_str = " ".join(str(a) for a in args)
            if "192.0.2.20" in cmd_str:
                if args[0] == "scp":
                    attempted_hosts.append("192.0.2.20")
                proc.returncode = 255
                proc.communicate = AsyncMock(return_value=(b"Connection timed out", b""))
                proc.wait = AsyncMock(return_value=255)
            elif args[0] == "scp" and str(args[-1]).endswith(".mkv.part"):
                from pathlib import Path
                Path(args[-1]).write_bytes(b"remote22-hevc")
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "scp":
                if "192.0.2.22" in cmd_str:
                    attempted_hosts.append("192.0.2.22")
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "ssh" and "sudo docker exec -i" in cmd_str:
                proc.returncode = 0
                proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 100.0 % (80.0 fps, avg 80.0 fps, ETA 00h00m00s)\n",
                    b"",
                ]
                proc.wait = AsyncMock(return_value=0)
            else:
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
                proc.wait = AsyncMock(return_value=0)
            return proc

        start_events: list[dict] = []

        async def track_on_start(slot):
            if slot:
                start_events.append(slot)

        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            res1 = await tx.transcode_track(in1, out1, preset="H.265 MKV 1080p30", on_start=track_on_start)
            res2 = await tx.transcode_track(in2, out2, preset="H.265 MKV 1080p30", on_start=track_on_start)

        assert res1 == out1 and out1.read_bytes() == b"remote22-hevc"
        assert res2 == out2 and out2.read_bytes() == b"remote22-hevc"
        # .20 failed once on in1, handed off to .22, and was skipped completely for in2
        assert attempted_hosts == ["192.0.2.20", "192.0.2.22", "192.0.2.22"]
        assert start_events[1].get("fallback_from", {}).get("host") == "192.0.2.20"
        assert start_events[1].get("host") == "192.0.2.22"
        tx._cpu_slot_queue.put_nowait(local_slot)


def test_select_salvage_titles_skips_saved_and_play_all(tmp_path):
    scanned = [
        {"index": i + 1, "duration_seconds": 1360 + i, "name": f"Title {i+1}", "no_dvdnav": False}
        for i in range(8)
    ] + [
        {"index": 9, "duration_seconds": 10880, "name": "Title 9", "no_dvdnav": False}
    ]
    makemkv_titles = {i: scanned[i]["duration_seconds"] for i in range(9)}
    saved = [
        tmp_path / f"GRAVITY_t{i:02d}.mkv" for i in (0, 1, 3, 4, 5, 7)
    ]

    targets = HandBrakeTranscoder.select_salvage_titles(scanned, saved, makemkv_titles=makemkv_titles)
    assert [t["index"] for t in targets] == [3, 7]
    assert [t["output_name"] for t in targets] == ["salvaged_t02.mkv", "salvaged_t06.mkv"]


@pytest.mark.asyncio
async def test_salvage_failed_dvd_titles_applies_quality_profile(tmp_path):
    from pathlib import Path
    from backend.core.quality_profiles import PROFILES

    dvd_anim = PROFILES["dvd_animation"]
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="nvenc", max_cpu_transcodes=1, max_gpu_transcodes=1)
        scanned = [
            {"index": 1, "duration_seconds": 1350, "name": "Title 1", "no_dvdnav": False},
            {"index": 2, "duration_seconds": 1360, "name": "Title 2", "no_dvdnav": True},
        ]
        saved_file = tmp_path / "GF_t00.mkv"
        saved_file.write_bytes(b"ok0")

        captured_cmds = []

        async def fake_exec(*args, **kwargs):
            captured_cmds.append(list(args))
            out_path = Path(args[args.index("-o") + 1])
            out_path.write_bytes(b"x" * (12 * 1024 * 1024))
            proc = AsyncMock()
            proc.returncode = 0
            proc.stdout.readline.side_effect = [
                b"Encoding: task 1 of 1, 100.0 % (50.0 fps, avg 50.0 fps, ETA 00h00m00s)\n",
                b"",
            ]
            proc.wait = AsyncMock(return_value=0)
            return proc

        with patch.object(tx, "scan_dvd_titles", AsyncMock(return_value=scanned)):
            with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
                salvaged = await tx.salvage_failed_dvd_titles(
                    device="/dev/sr8",
                    output_dir=tmp_path,
                    saved_files=[saved_file],
                    makemkv_titles={0: 1350, 1: 1360},
                    preset=dvd_anim.preset,
                    quality=dvd_anim.quality,
                    series_hint="Gravity Falls",
                    profile=dvd_anim,
                )

        assert [p.name for p in salvaged] == ["salvaged_t01.mkv"]
        assert len(captured_cmds) == 1
        cmd = captured_cmds[0]
        assert "--no-dvdnav" in cmd
        assert "-t" in cmd and cmd[cmd.index("-t") + 1] == "2"
        assert "--encoder" in cmd and cmd[cmd.index("--encoder") + 1] == "x265"
        assert "--encoder-tune" in cmd and cmd[cmd.index("--encoder-tune") + 1] == "animation"
        assert "--comb-detect=permissive" in cmd
        assert "--bwdif" in cmd
        assert "--decomb" not in cmd
        assert "--quality" in cmd and cmd[cmd.index("--quality") + 1] == str(dvd_anim.quality)


def test_select_salvage_titles_handles_shifted_hb_index_offset(tmp_path):
    # Extra menu/dummy title at HB#1 shifts MakeMKV t00..t06 -> HB#2..HB#8
    scanned = [
        {"index": 1, "duration_seconds": 600, "name": "Menu/Dummy", "no_dvdnav": True},
        {"index": 2, "duration_seconds": 8500, "name": "Play All", "no_dvdnav": True},
        {"index": 3, "duration_seconds": 1324, "name": "S02E15", "no_dvdnav": True},
        {"index": 4, "duration_seconds": 1324, "name": "S02E16", "no_dvdnav": True},
        {"index": 5, "duration_seconds": 1324, "name": "S02E17", "no_dvdnav": True},
        {"index": 6, "duration_seconds": 1384, "name": "S02E18", "no_dvdnav": True},
        {"index": 7, "duration_seconds": 1324, "name": "S02E19", "no_dvdnav": True},
        {"index": 8, "duration_seconds": 2639, "name": "S02E20", "no_dvdnav": True},
    ]
    makemkv_titles = {0: 8500, 1: 1324, 2: 1324, 3: 1324, 4: 1384, 5: 1324, 6: 2639}
    saved = [
        tmp_path / "D4_t02.mkv",
        tmp_path / "E4_t03.mkv",
        tmp_path / "F4_t04.mkv",
        tmp_path / "G4_t05.mkv",
        tmp_path / "H4_t06.mkv",
    ]
    targets = HandBrakeTranscoder.select_salvage_titles(scanned, saved, makemkv_titles=makemkv_titles)
    assert [t["index"] for t in targets] == [1, 3] or [t["index"] for t in targets] == [3]
    assert any(t["index"] == 3 and t["output_name"] == "salvaged_t01.mkv" for t in targets)


@pytest.mark.asyncio
async def test_bluray_scan_and_salvage_skips_no_dvdnav(tmp_path):
    from backend.core.quality_profiles import PROFILES
    bd_anim = PROFILES["bluray_animation"]
    tx = HandBrakeTranscoder(encoder_type="nvenc", max_gpu_transcodes=1)

    scan_json = b'JSON Title Set: {"TitleList": [{"Index": 1, "Duration": {"Hours": 0, "Minutes": 22, "Seconds": 30}, "Name": "Ep\n1"}, {"Index": 2, "Duration": {"Hours": 0, "Minutes": 22, "Seconds": 40}, "Name": "Ep 2"}]}\n'
    captured_cmds = []

    async def fake_exec(*args, **kwargs):
        cmd = list(args)
        captured_cmds.append(cmd)
        proc = AsyncMock()
        if "--json" in cmd:
            proc.returncode = 0
            proc.communicate = AsyncMock(return_value=(scan_json, b""))
        else:
            out_path = cmd[cmd.index("-o") + 1]
            from pathlib import Path
            Path(out_path).write_bytes(b"X" * (11 * 1024 * 1024))
            proc.returncode = 0
            proc.stdout.readline.side_effect = [
                b"Encoding: task 1 of 1, 100.0 % (140.0 fps, avg 140.0 fps, ETA 00h00m00s)\n",
                b"",
            ]
            proc.wait = AsyncMock(return_value=0)
        return proc

    saved_file = tmp_path / "GF_t00.mkv"
    saved_file.write_bytes(b"M" * (12 * 1024 * 1024))

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
        salvaged = await tx.salvage_failed_dvd_titles(
            device="/dev/sr6",
            output_dir=tmp_path,
            saved_files=[saved_file],
            makemkv_titles={0: 1350, 1: 1360, 2: 1365},
            preset=bd_anim.preset,
            quality=bd_anim.quality,
            series_hint="Gravity Falls",
            profile=bd_anim,
            disc_type="BD",
        )

    assert [p.name for p in salvaged] == ["salvaged_t01.mkv"]
    # Exactly 1 scan command and 1 rip command — no --no-dvdnav and no secondary dvdnav scan
    assert len(captured_cmds) == 2
    assert all("--no-dvdnav" not in c for c in captured_cmds)
    assert "--encoder" in captured_cmds[1] and captured_cmds[1][captured_cmds[1].index("--encoder") + 1] == bd_anim.encoder


@pytest.mark.asyncio
async def test_bluray_rip_title_failure_does_not_retry_no_dvdnav(tmp_path):
    from backend.core.quality_profiles import PROFILES
    bd_anim = PROFILES["bluray_animation"]
    tx = HandBrakeTranscoder(encoder_type="nvenc", max_gpu_transcodes=1)

    captured_cmds = []

    async def fake_exec(*args, **kwargs):
        cmd = list(args)
        captured_cmds.append(cmd)
        proc = AsyncMock()
        proc.returncode = 2
        proc.stdout.readline.side_effect = [b""]
        proc.wait = AsyncMock(return_value=2)
        return proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
        res = await tx.rip_dvd_titles(
            device="/dev/sr7",
            output_dir=tmp_path,
            preset=bd_anim.preset,
            profile=bd_anim,
            target_titles=[{"index": 3, "duration_seconds": 1350, "output_name": "salvaged_t02.mkv"}],
            ignore_title_errors=True,
            disc_type="BD",
        )

    assert res == []
    assert len(captured_cmds) == 1
    assert "--no-dvdnav" not in captured_cmds[0]


def test_select_salvage_titles_preserves_double_length_finale_skips_marathon(tmp_path):
    scanned = [
        {"index": i + 1, "duration_seconds": 1324, "name": f"Ep {i+1}"}
        for i in range(19)
    ] + [
        {"index": 20, "duration_seconds": 2638, "name": "Weirdmageddon 3 Finale"},
        {"index": 21, "duration_seconds": 1325, "name": "Special Feature"},
        {"index": 30, "duration_seconds": 29661, "name": "Play All Marathon"},
    ]
    targets = HandBrakeTranscoder.select_salvage_titles(scanned, saved_files=[], makemkv_titles={})
    target_indices = {t["index"] for t in targets}
    assert 20 in target_indices
    assert 30 not in target_indices


@pytest.mark.asyncio
async def test_handbrake_stream_ignores_subtitle_scan_task_1_of_2():
    tx = HandBrakeTranscoder()
    progress_updates: list[tuple[float, float, int]] = []

    def on_progress(pct: float, fps: float, eta_sec: int):
        progress_updates.append((pct, fps, eta_sec))

    lines = [
        b"[11:17:52] Starting Task: Subtitle Scan\n",
        b"Encoding: task 1 of 2, 100.00 % (0.00 fps, avg 0.00 fps, ETA 00h00m00s)\n",
        b"Encoding: task 1 of 2, 100.00 % (0.00 fps, avg 0.00 fps, ETA 00h00m00s)\n",
        b"[11:17:55] Starting Task: Encoding Pass\n",
        b"Encoding: task 2 of 2, 4.50 % (36.20 fps, avg 35.10 fps, ETA 00h25m10s)\n",
        b"Encoding: task 2 of 2, 50.00 % (58.00 fps, avg 55.00 fps, ETA 00h12m00s)\n",
        b"",
    ]

    proc = AsyncMock()
    proc.returncode = 0
    proc.stdout.read = AsyncMock(return_value=None)
    proc.stdout.readline = AsyncMock(side_effect=lines)
    proc.wait = AsyncMock(return_value=0)

    with patch("asyncio.create_subprocess_exec", return_value=proc):
        rc = await tx._run_handbrake_stream(["HandBrakeCLI"], "test_sub_scan", progress_callback=on_progress)

    assert rc == 0
    assert all(pct != 100.0 for pct, _, _ in progress_updates)
    assert [(pct, fps) for pct, fps, _ in progress_updates] == [
        (4.5, 36.2),
        (50.0, 58.0),
    ]


@pytest.mark.asyncio
async def test_set_remote_nodes_noop_and_live_update_do_not_double_slots():
    worker1 = {"host": "192.0.2.10", "user": "worker", "name": "Worker 1", "slots": 1, "enabled": True}
    worker2 = {"host": "192.0.2.11", "user": "worker", "name": "Worker 2", "slots": 1, "enabled": True}
    worker3 = {"host": "192.0.2.12", "user": "worker", "name": "Worker 3", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=3, remote_nodes=[worker1, worker2])
        assert tx._cpu_slot_queue.qsize() == 3

        in_flight = [await tx._acquire_cpu_slot() for _ in range(3)]
        assert tx._cpu_slot_queue.qsize() == 0

        # No-op remote node update (e.g. saving unrelated setting) must not inject extra slots
        tx.set_remote_nodes([dict(worker1), dict(worker2)])
        assert tx._cpu_slot_queue.qsize() == 0

        # Real remote node change while all 3 slots are in-flight must also keep queue empty
        tx.set_remote_nodes([dict(worker1), dict(worker3)])
        assert tx._cpu_slot_queue.qsize() == 0

        # Releasing the 3 stale slots replaces them with exactly 3 current-generation slots
        for slot in in_flight:
            tx._release_cpu_slot(slot)

        assert tx._cpu_slot_queue.qsize() == 3
        queued_hosts = {s.get("host") for s in list(tx._cpu_slot_queue._queue) if s.get("remote")}
        assert queued_hosts == {"192.0.2.10", "192.0.2.12"}


@pytest.mark.asyncio
async def test_set_cpu_concurrency_shrink_and_grow_while_busy():
    worker1 = {"host": "192.0.2.10", "user": "worker", "name": "Worker 1", "slots": 1, "enabled": True}
    worker2 = {"host": "192.0.2.11", "user": "worker", "name": "Worker 2", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=3, remote_nodes=[worker1, worker2])
        in_flight = [await tx._acquire_cpu_slot() for _ in range(3)]
        assert tx._cpu_slot_queue.qsize() == 0

        # Shrink 3 -> 2 while all 3 are busy
        tx.set_cpu_concurrency(2)
        assert tx._cpu_slot_queue.qsize() == 0

        # First released slot is dropped (still 2 in-flight == limit 2)
        tx._release_cpu_slot(in_flight[0])
        assert tx._cpu_slot_queue.qsize() == 0

        # Remaining 2 released slots bring total queued up to 2
        tx._release_cpu_slot(in_flight[1])
        tx._release_cpu_slot(in_flight[2])
        assert tx._cpu_slot_queue.qsize() == 2

        # Grow 2 -> 3 adds exactly 1 new slot
        tx.set_cpu_concurrency(3)
        assert tx._cpu_slot_queue.qsize() == 3


@pytest.mark.asyncio
async def test_local_cpu_disabled_mid_encode_does_not_double_book_remote_worker():
    worker1 = {"host": "192.0.2.10", "user": "worker", "name": "Worker 1", "slots": 1, "enabled": True}
    worker2 = {"host": "192.0.2.11", "user": "worker", "name": "Worker 2", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=3, remote_nodes=[worker1, worker2])
        # Acquire all 3 slots (local + worker1 + worker2)
        in_flight = [await tx._acquire_cpu_slot() for _ in range(3)]
        assert tx._cpu_slot_queue.qsize() == 0

        # Turn controller CPU off and shrink concurrency to 2 while worker1 & worker2 are still busy
        tx.set_local_cpu_enabled(False)
        tx.set_cpu_concurrency(2)
        assert len(tx._cpu_slots) == 2
        assert all(s["remote"] is True for s in tx._cpu_slots)
        assert tx._cpu_slot_queue.qsize() == 0

        # Controller finishes: still 2 remote encodes in-flight -> queue must remain empty
        local_slot = next(s for s in in_flight if not s["remote"])
        remote_slots = [s for s in in_flight if s["remote"]]
        tx._release_cpu_slot(local_slot)
        assert tx._cpu_slot_queue.qsize() == 0

        # Worker 1 finishes while Worker 2 is still busy -> replacement slot must pick Worker 1, NOT Worker 2
        tx._release_cpu_slot(remote_slots[0])
        assert tx._cpu_slot_queue.qsize() == 1
        queued = await tx._acquire_cpu_slot()
        assert queued["host"] == remote_slots[0]["host"]

        tx._release_cpu_slot(remote_slots[1])
        tx._release_cpu_slot(queued)
        assert tx._cpu_slot_queue.qsize() == 2


@pytest.mark.asyncio
async def test_local_cpu_disabled_skips_local_fallback_on_remote_failure(tmp_path):
    worker1 = {
        "host": "192.0.2.20",
        "user": "worker",
        "name": "Worker C",
        "slots": 1,
        "work_dir": "/tmp/agrm-worker",
        "container": "agrm-handbrake-worker",
        "enabled": True,
    }
    worker2 = {
        "host": "192.0.2.22",
        "user": "worker",
        "name": "Worker A",
        "slots": 1,
        "work_dir": "/tmp/agrm-worker",
        "container": "agrm-handbrake-worker",
        "enabled": True,
    }

    in_file = tmp_path / "in.mkv"
    out_file = tmp_path / "out.mkv"
    in_file.write_bytes(b"raw")

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        # 1. Failover to remaining healthy remote worker without touching local CPU
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            remote_nodes=[worker1, worker2],
            local_cpu_enabled=False,
        )

        local_called = False

        async def fake_local(*args, **kwargs):
            nonlocal local_called
            local_called = True
            return out_file

        async def fake_exec(*args, **kwargs):
            from pathlib import Path
            proc = AsyncMock()
            cmd_str = " ".join(str(a) for a in args)
            if "192.0.2.20" in cmd_str:
                proc.returncode = 255
                proc.communicate = AsyncMock(return_value=(b"Connection refused", b""))
                proc.wait = AsyncMock(return_value=255)
            elif args[0] == "scp" and str(args[-1]).endswith(".mkv.part"):
                Path(args[-1]).write_bytes(b"remote22-hevc")
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "ssh" and "sudo docker exec -i" in cmd_str:
                proc.returncode = 0
                proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 100.0 % (80.0 fps, avg 80.0 fps, ETA 00h00m00s)\n",
                    b"",
                ]
                proc.wait = AsyncMock(return_value=0)
            else:
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
                proc.wait = AsyncMock(return_value=0)
            return proc

        with patch.object(tx, "_transcode_local", side_effect=fake_local), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            res = await tx.transcode_track(in_file, out_file, preset="H.265 MKV 1080p30")

        assert res == out_file
        assert out_file.read_bytes() == b"remote22-hevc"
        assert local_called is False

        # 2. If all enabled remote workers fail while controller CPU is disabled, raise instead of running locally
        tx_single = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker1],
            local_cpu_enabled=False,
        )
        local_called_single = False

        async def fake_local_single(*args, **kwargs):
            nonlocal local_called_single
            local_called_single = True
            return out_file

        async def fake_exec_all_fail(*args, **kwargs):
            proc = AsyncMock()
            proc.returncode = 255
            proc.communicate = AsyncMock(return_value=(b"Connection refused", b""))
            proc.wait = AsyncMock(return_value=255)
            return proc

        with patch.object(tx_single, "_transcode_local", side_effect=fake_local_single), \
             patch("asyncio.create_subprocess_exec", side_effect=fake_exec_all_fail):
            with pytest.raises(RuntimeError, match="local controller CPU is disabled"):
                await tx_single.transcode_track(in_file, out_file, preset="H.265 MKV 1080p30")

        assert local_called_single is False
        assert tx_single._cpu_slot_queue.qsize() == 1


@pytest.mark.asyncio
async def test_remote_failover_prioritizes_retry_and_invokes_on_requeue(tmp_path):
    worker1 = {
        "host": "192.0.2.20",
        "user": "worker",
        "name": "Worker 20",
        "slots": 1,
        "work_dir": "/tmp/agrm-worker",
        "container": "agrm-handbrake-worker",
        "enabled": True,
    }
    worker2 = {
        "host": "192.0.2.22",
        "user": "worker",
        "name": "Worker 22",
        "slots": 1,
        "work_dir": "/tmp/agrm-worker",
        "container": "agrm-handbrake-worker",
        "enabled": True,
    }

    in_file = tmp_path / "retry.mkv"
    out_file = tmp_path / "retry_out.mkv"
    in_file.write_bytes(b"raw")

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            remote_nodes=[worker1, worker2],
            local_cpu_enabled=False,
        )

        # Hold worker2 busy while allowing the failing track to claim worker1
        first = await tx._acquire_cpu_slot()
        second = await tx._acquire_cpu_slot()
        slot_w1 = first if first["host"] == "192.0.2.20" else second
        slot_w2 = second if first["host"] == "192.0.2.20" else first
        tx._release_cpu_slot(slot_w1)

        # Queue 2 normal waiters behind the active slots (they must wait since only worker1 is freed for the retry task first)
        normal_order: list[str] = []

        async def normal_waiter(label: str):
            s = await tx._acquire_cpu_slot()
            normal_order.append(f"{label}:{s['host']}")
            tx._release_cpu_slot(s)

        events: list[str] = []
        requeued_gate = asyncio.Event()

        async def fake_on_start(slot):
            events.append(f"start:{slot.get('host')}")

        async def fake_on_requeue(failed_slot, reason):
            events.append(f"requeue:{failed_slot.get('host')}:{reason}")
            requeued_gate.set()

        async def fake_transcode_remote(input_file, output_file, preset, slot, **kwargs):
            if slot["host"] == "192.0.2.20":
                raise RuntimeError("segfault 139")
            events.append(f"complete:{slot['host']}")
            output_file.write_bytes(b"ok")
            return output_file

        with patch.object(tx, "_transcode_remote", side_effect=fake_transcode_remote):
            retry_task = asyncio.create_task(
                tx.transcode_track(
                    in_file,
                    out_file,
                    preset="H.265 MKV 1080p30",
                    on_start=fake_on_start,
                    on_requeue=fake_on_requeue,
                )
            )
            await requeued_gate.wait()

            # Spawn 2 normal waiters behind the requeued track
            w1 = asyncio.create_task(normal_waiter("n1"))
            w2 = asyncio.create_task(normal_waiter("n2"))
            await asyncio.sleep(0)

            assert len(tx._priority_cpu_waiters) == 1
            assert len(tx._normal_cpu_waiters) == 2

            # Free worker2: priority failover retry must win worker2 before either normal waiter
            tx._release_cpu_slot(slot_w2)
            res = await retry_task
            await asyncio.gather(w1, w2)

        assert res == out_file
        assert out_file.read_bytes() == b"ok"
        assert events == [
            "start:192.0.2.20",
            "requeue:192.0.2.20:segfault 139",
            "start:192.0.2.22",
            "complete:192.0.2.22",
        ]
        assert len(normal_order) == 2


@pytest.mark.asyncio
async def test_normal_waiter_receives_recovered_worker_while_priority_waiter_excludes_it():
    worker1 = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}
    worker2 = {"host": "192.0.2.22", "user": "worker", "name": "Worker 22", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            remote_nodes=[worker1, worker2],
            local_cpu_enabled=False,
        )
        s1 = await tx._acquire_cpu_slot()
        s2 = await tx._acquire_cpu_slot()
        slot_w1 = s1 if s1["host"] == "192.0.2.20" else s2
        slot_w2 = s2 if s1["host"] == "192.0.2.20" else s1

        prio_task = asyncio.create_task(
            tx._acquire_cpu_slot(exclude_hosts={"192.0.2.20"}, priority=True)
        )
        normal_task = asyncio.create_task(tx._acquire_cpu_slot())
        await asyncio.sleep(0)

        # Releasing non-cooled-down worker1 should go straight to normal_task while prio_task still waits for worker2
        tx._release_cpu_slot(slot_w1)
        normal_slot = await asyncio.wait_for(normal_task, timeout=1.0)
        assert normal_slot["host"] == "192.0.2.20"
        assert not prio_task.done()

        # Releasing worker2 unblocks prio_task
        tx._release_cpu_slot(slot_w2)
        prio_slot = await asyncio.wait_for(prio_task, timeout=1.0)
        assert prio_slot["host"] == "192.0.2.22"

        tx._release_cpu_slot(normal_slot)
        tx._release_cpu_slot(prio_slot)
        assert tx._cpu_slot_queue.qsize() == 2


@pytest.mark.asyncio
async def test_waiter_cancellation_releases_raced_slot_without_leaking():
    worker1 = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker1],
            local_cpu_enabled=False,
        )
        held = await tx._acquire_cpu_slot()
        waiter = asyncio.create_task(tx._acquire_cpu_slot())
        await asyncio.sleep(0)

        # Simulate a race where the waiter's future resolves right before the task is cancelled
        tx._release_cpu_slot(held)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter

        assert tx._cpu_slot_queue.qsize() == 1
        assert len(tx._in_flight_cpu_slots) == 0
        assert len(tx._normal_cpu_waiters) == 0


def test_build_command_cpu_threads_and_encopts(tmp_path):
    in_file = tmp_path / "in.mkv"
    out_file = tmp_path / "out.mkv"

    # 1. Local NUMA slot with thread cap + extra encopts
    with patch(
        "backend.core.transcoder.detect_numa_nodes",
        return_value=[
            {"node_id": 0, "cpulist": "0-7"},
            {"node_id": 1, "cpulist": "8-15"},
        ],
    ), patch("shutil.which", return_value="/usr/bin/taskset"):
        tx_numa = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            local_cpu_threads=6,
            local_cpu_encopts="no-sao=1",
        )
        slot0 = tx_numa._create_slot(0)
        cmd_numa = tx_numa.build_command(in_file, out_file, preset="H.265 MKV 1080p30", slot=slot0)
        encopts_idx = cmd_numa.index("--encopts")
        assert cmd_numa[encopts_idx + 1] == "no-sao=1:pools=6,-"

    # 2. Local non-NUMA with thread cap
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx_flat = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            local_cpu_threads=4,
        )
        cmd_flat = tx_flat.build_command(in_file, out_file, preset="H.265 MKV 1080p30")
        assert cmd_flat[cmd_flat.index("--encopts") + 1] == "pools=4"

        # 3. Remote x265_threads merges with encopts without duplicating explicit pools=
        cmd_remote = tx_flat.build_command(
            in_file,
            out_file,
            preset="H.265 MKV 1080p30",
            encopts="asm=avx512",
            x265_threads=4,
            binary_override="HandBrakeCLI",
        )
        assert cmd_remote[cmd_remote.index("--encopts") + 1] == "asm=avx512:pools=4"

        cmd_explicit_pools = tx_flat.build_command(
            in_file,
            out_file,
            preset="H.265 MKV 1080p30",
            encopts="asm=avx512:pools=3",
            x265_threads=4,
            binary_override="HandBrakeCLI",
        )
        assert cmd_explicit_pools[cmd_explicit_pools.index("--encopts") + 1] == "asm=avx512:pools=3"


@pytest.mark.asyncio
async def test_remote_nice_level_and_apply_cpu_limit(tmp_path):
    in_file = tmp_path / "in.mkv"
    out_file = tmp_path / "out.mkv"
    in_file.write_bytes(b"raw")

    worker = {
        "host": "192.0.2.20",
        "user": "worker",
        "name": "Worker 20",
        "slots": 1,
        "work_dir": "/tmp/agrm-worker",
        "container": "agrm-handbrake-worker",
        "enabled": True,
        "cpu_limit": 4.5,
        "x265_threads": 4,
        "nice_level": 10,
    }

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker],
            local_cpu_enabled=False,
        )

        # Verify apply_remote_cpu_limit runs docker update --cpus 4.5 and 0 for unlimited
        recorded_cmds: list[tuple] = []

        async def fake_subproc(*args, **kwargs):
            recorded_cmds.append(args)
            proc = AsyncMock()
            cmd_str = " ".join(str(a) for a in args)
            if "docker update --cpus" in cmd_str:
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"agrm-handbrake-worker\n", b""))
            elif args[0] == "scp" and str(args[-1]).endswith(".mkv.part"):
                tmp_path.joinpath("out.mkv.part").write_bytes(b"encoded")
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
            elif args[0] == "ssh" and "sudo docker exec -i" in cmd_str:
                proc.returncode = 0
                proc.stdout.readline.side_effect = [
                    b"Encoding: task 1 of 1, 100.0 % (40.0 fps, avg 40.0 fps, ETA 00h00m00s)\n",
                    b"",
                ]
                proc.wait = AsyncMock(return_value=0)
            else:
                proc.returncode = 0
                proc.communicate = AsyncMock(return_value=(b"", b""))
                proc.wait = AsyncMock(return_value=0)
            return proc

        with patch("asyncio.create_subprocess_exec", side_effect=fake_subproc):
            res = await tx.transcode_track(in_file, out_file, preset="H.265 MKV 1080p30")
            assert res == out_file

            ok, msg = await tx.apply_remote_cpu_limit({"host": "192.0.2.20", "user": "worker", "cpu_limit": None})
            assert ok is True
            assert "to 0" in msg

        docker_update_cmds = [" ".join(map(str, c)) for c in recorded_cmds if "docker update --cpus" in " ".join(map(str, c))]
        assert any("--cpus 4.5 agrm-handbrake-worker" in c for c in docker_update_cmds)
        assert any("--cpus 0 agrm-handbrake-worker" in c for c in docker_update_cmds)

        hb_ssh_cmds = [" ".join(map(str, c)) for c in recorded_cmds if "sudo docker exec -i" in " ".join(map(str, c))]
        assert len(hb_ssh_cmds) == 1
        assert "nice -n 10 HandBrakeCLI" in hb_ssh_cmds[0]
        assert "pools=4" in hb_ssh_cmds[0]


@pytest.mark.asyncio
async def test_thermal_guard_dynamic_cpu_stepping_and_emergency_fallback():
    w1 = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}
    w2 = {"host": "192.0.2.22", "user": "worker", "name": "Worker 22", "slots": 1, "enabled": True}

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=3,
            remote_nodes=[w1, w2],
            local_cpu_enabled=True,
            thermal_guard_enabled=True,
            thermal_pause_c=85,
            thermal_resume_c=75,
        )

        # 1. Remote 8-core worker steps down smoothly (8 -> 7 -> 6) without pausing
        paused1, resumed1 = tx.update_node_temperatures(
            {"192.0.2.20": 86, "192.0.2.22": 60},
            cores_by_node={"192.0.2.20": 8, "192.0.2.22": 16},
            active_encodes_by_node={"192.0.2.20": 1, "192.0.2.22": 1},
        )
        assert paused1 == []
        assert resumed1 == []
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.0
        assert tx._pending_thermal_cpu_updates["192.0.2.20"] == 7.0

        paused2, _ = tx.update_node_temperatures(
            {"192.0.2.20": 86},
            cores_by_node={"192.0.2.20": 8},
            active_encodes_by_node={"192.0.2.20": 1},
        )
        assert paused2 == []
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 6.0

        # Deadband 78°C holds 6.0 steady
        tx._pending_thermal_cpu_updates.clear()
        tx.update_node_temperatures({"192.0.2.20": 78}, active_encodes_by_node={"192.0.2.20": 1})
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 6.0
        assert tx._pending_thermal_cpu_updates == {}

        # Cooling to <= 75°C while encoding steps up gently (6.0 -> 6.5)
        tx.update_node_temperatures({"192.0.2.20": 75}, active_encodes_by_node={"192.0.2.20": 1})
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 6.5

        # Cooling to <= 75°C when idle restores baseline (None)
        tx.update_node_temperatures({"192.0.2.20": 74}, active_encodes_by_node={"192.0.2.20": 0})
        assert "192.0.2.20" not in tx.get_thermal_cpu_caps()
        assert tx._pending_thermal_cpu_updates["192.0.2.20"] is None

        # 2. Emergency fallback: >= pause_c + 5 (90°C) triggers hard pause + reduces CPU cap
        tx._pending_thermal_cpu_updates.clear()
        em_paused, em_resumed = tx.update_node_temperatures(
            {"192.0.2.20": 90, "192.0.2.22": 60, "controller": 50},
            cores_by_node={"192.0.2.20": 8},
            active_encodes_by_node={"192.0.2.20": 1},
        )
        assert em_paused == ["192.0.2.20"]
        assert em_resumed == []
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.0

        # Acquire skips thermal-paused .20 and picks controller / .22
        held = [await tx._acquire_cpu_slot(), await tx._acquire_cpu_slot()]
        assert all(s.get("host") != "192.0.2.20" for s in held)

        # Waiter blocks while .20 is emergency-paused
        waiter = asyncio.create_task(tx._acquire_cpu_slot())
        await asyncio.sleep(0.02)
        assert not waiter.done()

        # Cooling <= 75°C unpauses .20 while preserving reduced 7.0 CPU cap
        p_res, r_res = tx.update_node_temperatures({"192.0.2.20": 75}, active_encodes_by_node={"192.0.2.20": 1})
        assert p_res == []
        assert r_res == ["192.0.2.20"]
        assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.0
        resumed_slot = await asyncio.wait_for(waiter, timeout=1.0)
        assert resumed_slot["host"] == "192.0.2.20"

        for s in [*held, resumed_slot]:
            tx._release_cpu_slot(s)

        # 3. Reaching >= pause_c (86°C) when already at 1.0 CPU minimum also triggers emergency pause
        tx._thermal_cpu_caps["192.0.2.20"] = 1.0
        p_min, _ = tx.update_node_temperatures({"192.0.2.20": 86}, active_encodes_by_node={"192.0.2.20": 1})
        assert p_min == ["192.0.2.20"]

        # 4. Controller pauses directly at >= 85°C and resumes at <= 75°C
        c_p, _ = tx.update_node_temperatures({"controller": 85})
        assert c_p == ["controller"]
        _, c_r = tx.update_node_temperatures({"controller": 75})
        assert c_r == ["controller"]


@pytest.mark.asyncio
async def test_pause_and_resume_remote_node_encodes():
    worker = {
        "host": "192.0.2.20",
        "user": "worker",
        "name": "Worker 20",
        "container": "agrm-handbrake-worker",
        "slots": 1,
        "enabled": True,
    }
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=1, remote_nodes=[worker])

    recorded_cmds: list[str] = []

    async def fake_subproc(*args, **kwargs):
        recorded_cmds.append(" ".join(str(a) for a in args))
        proc = AsyncMock()
        proc.returncode = 0
        proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_subproc):
        ok_pause, _ = await tx.pause_node_encodes("192.0.2.20")
        ok_resume, _ = await tx.resume_node_encodes("192.0.2.20")

    assert ok_pause is True
    assert ok_resume is True
    assert "sudo docker pause agrm-handbrake-worker || sudo docker exec agrm-handbrake-worker pkill -STOP -x HandBrakeCLI" in recorded_cmds[0]
    assert "sudo docker unpause agrm-handbrake-worker" in recorded_cmds[1]
    assert "pkill -CONT -x HandBrakeCLI" in recorded_cmds[1]


@pytest.mark.asyncio
async def test_pause_and_resume_controller_cpu_only_and_resume_all():
    import signal

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[],
            thermal_guard_enabled=True,
            thermal_pause_c=85,
            thermal_resume_c=75,
        )

    cpu_proc = AsyncMock()
    cpu_proc.pid = 424242
    cpu_proc.returncode = None
    gpu_proc = AsyncMock()
    gpu_proc.pid = 525252
    gpu_proc.returncode = None

    tx._active_processes["/raw/cpu_ep.mkv"] = cpu_proc
    tx._active_local_cpu_procs["/raw/cpu_ep.mkv"] = cpu_proc
    tx._active_processes["/raw/gpu_bd.mkv"] = gpu_proc

    with patch("os.killpg") as mock_killpg:
        ok_pause, _ = await tx.pause_node_encodes("controller")
        assert ok_pause is True
        mock_killpg.assert_called_once_with(424242, signal.SIGSTOP)

    with patch("os.killpg") as mock_killpg:
        ok_resume, _ = await tx.resume_node_encodes("controller")
        assert ok_resume is True
        mock_killpg.assert_called_once_with(424242, signal.SIGCONT)

    assert gpu_proc.send_signal.call_count == 0

    # resume_all_thermal_paused_nodes clears paused nodes AND dynamic CPU caps and restores baseline
    tx._thermal_paused_nodes.update({"controller", "192.0.2.20"})
    tx._thermal_cpu_caps["192.0.2.20"] = 5.0
    with patch.object(tx, "sync_thermal_pauses", new=AsyncMock()) as mock_sync:
        resumed = await tx.resume_all_thermal_paused_nodes()
    assert resumed == ["192.0.2.20", "controller"]
    assert tx.get_thermal_paused_nodes() == set()
    assert tx.get_thermal_cpu_caps() == {}
    assert tx._pending_thermal_cpu_updates["192.0.2.20"] is None
    mock_sync.assert_awaited_once_with([], ["192.0.2.20", "controller"])


@pytest.mark.asyncio
async def test_sync_thermal_pauses_retries_failed_resume():
    worker = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker],
            thermal_guard_enabled=True,
            thermal_pause_c=85,
            thermal_resume_c=75,
        )

    tx._thermal_paused_nodes.add("192.0.2.20")
    paused1, resumed1 = tx.update_node_temperatures({"192.0.2.20": 70}, cores_by_node={"192.0.2.20": 8})
    assert paused1 == []
    assert resumed1 == ["192.0.2.20"]
    assert "192.0.2.20" not in tx.get_thermal_paused_nodes()

    with patch.object(tx, "resume_node_encodes", new=AsyncMock(return_value=(False, "Timed out resuming worker encode on 192.0.2.20"))):
        await tx.sync_thermal_pauses(paused1, resumed1)
    assert "192.0.2.20" in tx.get_thermal_paused_nodes()

    paused2, resumed2 = tx.update_node_temperatures({"192.0.2.20": 70}, cores_by_node={"192.0.2.20": 8})
    assert paused2 == []
    assert resumed2 == ["192.0.2.20"]

    with patch.object(tx, "resume_node_encodes", new=AsyncMock(return_value=(True, "Resumed"))):
        await tx.sync_thermal_pauses(paused2, resumed2)
    assert "192.0.2.20" not in tx.get_thermal_paused_nodes()


@pytest.mark.asyncio
async def test_sync_thermal_pauses_reverts_cpu_cap_on_docker_update_failure():
    worker = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker],
            thermal_guard_enabled=True,
            thermal_pause_c=85,
            thermal_resume_c=75,
        )

    # Failed step-down rolls back from 7.0 to uncapped so the next tick retries 7.0 rather than skipping to 6.0
    tx.update_node_temperatures(
        {"192.0.2.20": 86},
        cores_by_node={"192.0.2.20": 8},
        active_encodes_by_node={"192.0.2.20": 1},
    )
    assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.0
    with patch.object(tx, "apply_remote_cpu_limit", new=AsyncMock(return_value=(False, "Timed out docker update"))):
        await tx.sync_thermal_pauses([], [])
    assert "192.0.2.20" not in tx.get_thermal_cpu_caps()

    tx.update_node_temperatures(
        {"192.0.2.20": 86},
        cores_by_node={"192.0.2.20": 8},
        active_encodes_by_node={"192.0.2.20": 1},
    )
    assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.0

    # Failed baseline restore keeps previous cap (7.5) so the next cool idle tick retries restoring baseline
    tx._pending_thermal_cpu_updates.clear()
    tx._pending_thermal_cpu_prev.clear()
    tx._thermal_cpu_caps["192.0.2.20"] = 7.5
    tx.update_node_temperatures(
        {"192.0.2.20": 70},
        cores_by_node={"192.0.2.20": 8},
        active_encodes_by_node={"192.0.2.20": 0},
    )
    assert "192.0.2.20" not in tx.get_thermal_cpu_caps()
    with patch.object(tx, "apply_remote_cpu_limit", new=AsyncMock(return_value=(False, "Timed out docker update"))):
        await tx.sync_thermal_pauses([], [])
    assert tx.get_thermal_cpu_caps()["192.0.2.20"] == 7.5

    tx.update_node_temperatures(
        {"192.0.2.20": 70},
        cores_by_node={"192.0.2.20": 8},
        active_encodes_by_node={"192.0.2.20": 0},
    )
    with patch.object(tx, "apply_remote_cpu_limit", new=AsyncMock(return_value=(True, "Updated to 0"))) as mock_apply:
        await tx.sync_thermal_pauses([], [])
    assert "192.0.2.20" not in tx.get_thermal_cpu_caps()
    mock_apply.assert_awaited_once()
    assert mock_apply.await_args.args[0]["cpu_limit"] is None


@pytest.mark.asyncio
async def test_remote_docker_ssh_serialized_per_host_and_uses_15s_timeout():
    import inspect

    worker = {"host": "192.0.2.20", "user": "worker", "name": "Worker 20", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            remote_nodes=[worker],
            thermal_guard_enabled=True,
        )

    assert inspect.signature(tx._run_remote_node_ssh).parameters["timeout_sec"].default == 15.0

    in_flight = 0
    max_in_flight = 0
    observed_cmds: list[str] = []

    async def fake_subproc(*args, **kwargs):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        cmd_str = " ".join(str(a) for a in args)
        observed_cmds.append(cmd_str)
        await asyncio.sleep(0.02)
        in_flight -= 1
        proc = AsyncMock()
        proc.returncode = 0
        proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_subproc):
        await asyncio.gather(
            tx.apply_remote_cpu_limit({"host": "192.0.2.20", "user": "worker", "cpu_limit": 4.0}),
            tx.pause_node_encodes("192.0.2.20"),
        )
        assert max_in_flight == 1

        observed_cmds.clear()
        tx._queue_thermal_cpu_update("192.0.2.20", 6.0, 6.0)
        tx._thermal_paused_nodes.add("192.0.2.20")
        await tx.sync_thermal_pauses(["192.0.2.20"], [])

    assert len(observed_cmds) == 2
    assert "docker pause" in observed_cmds[0]
    assert "docker update --cpus 6" in observed_cmds[1]


def test_smart_audio_selection_avoids_commentary_and_preserves_51_mixdown(tmp_path):
    from unittest.mock import MagicMock
    from backend.core.quality_profiles import PROFILES as QUALITY_PROFILES

    tx = HandBrakeTranscoder()
    in_mkv = tmp_path / "The_Legend_of_Zorro.mkv"
    in_mkv.write_bytes(b"\x00" * 128)
    out_mkv = tmp_path / "out.mkv"
    bd_profile = QUALITY_PROFILES["bluray_live_action"]

    # Case 1: Sony Blu-ray commentary-first (Track 1 is 2.0 192k Stereo commentary, Track 2 is TrueHD 5.1)
    zorro_probe = {
        "streams": [
            {
                "index": 1,
                "codec_name": "ac3",
                "channels": 2,
                "channel_layout": "stereo",
                "bit_rate": "192000",
                "tags": {"language": "eng", "title": "Stereo"},
                "disposition": {"default": 1, "comment": 0, "visual_impaired": 0, "descriptions": 0},
            },
            {
                "index": 2,
                "codec_name": "truehd",
                "channels": 6,
                "channel_layout": "5.1(side)",
                "bit_rate": "0",
                "tags": {"language": "eng", "title": "Surround 5.1"},
                "disposition": {"default": 0, "comment": 0, "visual_impaired": 0, "descriptions": 0},
            },
        ]
    }
    with patch("backend.core.transcoder.subprocess.run", return_value=MagicMock(returncode=0, stdout=json.dumps(zorro_probe))):
        cmd = tx.build_command(in_mkv, out_mkv, profile=bd_profile)

    assert cmd[cmd.index("--audio") + 1] == "2"
    assert "--first-audio" not in cmd
    assert cmd[cmd.index("--mixdown") + 1] == "5point1"
    assert cmd[cmd.index("--audio-fallback") + 1] == "ac3"
    assert cmd[cmd.index("--ab") + 1] == "640"

    # Case 2: Commentary flagged via title / disposition even when 5.1 vs 2.0 stereo main movie
    commentary_probe = {
        "streams": [
            {
                "index": 1,
                "codec_name": "ac3",
                "channels": 6,
                "bit_rate": "448000",
                "tags": {"language": "eng", "title": "Director's Commentary"},
                "disposition": {"default": 1, "comment": 1, "visual_impaired": 0, "descriptions": 0},
            },
            {
                "index": 2,
                "codec_name": "ac3",
                "channels": 2,
                "bit_rate": "384000",
                "tags": {"language": "eng", "title": "Stereo"},
                "disposition": {"default": 0, "comment": 0, "visual_impaired": 0, "descriptions": 0},
            },
        ]
    }
    with patch("backend.core.transcoder.subprocess.run", return_value=MagicMock(returncode=0, stdout=json.dumps(commentary_probe))):
        cmd_comm_flag = tx.build_command(in_mkv, out_mkv, profile=QUALITY_PROFILES["dvd_live_action"])

    assert cmd_comm_flag[cmd_comm_flag.index("--audio") + 1] == "2"
    assert cmd_comm_flag[cmd_comm_flag.index("--mixdown") + 1] == "stereo"

    # Case 3: include_commentary=True places main movie track first and commentary second
    with patch("backend.core.transcoder.subprocess.run", return_value=MagicMock(returncode=0, stdout=json.dumps(zorro_probe))):
        cmd_inc = tx.build_command(in_mkv, out_mkv, profile=bd_profile, include_commentary=True)

    assert cmd_inc[cmd_inc.index("--audio") + 1] == "2,1"
    assert cmd_inc[cmd_inc.index("--aencoder") + 1] == "copy,copy"
    assert cmd_inc[cmd_inc.index("--mixdown") + 1] == "5point1,stereo"
    assert cmd_inc[cmd_inc.index("--ab") + 1] == "640,640"

    # Case 4: Mono source gets mono mixdown; unprobed fallback still enforces 5point1
    mono_probe = {
        "streams": [
            {
                "index": 1,
                "codec_name": "pcm_s16le",
                "channels": 1,
                "bit_rate": "768000",
                "tags": {"language": "eng", "title": "Mono"},
                "disposition": {},
            }
        ]
    }
    with patch("backend.core.transcoder.subprocess.run", return_value=MagicMock(returncode=0, stdout=json.dumps(mono_probe))):
        cmd_mono = tx.build_command(in_mkv, out_mkv, profile=bd_profile)
    assert cmd_mono[cmd_mono.index("--mixdown") + 1] == "mono"

    cmd_unprobed = tx.build_command(tmp_path / "does_not_exist.mkv", out_mkv, profile=bd_profile)
    assert cmd_unprobed[cmd_unprobed.index("--first-audio") - 1] == "eng,und,any"
    assert cmd_unprobed[cmd_unprobed.index("--mixdown") + 1] == "5point1"

    # Case 5: Remote worker build_command probes local file via probe_input_file
    with patch("backend.core.transcoder.subprocess.run", return_value=MagicMock(returncode=0, stdout=json.dumps(zorro_probe))):
        cmd_remote = tx.build_command(
            tmp_path / "remote_work" / "container_in.mkv",
            tmp_path / "remote_work" / "container_out.mkv",
            profile=bd_profile,
            probe_input_file=in_mkv,
        )
    assert cmd_remote[cmd_remote.index("--audio") + 1] == "2"
    assert cmd_remote[cmd_remote.index("--mixdown") + 1] == "5point1"


@pytest.mark.asyncio
async def test_salvage_ripper_unlinks_unreadable_na_duration_file(tmp_path):
    tx = HandBrakeTranscoder()
    out_dir = tmp_path / "salvage"
    out_dir.mkdir(parents=True, exist_ok=True)
    target_mkv = out_dir / "salvaged_t04.mkv"

    async def fake_exec(*args, **_kwargs):
        proc = AsyncMock()
        if str(args[0]) == "ffprobe":
            proc.communicate = AsyncMock(return_value=(b"N/A\n", b""))
            proc.returncode = 0
            return proc
        # HandBrake salvage encode leaves a truncated >10MB file with nonzero exit
        target_mkv.write_bytes(b"\x00" * (11 * 1024 * 1024))
        proc.stdout.readline = AsyncMock(side_effect=[b""])
        proc.wait = AsyncMock(return_value=2)
        proc.returncode = 2
        return proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_exec), \
         patch.object(tx, "_resolve_binary", return_value="HandBrakeCLI"):
        saved = await tx.rip_dvd_titles(
            "/dev/sr3",
            out_dir,
            target_titles=[{"index": 4, "duration_seconds": 681, "output_name": "salvaged_t04.mkv", "no_dvdnav": True}],
            ignore_title_errors=True,
        )

    assert saved == []
    assert not target_mkv.exists()


@pytest.mark.asyncio
async def test_scan_dvd_titles_fast_parses_lsdvd_and_handles_timeout():
    tx = HandBrakeTranscoder()
    lsdvd_out = (
        b"Disc Title: REGULAR_SHOW_S1D1\n"
        b"Title: 01, Length: 02:16:03.000 Chapters: 12, Cells: 24, Audio streams: 02, Subpictures: 01\n"
        b"Title: 04, Length: 00:11:21.500 Chapters: 03, Cells: 03, Audio streams: 01, Subpictures: 02\n"
        b"Title: 09, Length: 00:00:45.000 Chapters: 01, Cells: 01, Audio streams: 01, Subpictures: 00\n"
    )
    proc_ok = AsyncMock()
    proc_ok.returncode = 0
    proc_ok.communicate = AsyncMock(return_value=(lsdvd_out, b""))

    with patch("backend.core.salvage_ripper.shutil.which", return_value="/usr/bin/lsdvd"), \
         patch("asyncio.create_subprocess_exec", return_value=proc_ok):
        titles = await tx.scan_dvd_titles_fast("/dev/sr6", min_duration_sec=300)

    assert len(titles) == 2
    assert titles[0] == {
        "index": 1,
        "name": "Title 1",
        "duration_seconds": 8163,
        "chapters": 12,
        "audio_tracks": 2,
        "subtitle_tracks": 1,
        "no_dvdnav": True,
    }
    assert titles[1]["index"] == 4
    assert titles[1]["duration_seconds"] == 681
    assert titles[1]["chapters"] == 3

    # Timeout kills lsdvd cleanly and returns []
    from unittest.mock import MagicMock
    proc_to = AsyncMock()
    proc_to.returncode = None
    proc_to.kill = MagicMock(side_effect=lambda: setattr(proc_to, "returncode", -9))
    proc_to.communicate = AsyncMock(side_effect=asyncio.TimeoutError())

    with patch("backend.core.salvage_ripper.shutil.which", return_value="/usr/bin/lsdvd"), \
         patch("asyncio.create_subprocess_exec", return_value=proc_to):
        titles_to = await tx.scan_dvd_titles_fast("/dev/sr6", min_duration_sec=300)

    assert titles_to == []
    proc_to.kill.assert_called_once()


@pytest.mark.asyncio
async def test_salvage_run_title_encode_aborts_on_css_scrambled_stall(tmp_path):
    from unittest.mock import MagicMock

    tx = HandBrakeTranscoder()
    tx.salvage_ripper.OPEN_POLL_INTERVAL_SECONDS = 0.05
    tx.salvage_ripper.CSS_SCRAMBLED_STALL_SECONDS = 0.04

    out_file = tmp_path / "selected_t04.mkv"
    proc = AsyncMock()
    proc.pid = 77720
    proc.returncode = None
    proc.kill = MagicMock(side_effect=lambda: setattr(proc, "returncode", -9))
    proc.wait = AsyncMock(return_value=-9)

    async def slow_stream(_stdout):
        # Never reaches encoding progress; simulates hung HandBrake opening sectors
        yield "Opening /dev/sr2..."
        await asyncio.sleep(2.0)

    dmesg_calls = [0]

    def fake_dmesg():
        dmesg_calls[0] += 1
        if dmesg_calls[0] == 1:
            return []
        return ["[sr2] tag#800 Add. Sense: Read of scrambled sector without authentication"]

    with patch("asyncio.create_subprocess_exec", return_value=proc), \
         patch("backend.core.transcoder._stream_lines", side_effect=slow_stream), \
         patch.object(tx.salvage_ripper, "_get_dmesg_lines", side_effect=fake_dmesg):
        with pytest.raises(RuntimeError, match="Hardware CSS Error on /dev/sr2"):
            await tx.salvage_ripper._run_title_encode(
                ["HandBrakeCLI", "-i", "/dev/sr2", "-o", str(out_file)],
                out_file,
                idx=0,
                total_titles=1,
                base_progress=0.0,
                title_start_time=1000.0,
                completed_title_times=[],
                progress_callback=None,
                cache_dir="/tmp/dvdcss",
                device="/dev/sr2",
            )
    proc.kill.assert_called_once()


def test_dmesg_scrambled_ring_buffer_timestamp_wraparound():
    tx = HandBrakeTranscoder()
    sr = tx.salvage_ripper

    baseline = [
        "[  100.000000] kernel msg 1",
        "[  101.000000] sr 0:0:26:0: [sr2] tag#10 Add. Sense: Read of scrambled sector without authentication",
        "[  102.000000] kernel msg 2",
    ]
    marker = sr._get_dmesg_marker(baseline)
    assert marker == (102.0, 3)

    # Ring buffer still has length 3 after wrapping, but oldest scrambled entry <= 102.0 must be ignored
    wrapped_no_new_error = [
        "[  101.000000] sr 0:0:26:0: [sr2] tag#10 Add. Sense: Read of scrambled sector without authentication",
        "[  102.000000] kernel msg 2",
        "[  104.500000] harmless msg 3",
    ]
    with patch.object(sr, "_get_dmesg_lines", return_value=wrapped_no_new_error):
        assert sr._check_dmesg_scrambled("/dev/sr2", marker) is False

    # Ring buffer wrapped (length STILL 3), with a new scrambled-sector entry > 102.0
    wrapped_with_new_error = [
        "[  101.000000] kernel msg 1b",
        "[  102.000000] kernel msg 2",
        "[  105.500000] sr 0:0:26:0: [sr2] tag#817 Add. Sense: Read of scrambled sector without authentication",
    ]
    with patch.object(sr, "_get_dmesg_lines", return_value=wrapped_with_new_error):
        assert sr._check_dmesg_scrambled("/dev/sr2", marker) is True


@pytest.mark.asyncio
async def test_salvage_run_title_encode_fast_fails_on_immediate_css_dmesg_error(tmp_path):
    from unittest.mock import MagicMock

    tx = HandBrakeTranscoder()
    tx.salvage_ripper.CSS_SCRAMBLED_STALL_SECONDS = 60.0
    tx.salvage_ripper.OPEN_STALL_TIMEOUT_SECONDS = 180.0

    out_file = tmp_path / "selected_t04.mkv"
    proc = AsyncMock()
    proc.pid = 77721
    proc.returncode = 2
    proc.kill = MagicMock()
    proc.wait = AsyncMock(return_value=2)

    async def fast_fail_stream(_stdout):
        yield "ERROR: dvdnav: Read Error, Error reading from DVD."
        yield "libhb: scan thread found 0 valid title(s)"

    dmesg_calls = [0]

    def fake_dmesg():
        dmesg_calls[0] += 1
        if dmesg_calls[0] == 1:
            return ["[  500.000000] prior log"]
        return [
            "[  500.000000] prior log",
            "[  501.250000] sr 0:0:26:0: [sr2] tag#821 Add. Sense: Read of scrambled sector without authentication",
        ]

    with patch("asyncio.create_subprocess_exec", return_value=proc), \
         patch("backend.core.transcoder._stream_lines", side_effect=fast_fail_stream), \
         patch.object(tx.salvage_ripper, "_get_dmesg_lines", side_effect=fake_dmesg):
        with pytest.raises(RuntimeError, match="Hardware CSS Error on /dev/sr2"):
            await tx.salvage_ripper._run_title_encode(
                ["HandBrakeCLI", "-i", "/dev/sr2", "-o", str(out_file)],
                out_file,
                idx=0,
                total_titles=1,
                base_progress=0.0,
                title_start_time=1000.0,
                completed_title_times=[],
                progress_callback=None,
                cache_dir="/tmp/dvdcss",
                device="/dev/sr2",
            )


@pytest.mark.asyncio
async def test_unlock_dvd_css_terminates_early_on_cinfo_and_runs_for_hba_in_rip_dvd_titles(tmp_path):
    from unittest.mock import MagicMock

    tx = HandBrakeTranscoder()
    sr = tx.salvage_ripper
    sr.CSS_UNLOCK_SETTLE_SECONDS = 0.0

    lines_seq = [
        b'MSG:1005,0,1,"MakeMKV started"\n',
        b'MSG:3007,0,0,"Using direct disc access mode"\n',
        b'CINFO:2,0,"REGULAR_SHOW"\n',
        b'TINFO:0,2,0,"0"\n',
    ]

    async def fake_readline():
        return lines_seq.pop(0) if lines_seq else b""

    proc = AsyncMock()
    proc.returncode = None
    proc.stdout = AsyncMock()
    proc.stdout.readline = AsyncMock(side_effect=fake_readline)
    proc.terminate = MagicMock(side_effect=lambda: setattr(proc, "returncode", -15))
    proc.kill = MagicMock(side_effect=lambda: setattr(proc, "returncode", -9))
    proc.wait = AsyncMock(return_value=-15)

    with patch("backend.core.salvage_ripper.shutil.which", return_value="/usr/bin/makemkvcon"), \
         patch("asyncio.create_subprocess_exec", return_value=proc) as mock_exec:
        unlocked = await sr.unlock_dvd_css("/dev/sr2")

    assert unlocked is True
    assert len(lines_seq) == 1  # Stopped immediately on CINFO without reading TINFO
    assert mock_exec.call_args[0][:5] == ("/usr/bin/makemkvcon", "-r", "--noscan", "info", "dev:/dev/sr2")
    proc.terminate.assert_called_once()
    proc.wait.assert_awaited_once()

    # Also verify MSG:3007 shrinks deadline to CSS_UNLOCK_POST_ACCESS_SECONDS when stream stalls before CINFO
    import time
    sr.CSS_UNLOCK_TIMEOUT_SECONDS = 45.0
    sr.CSS_UNLOCK_POST_ACCESS_SECONDS = 0.05
    post_lines = [b'MSG:3007,0,0,"Using direct disc access mode"\n']

    async def blocking_after_access():
        if post_lines:
            return post_lines.pop(0)
        await asyncio.sleep(5.0)
        return b""

    proc2 = AsyncMock()
    proc2.returncode = None
    proc2.stdout = AsyncMock()
    proc2.stdout.readline = AsyncMock(side_effect=blocking_after_access)
    proc2.terminate = MagicMock(side_effect=lambda: setattr(proc2, "returncode", -15))
    proc2.kill = MagicMock(side_effect=lambda: setattr(proc2, "returncode", -9))
    proc2.wait = AsyncMock(return_value=-15)

    t0 = time.monotonic()
    with patch("backend.core.salvage_ripper.shutil.which", return_value="/usr/bin/makemkvcon"), \
         patch("asyncio.create_subprocess_exec", return_value=proc2):
        unlocked2 = await sr.unlock_dvd_css("/dev/sr5")
    elapsed2 = time.monotonic() - t0

    assert unlocked2 is True
    assert elapsed2 < 1.0
    proc2.terminate.assert_called_once()
    proc2.wait.assert_awaited_once()

    # Now verify rip_dvd_titles runs unlock_dvd_css only for HBA DVDs when css_pre_unlocked=False
    async def fake_encode(*args, **kwargs):
        out_path = args[1]
        out_path.write_bytes(b"0" * (11 * 1024 * 1024))
        return 0, False, 0

    target = [{"index": 4, "duration_seconds": 680, "output_name": "selected_t04.mkv", "no_dvdnav": False}]
    with patch.object(sr, "_needs_scsi_css_unlock", return_value=True), \
         patch.object(sr, "unlock_dvd_css", new_callable=AsyncMock, return_value=True) as mock_unlock, \
         patch.object(sr, "_run_title_encode", side_effect=fake_encode):
        # 1) HBA DVD without pre-unlock -> runs unlock_dvd_css once
        files = await sr.rip_dvd_titles(
            "/dev/sr2",
            tmp_path / "run1",
            target_titles=target,
            disc_type="DVD",
            css_pre_unlocked=False,
        )
        assert len(files) == 1
        assert mock_unlock.await_count == 1

        # 2) Already pre-unlocked -> skips unlock_dvd_css
        await sr.rip_dvd_titles(
            "/dev/sr2",
            tmp_path / "run2",
            target_titles=target,
            disc_type="DVD",
            css_pre_unlocked=True,
        )
        assert mock_unlock.await_count == 1

        # 3) Blu-ray -> skips unlock_dvd_css
        await sr.rip_dvd_titles(
            "/dev/sr2",
            tmp_path / "run3",
            target_titles=target,
            disc_type="BD",
            css_pre_unlocked=False,
        )
        assert mock_unlock.await_count == 1


@pytest.mark.asyncio
async def test_acquire_transcode_slot_never_steals_remote_slot_and_prioritizes_over_queued_mkvs():
    from backend.core.quality_profiles import PROFILES as QUALITY_PROFILES

    worker = {"host": "192.0.2.10", "user": "worker", "name": "Worker 10", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            local_cpu_enabled=True,
            remote_nodes=[worker],
        )

    cpu_profile = QUALITY_PROFILES["dvd_animation"]
    # Hold the single local slot busy; leave the remote worker slot FREE
    local_slot = await tx._acquire_cpu_slot(exclude_hosts={"192.0.2.10"})
    assert local_slot.get("remote") is False

    acquired_order: list[str] = []
    salvage_ready = asyncio.Event()
    release_salvage = asyncio.Event()

    async def normal_mkv_waiter():
        slot = await tx._acquire_cpu_slot(exclude_hosts={"192.0.2.10"}, priority=False)
        acquired_order.append("mkv")
        tx._release_cpu_slot(slot)

    async def salvage_waiter():
        async with tx._acquire_transcode_slot(
            profile=cpu_profile, local_only=True, priority=True
        ) as (slot, engine_label):
            assert engine_label == "CPU"
            assert slot.get("remote") is False
            acquired_order.append("salvage")
            salvage_ready.set()
            await release_salvage.wait()

    mkv_task = asyncio.create_task(normal_mkv_waiter())
    await asyncio.sleep(0.02)
    salvage_task = asyncio.create_task(salvage_waiter())
    await asyncio.sleep(0.05)

    # Salvage MUST NOT steal the free remote worker slot
    assert not salvage_ready.is_set()
    assert acquired_order == []

    # Release the local slot: salvage must jump ahead of normal queued MKV waiter
    tx._release_cpu_slot(local_slot)
    await asyncio.wait_for(salvage_ready.wait(), timeout=2.0)
    assert acquired_order == ["salvage"]

    release_salvage.set()
    await asyncio.wait_for(asyncio.gather(salvage_task, mkv_task), timeout=2.0)
    assert acquired_order == ["salvage", "mkv"]


@pytest.mark.asyncio
async def test_acquire_transcode_slot_uses_dedicated_local_slot_when_local_cpu_paused():
    from backend.core.quality_profiles import PROFILES as QUALITY_PROFILES

    worker = {"host": "192.0.2.10", "user": "worker", "name": "Worker 10", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=1,
            local_cpu_enabled=False,
            remote_nodes=[worker],
        )

    cpu_profile = QUALITY_PROFILES["dvd_animation"]
    # Occupy the sole remote worker slot
    busy_remote = await tx._acquire_cpu_slot()
    assert busy_remote.get("remote") is True

    async with tx._acquire_transcode_slot(
        profile=cpu_profile, local_only=True, priority=True
    ) as (slot, engine_label):
        assert engine_label == "CPU"
        assert slot.get("remote") is False
        assert tx.get_active_node_jobs().get("controller") == 1

    assert "controller" not in tx.get_active_node_jobs()
    tx._release_cpu_slot(busy_remote)


@pytest.mark.asyncio
async def test_acquire_transcode_slot_switches_to_dedicated_local_slot_when_local_cpu_toggled_off_while_waiting():
    from backend.core.quality_profiles import PROFILES as QUALITY_PROFILES

    worker = {"host": "192.0.2.10", "user": "worker", "name": "Worker 10", "slots": 1, "enabled": True}
    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]):
        tx = HandBrakeTranscoder(
            encoder_type="cpu",
            max_cpu_transcodes=2,
            local_cpu_enabled=True,
            remote_nodes=[worker],
        )

    cpu_profile = QUALITY_PROFILES["dvd_animation"]
    busy_local = await tx._acquire_cpu_slot(exclude_hosts={"192.0.2.10"})
    busy_remote = await tx._acquire_cpu_slot()
    assert busy_local.get("remote") is False
    assert busy_remote.get("remote") is True

    async def salvage_waiter():
        async with tx._acquire_transcode_slot(
            profile=cpu_profile, local_only=True, priority=True
        ) as (slot, engine_label):
            return slot, engine_label

    task = asyncio.create_task(salvage_waiter())
    await asyncio.sleep(0.05)
    assert not task.done()

    tx.set_local_cpu_enabled(False)
    slot, engine_label = await asyncio.wait_for(task, timeout=3.0)
    assert engine_label == "CPU"
    assert slot.get("remote") is False

    tx._release_cpu_slot(busy_local)
    tx._release_cpu_slot(busy_remote)









