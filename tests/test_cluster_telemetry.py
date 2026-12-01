import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api.main import app, cluster_telemetry, settings
from backend.core.cluster_telemetry import (
    ClusterTelemetryCollector,
    clean_cpu_model,
    compute_cpu_percent,
    parse_proc_stat_line,
    parse_remote_probe_output,
)
from backend.core.transcoder import HandBrakeTranscoder

client = TestClient(app)


def test_clean_cpu_model_formats_names():
    assert clean_cpu_model("Intel(R) Core(TM) i9-12900K CPU @ 3.20GHz") == "Core i9-12900K"
    assert clean_cpu_model("AMD EPYC 7302P 16-Core Processor") == "AMD EPYC 7302P 16-Core Processor"
    assert clean_cpu_model("") == "CPU"


def test_compute_cpu_percent_from_stat_lines():
    s1 = parse_proc_stat_line("cpu  1000 0 200 8800 0 0 0 0 0 0")
    s2 = parse_proc_stat_line("cpu  1200 0 300 9500 0 0 0 0 0 0")
    # delta total = 200+100+700 = 1000, delta idle = 700 => 30%
    assert compute_cpu_percent(s1, s2) == 30


def test_parse_remote_probe_output_coretemp_and_memory():
    sample = """
HOSTNAME=worker-1
CORES=16
MODEL=Intel(R) Core(TM) i9-12900K CPU @ 3.20GHz
LOADAVG=8.41 6.97 3.88
MEM_MemTotal=7748548
MEM_MemAvailable=1940332
STAT1=cpu  1000 0 0 9000 0 0 0 0 0 0
STAT2=cpu  1400 0 100 9500 0 0 0 0 0 0
CPU_TEMP=46000
CPU_TEMP=44000
CPU_TEMP=45000
TZ_TEMP=44000
HB_PROCS=1
"""
    parsed = parse_remote_probe_output(sample)
    assert parsed["hostname"] == "worker-1"
    assert parsed["cores"] == 16
    assert parsed["model"] == "Core i9-12900K"
    assert parsed["load_1m"] == 8.41
    assert parsed["load_5m"] == 6.97
    assert parsed["load_15m"] == 3.88
    assert parsed["temp"] == 46
    assert parsed["utilization"] == 50
    assert parsed["memory_total_gb"] == 7.4
    assert parsed["memory_used_gb"] == 5.5
    assert parsed["hb_procs"] == 1


def test_parse_remote_probe_falls_back_to_tz_temp():
    sample = """
HOSTNAME=worker-tz
CORES=8
MODEL=Intel(R) Core(TM) i7-8700 CPU @ 3.20GHz
LOADAVG=0.25 0.14 0.11
MEM_MemTotal=24611352
MEM_MemAvailable=2228356
STAT1=cpu 100 0 0 900 0 0 0 0
STAT2=cpu 100 0 0 1000 0 0 0 0
TZ_TEMP=51200
HB_PROCS=0
"""
    parsed = parse_remote_probe_output(sample)
    assert parsed["temp"] == 51
    assert parsed["utilization"] == 0


