from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient
from backend.api.main import app

client = TestClient(app)

def test_gpu_endpoint_success():
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(return_value=(b"NVIDIA RTX 4000, 58, 4, 18, 550, 4096\n", b""))

    with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=mock_proc)):
        res = client.get("/api/system/gpu")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert data["gpu"] == "NVIDIA RTX 4000"
        assert data["temp"] == 58
        assert data["utilization"] == 4
        assert data["encoder_utilization"] == 18
        assert data["memory_used"] == 550
        assert data["memory_total"] == 4096

def test_gpu_endpoint_nvidia_smi_missing():
    with patch("asyncio.create_subprocess_exec", side_effect=FileNotFoundError):
        res = client.get("/api/system/gpu")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "unavailable"


def test_cpu_endpoint():
    res = client.get("/api/system/cpu")
    assert res.status_code == 200
    data = res.json()
    assert "status" in data
    assert "cores" in data
    assert "utilization" in data
    assert "temp" in data

