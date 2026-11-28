from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import main as api_main


def test_system_log_ring_buffer_persistence_and_compaction(tmp_path):
    orig_logs = list(api_main.recent_system_logs)
    orig_compact = api_main._system_log_writes_since_compact
    try:
        api_main.recent_system_logs.clear()
        api_main._system_log_writes_since_compact = 0
        with patch.object(api_main.settings, "config_dir", tmp_path):
            total_written = api_main.MAX_SYSTEM_LOG_HISTORY + 10
            for i in range(total_written):
                api_main._record_system_log(f"Event {i}", level="info", log_time=f"12:00:{i % 60:02d}")

            assert len(api_main.recent_system_logs) == api_main.MAX_SYSTEM_LOG_HISTORY
            assert api_main.recent_system_logs[0]["text"] == "Event 10"
            assert api_main.recent_system_logs[-1]["text"] == f"Event {total_written - 1}"

            api_main.recent_system_logs.clear()
            api_main._load_system_log_history()
            assert len(api_main.recent_system_logs) == api_main.MAX_SYSTEM_LOG_HISTORY
            assert api_main.recent_system_logs[0]["text"] == "Event 10"
            assert api_main.recent_system_logs[-1]["text"] == f"Event {total_written - 1}"
    finally:
        api_main.recent_system_logs.clear()
        api_main.recent_system_logs.extend(orig_logs)
        api_main._system_log_writes_since_compact = orig_compact


def test_get_recent_logs_and_ws_replay(tmp_path):
    orig_logs = list(api_main.recent_system_logs)
    orig_compact = api_main._system_log_writes_since_compact
    try:
        api_main.recent_system_logs.clear()
        api_main._system_log_writes_since_compact = 0
        with patch.object(api_main.settings, "config_dir", tmp_path):
            api_main._record_system_log("First boot", level="info", log_time="19:00:01")
            api_main._record_system_log("Second event", level="warning", log_time="19:00:02")
            api_main._record_system_log("Third event", level="ai", log_time="19:00:03")

            client = TestClient(api_main.app)
            res = client.get("/api/logs?limit=2")
            assert res.status_code == 200
            data = res.json()
            assert len(data) == 2
            assert [item["text"] for item in data] == ["Second event", "Third event"]

            with client.websocket_connect("/ws/telemetry") as ws:
                first_msg = ws.receive_json()
                assert first_msg["type"] == "system_logs_history"
                assert [item["text"] for item in first_msg["data"]] == [
                    "First boot",
                    "Second event",
                    "Third event",
                ]
    finally:
        api_main.recent_system_logs.clear()
        api_main.recent_system_logs.extend(orig_logs)
        api_main._system_log_writes_since_compact = orig_compact