@pytest.mark.asyncio
async def test_cluster_collector_handles_online_offline_and_disabled(tmp_path):
    status_file = tmp_path / "gpu_status.json"
    status_file.write_text(json.dumps({
        "status": "ok",
        "gpu": "NVIDIA RTX 4000",
        "temp": 45,
        "utilization": 0,
        "encoder_utilization": 0,
        "memory_used": 91,
        "memory_total": 4096,
        "cpu": {
            "status": "ok",
            "model": "AMD EPYC 7302P",
            "cores": 32,
            "utilization": 12,
            "temp": 58,
            "memory_used_gb": 48.0,
            "memory_total_gb": 165.2,
        },
    }))

    collector = ClusterTelemetryCollector(
        ssh_key_path="/nonexistent/key",
        status_json_path=str(status_file),
        cache_ttl_sec=0.0,
        ssh_timeout_sec=2.0,
    )

    transcoder = HandBrakeTranscoder(remote_nodes=[], max_cpu_transcodes=2)
    transcoder._active_node_jobs["192.0.2.22"] = 1

    online_stdout = (
        "HOSTNAME=worker-22\nCORES=16\n"
        "MODEL=Intel(R) Core(TM) i9-12900K CPU @ 3.20GHz\n"
        "LOADAVG=4.20 3.10 2.00\n"
        "MEM_MemTotal=8388608\nMEM_MemAvailable=4194304\n"
        "STAT1=cpu 100 0 0 900 0 0 0 0\n"
        "STAT2=cpu 300 0 0 1100 0 0 0 0\n"
        "CPU_TEMP=54000\nHB_PROCS=1\n"
    ).encode("utf-8")

    async def fake_subprocess(*args, **kwargs):
        target = args[-3]  # user@host
        proc = MagicMock()
        if "192.0.2.22" in target:
            proc.returncode = 0
            proc.communicate = AsyncMock(return_value=(online_stdout, b""))
        else:
            proc.returncode = 255
            proc.communicate = AsyncMock(return_value=(b"", b"ssh: connect to host timed out"))
        return proc

    remote_nodes = [
        {"name": "Worker .22", "host": "192.0.2.22", "user": "worker", "enabled": True, "slots": 1, "encopts": "asm=avx512"},
        {"name": "Worker .21", "host": "192.0.2.21", "user": "worker", "enabled": True, "slots": 1},
        {"name": "Worker .20", "host": "192.0.2.20", "user": "worker", "enabled": False, "slots": 1},
    ]

    with patch("asyncio.create_subprocess_exec", side_effect=fake_subprocess) as sub_mock:
        res = await collector.get_cluster_status(remote_nodes=remote_nodes, transcoder=transcoder, force_refresh=True)

    # Disabled node must NOT be probed via SSH
    assert sub_mock.call_count == 2
    assert len(res["nodes"]) == 4

    ctrl, n22, n21, n20 = res["nodes"]
    assert ctrl["role"] == "controller"
    assert ctrl["online"] is True
    assert ctrl["model"] == "AMD EPYC 7302P"
    assert ctrl["utilization"] == 12
    assert ctrl["temp"] == 58
    assert ctrl["gpu"]["gpu"] == "NVIDIA RTX 4000"

    assert n22["online"] is True
    assert n22["status"] == "online"
    assert n22["utilization"] == 50
    assert n22["temp"] == 54
    assert n22["active_encodes"] == 1
    assert n22["encopts"] == "asm=avx512"

    assert n21["online"] is False
    assert n21["status"] == "offline"
    assert "timed out" in (n21["error"] or "")

    assert n20["enabled"] is False
    assert n20["status"] == "disabled"
    assert n20["online"] is False


def test_cluster_telemetry_endpoint():
    mock_payload = {
        "updated_at": "2026-11-20T19:00:00+00:00",
        "nodes": [
            {
                "id": "controller",
                "name": "Primary Controller",
                "host": "nas-controller",
                "hostname": "nas-controller",
                "role": "controller",
                "enabled": True,
                "online": True,
                "status": "online",
                "model": "AMD EPYC 7302P",
                "cores": 32,
                "utilization": 3,
                "temp": 43,
                "load_1m": 0.5,
                "load_5m": 0.4,
                "load_15m": 0.3,
                "memory_used_gb": 20.0,
                "memory_total_gb": 165.2,
                "slots": 2,
                "active_encodes": 0,
                "encopts": None,
                "gpu": {
                    "gpu": "NVIDIA RTX 4000",
                    "utilization": 0,
                    "encoder_utilization": 0,
                    "temp": 43,
                    "memory_used": 91,
                    "memory_total": 4096,
                },
                "error": None,
            }
        ],
    }

    with patch.object(cluster_telemetry, "get_cluster_status", new=AsyncMock(return_value=mock_payload)) as mock_fn:
        res = client.get("/api/cluster/telemetry?force=true")
        assert res.status_code == 200
        body = res.json()
        assert body["nodes"][0]["id"] == "controller"
        assert body["nodes"][0]["temp"] == 43
        mock_fn.assert_awaited_once()
        _, kwargs = mock_fn.call_args
        assert kwargs["force_refresh"] is True
        assert kwargs["remote_nodes"] == settings.remote_transcode_nodes
        assert kwargs["local_cpu_enabled"] == getattr(settings, "local_cpu_enabled", True)


def test_cluster_toggle_controller_and_remote_workers(tmp_path):
    from backend.api import main as api_main

    orig_config_dir = api_main.settings.config_dir
    orig_local = api_main.settings.local_cpu_enabled
    orig_remote = [dict(n) for n in api_main.settings.remote_transcode_nodes]
    orig_numa = api_main.settings.numa_nodes_count
    orig_max_cpu = api_main.settings.max_cpu_transcodes
    orig_tx = api_main.transcoder
    orig_file_org = api_main.file_organizer

    remote_nodes = [
        {"name": "Cold Worker 1", "host": "192.0.2.31", "user": "worker", "enabled": True, "slots": 1},
        {"name": "Cold Worker 2", "host": "192.0.2.32", "user": "worker", "enabled": True, "slots": 1},
    ]

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]), \
         patch("backend.config._detect_local_numa_nodes_count", return_value=1), \
         patch("backend.api.routers.system._detect_local_numa_nodes_count", return_value=1):
        test_tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=3, remote_nodes=remote_nodes)

        async def fake_collect_status(*, remote_nodes=None, transcoder=None, force_refresh=False, local_cpu_enabled=True):
            nodes = [
                {
                    "id": "controller",
                    "name": "Primary Controller",
                    "host": "nas-controller",
                    "role": "controller",
                    "enabled": bool(local_cpu_enabled),
                    "online": True,
                    "status": "online" if local_cpu_enabled else "disabled",
                    "slots": 1,
                    "active_encodes": 0,
                }
            ]
            for n in remote_nodes or []:
                nodes.append({
                    "id": n["host"],
                    "name": n["name"],
                    "host": n["host"],
                    "role": "worker",
                    "enabled": bool(n.get("enabled", True)),
                    "online": bool(n.get("enabled", True)),
                    "status": "online" if n.get("enabled", True) else "disabled",
                    "slots": 1,
                    "active_encodes": 0,
                })
            return {"updated_at": "2026-11-28T23:00:00+00:00", "nodes": nodes}

        try:
            api_main.settings.config_dir = tmp_path / "cfg"
            api_main.settings.local_cpu_enabled = True
            api_main.settings.remote_transcode_nodes = [dict(n) for n in remote_nodes]
            api_main.settings.numa_nodes_count = 3
            api_main.settings.max_cpu_transcodes = 3
            api_main.transcoder = test_tx

            with patch.object(cluster_telemetry, "get_cluster_status", side_effect=fake_collect_status):
                # 1. Disable controller CPU -> only the 2 remote workers remain active
                res = client.post("/api/cluster/nodes/toggle", json={"node_id": "controller", "enabled": False})
                assert res.status_code == 200
                body = res.json()
                assert body["settings"]["local_cpu_enabled"] is False
                assert body["settings"]["max_cpu_transcodes"] == 2
                assert body["settings"]["numa_nodes_count"] == 2
                assert body["cluster"]["nodes"][0]["enabled"] is False
                assert body["cluster"]["nodes"][0]["online"] is True
                assert body["cluster"]["nodes"][0]["status"] == "disabled"
                assert all(s["remote"] is True for s in test_tx._cpu_slots)
                assert len(test_tx._cpu_slots) == 2

                # 2. Disable Worker 1 -> max_cpu_transcodes shrinks 2 -> 1
                res2 = client.post("/api/cluster/nodes/toggle", json={"node_id": "192.0.2.31", "enabled": False})
                assert res2.status_code == 200
                assert res2.json()["settings"]["max_cpu_transcodes"] == 1
                assert len(test_tx._cpu_slots) == 1
                assert test_tx._cpu_slots[0]["host"] == "192.0.2.32"

                # 3. Attempting to disable the last remaining CPU processor fails with 400
                res_err = client.post("/api/cluster/nodes/toggle", json={"node_id": "192.0.2.32", "enabled": False})
                assert res_err.status_code == 400
                assert api_main.settings.remote_transcode_nodes[1]["enabled"] is True

                # 4. Re-enable controller CPU -> capacity & max_cpu_transcodes restore cleanly
                res3 = client.post("/api/cluster/nodes/toggle", json={"node_id": "controller", "enabled": True})
                assert res3.status_code == 200
                assert res3.json()["settings"]["local_cpu_enabled"] is True
                assert res3.json()["settings"]["max_cpu_transcodes"] == 2
                assert len(test_tx._cpu_slots) == 2
                assert test_tx._cpu_slots[0]["remote"] is False
                assert test_tx._cpu_slots[1]["host"] == "192.0.2.32"
        finally:
            api_main.settings.config_dir = orig_config_dir
            api_main.settings.local_cpu_enabled = orig_local
            api_main.settings.remote_transcode_nodes = orig_remote
            api_main.settings.numa_nodes_count = orig_numa
            api_main.settings.max_cpu_transcodes = orig_max_cpu
            api_main.transcoder = orig_tx
            api_main.file_organizer = orig_file_org
            cluster_telemetry._cached_response = None
            cluster_telemetry._cached_at = 0.0


def test_post_settings_updates_cluster_performance_and_thermal_guard(tmp_path):
    from backend.api import main as api_main

    orig_config_dir = api_main.settings.config_dir
    orig_local_enabled = api_main.settings.local_cpu_enabled
    orig_local_threads = api_main.settings.local_cpu_threads
    orig_local_encopts = api_main.settings.local_cpu_encopts
    orig_local_nice = api_main.settings.local_cpu_nice
    orig_thermal_en = api_main.settings.cluster_thermal_guard_enabled
    orig_pause_c = api_main.settings.cluster_thermal_pause_c
    orig_resume_c = api_main.settings.cluster_thermal_resume_c
    orig_remote = [dict(n) for n in api_main.settings.remote_transcode_nodes]
    orig_numa = api_main.settings.numa_nodes_count
    orig_max_cpu = api_main.settings.max_cpu_transcodes
    orig_tx = api_main.transcoder
    orig_file_org = api_main.file_organizer

    with patch("backend.core.transcoder.detect_numa_nodes", return_value=[]), \
         patch("backend.config._detect_local_numa_nodes_count", return_value=1):
        test_tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=1, remote_nodes=[])
        try:
            api_main.settings.config_dir = tmp_path / "cfg"
            api_main.transcoder = test_tx

            with patch.object(
                test_tx,
                "apply_remote_cpu_limit",
                new=AsyncMock(return_value=(True, "Updated 192.0.2.20 container CPU limit to 4.5")),
            ) as mock_limit:
                res = client.post(
                    "/api/settings",
                    json={
                        "local_cpu_enabled": True,
                        "local_cpu_threads": 6,
                        "local_cpu_encopts": "no-sao=1",
                        "local_cpu_nice": 10,
                        "cluster_thermal_guard_enabled": True,
                        "cluster_thermal_pause_c": 82,
                        "cluster_thermal_resume_c": 72,
                        "remote_transcode_nodes": [
                            {
                                "name": "Worker 20",
                                "host": "192.0.2.20",
                                "user": "worker",
                                "slots": 1,
                                "enabled": True,
                                "encopts": "no-sao=1",
                                "cpu_limit": 4.5,
                                "x265_threads": 4,
                                "nice_level": 10,
                            },
                            {
                                "name": "Empty Row",
                                "host": "   ",
                                "enabled": True,
                            },
                        ],
                    },
                )
            assert res.status_code == 200
            body = res.json()
            assert body["local_cpu_threads"] == 6
            assert body["local_cpu_encopts"] == "no-sao=1"
            assert body["local_cpu_nice"] == 10
            assert body["cluster_thermal_guard_enabled"] is True
            assert body["cluster_thermal_pause_c"] == 82
            assert body["cluster_thermal_resume_c"] == 72
            assert len(body["remote_transcode_nodes"]) == 1
            node = body["remote_transcode_nodes"][0]
            assert node["host"] == "192.0.2.20"
            assert node["cpu_limit"] == 4.5
            assert node["x265_threads"] == 4
            assert node["nice_level"] == 10

            assert test_tx.local_cpu_threads == 6
            assert test_tx.local_cpu_nice == 10
            assert test_tx.thermal_guard_enabled is True
            assert test_tx.thermal_pause_c == 82
            assert test_tx.thermal_resume_c == 72
            mock_limit.assert_awaited_once()
        finally:
            api_main.settings.config_dir = orig_config_dir
            api_main.settings.local_cpu_enabled = orig_local_enabled
            api_main.settings.local_cpu_threads = orig_local_threads
            api_main.settings.local_cpu_encopts = orig_local_encopts
            api_main.settings.local_cpu_nice = orig_local_nice
            api_main.settings.cluster_thermal_guard_enabled = orig_thermal_en
            api_main.settings.cluster_thermal_pause_c = orig_pause_c
            api_main.settings.cluster_thermal_resume_c = orig_resume_c
            api_main.settings.remote_transcode_nodes = orig_remote
            api_main.settings.numa_nodes_count = orig_numa
            api_main.settings.max_cpu_transcodes = orig_max_cpu
            api_main.transcoder = orig_tx
            api_main.file_organizer = orig_file_org
            cluster_telemetry._cached_response = None
            cluster_telemetry._cached_at = 0.0


@pytest.mark.asyncio
async def test_cluster_collector_triggers_dynamic_cpu_stepping_and_emergency_pause(tmp_path):
    status_file = tmp_path / "gpu_status.json"
    status_file.write_text(json.dumps({
        "status": "ok",
        "cpu": {"status": "ok", "model": "EPYC", "cores": 16, "utilization": 10, "temp": 55, "memory_used_gb": 10.0, "memory_total_gb": 64.0},
    }))

    collector = ClusterTelemetryCollector(
        ssh_key_path="/nonexistent/key",
        status_json_path=str(status_file),
        cache_ttl_sec=0.0,
        ssh_timeout_sec=2.0,
    )
    remote_nodes = [
        {"name": "Worker .22", "host": "192.0.2.22", "user": "worker", "enabled": True, "slots": 1},
    ]
    tx = HandBrakeTranscoder(
        remote_nodes=remote_nodes,
        max_cpu_transcodes=2,
        thermal_guard_enabled=True,
        thermal_pause_c=85,
        thermal_resume_c=75,
    )

    hot_stdout = (
        "HOSTNAME=worker-22\nCORES=16\nMODEL=Xeon\nLOADAVG=8.0 6.0 4.0\n"
        "MEM_MemTotal=8388608\nMEM_MemAvailable=4194304\n"
        "STAT1=cpu 100 0 0 900 0 0 0 0\nSTAT2=cpu 300 0 0 900 0 0 0 0\n"
        "CPU_TEMP=86000\nHB_PROCS=1\n"
    ).encode("utf-8")
    cool_stdout = hot_stdout.replace(b"CPU_TEMP=86000", b"CPU_TEMP=74000")
    emergency_stdout = hot_stdout.replace(b"CPU_TEMP=86000", b"CPU_TEMP=91000")
    payloads = iter([hot_stdout, cool_stdout, emergency_stdout])

    async def fake_subprocess(*args, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        proc.communicate = AsyncMock(return_value=(next(payloads), b""))
        return proc

    with patch("asyncio.create_subprocess_exec", side_effect=fake_subprocess), \
         patch.object(tx, "sync_thermal_pauses", new=AsyncMock()) as mock_sync:
        # 1. 86°C steps down 16 -> 14 without pausing
        res1 = await collector.get_cluster_status(remote_nodes=remote_nodes, transcoder=tx, force_refresh=True)
        # 2. 74°C steps up 14 -> 15
        res2 = await collector.get_cluster_status(remote_nodes=remote_nodes, transcoder=tx, force_refresh=True)
        # 3. 91°C triggers emergency pause and reduces 15 -> 13
        res3 = await collector.get_cluster_status(remote_nodes=remote_nodes, transcoder=tx, force_refresh=True)

    assert res1["nodes"][1]["thermal_paused"] is False
    assert res1["nodes"][1]["thermal_cpu_limit"] == 14.0
    assert res2["nodes"][1]["thermal_paused"] is False
    assert res2["nodes"][1]["thermal_cpu_limit"] == 15.0
    assert res3["nodes"][1]["thermal_paused"] is True
    assert res3["nodes"][1]["thermal_cpu_limit"] == 13.0
    assert mock_sync.await_count == 3
    assert mock_sync.await_args_list[0].args == ([], [])
    assert mock_sync.await_args_list[1].args == ([], [])
    assert mock_sync.await_args_list[2].args == (["192.0.2.22"], [])


def test_disabling_thermal_guard_resumes_paused_and_throttled_nodes(tmp_path):
    from backend.api import main as api_main

    orig_config_dir = api_main.settings.config_dir
    orig_thermal_en = api_main.settings.cluster_thermal_guard_enabled
    orig_tx = api_main.transcoder
    orig_file_org = api_main.file_organizer

    test_tx = HandBrakeTranscoder(encoder_type="cpu", max_cpu_transcodes=1, thermal_guard_enabled=True)
    test_tx._thermal_cpu_caps["192.0.2.20"] = 5.0
    try:
        api_main.settings.config_dir = tmp_path / "cfg"
        api_main.settings.cluster_thermal_guard_enabled = True
        api_main.transcoder = test_tx

        with patch.object(test_tx, "resume_all_thermal_paused_nodes", new=AsyncMock(return_value=[])) as mock_resume:
            res = client.post("/api/settings", json={"cluster_thermal_guard_enabled": False})
        assert res.status_code == 200
        mock_resume.assert_awaited_once()
        assert test_tx.thermal_guard_enabled is False
    finally:
        api_main.settings.config_dir = orig_config_dir
        api_main.settings.cluster_thermal_guard_enabled = orig_thermal_en
        api_main.transcoder = orig_tx
        api_main.file_organizer = orig_file_org
        cluster_telemetry._cached_response = None
        cluster_telemetry._cached_at = 0.0


