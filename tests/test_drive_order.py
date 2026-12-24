from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.api.schemas import DriveInfo
from backend.core.drive_manager import DriveManager


def _make_drive(dev: str, slot: int, serial: str | None = None, label: str | None = None) -> DriveInfo:
    return DriveInfo(
        device_path=dev,
        model="TEST DVD",
        state="empty",
        tower_slot=slot,
        tray_label=label or f"{slot:02d}",
        serial_number=serial,
    )


def test_drive_manager_sorts_by_drive_order_serial_and_path():
    dm = DriveManager(drive_order=["SER-C", "/dev/sr0"])
    dm._drives = {
        "/dev/sr0": _make_drive("/dev/sr0", 0, serial=None, label="00"),
        "/dev/sr1": _make_drive("/dev/sr1", 1, serial="SER-B", label="01"),
        "/dev/sr2": _make_drive("/dev/sr2", 2, serial="SER-C", label="02"),
        "/dev/sr3": _make_drive("/dev/sr3", 3, serial="SER-D", label="03"),
    }

    # SER-C first, /dev/sr0 second, unlisted drives follow in default tower_slot order
    assert [d.device_path for d in dm.get_drives()] == [
        "/dev/sr2",
        "/dev/sr0",
        "/dev/sr1",
        "/dev/sr3",
    ]

    # Updating order dynamically deduplicates and preserves order
    cleaned = dm.set_drive_order([" SER-D ", "SER-B", "SER-D", ""])
    assert cleaned == ["SER-D", "SER-B"]
    assert [d.device_path for d in dm.get_drives()] == [
        "/dev/sr3",
        "/dev/sr1",
        "/dev/sr0",
        "/dev/sr2",
    ]


@pytest.mark.asyncio
async def test_post_drives_order_canonicalizes_serial_and_resets(tmp_path: Path):
    dm = DriveManager()
    dm._drives = {
        "/dev/sr0": _make_drive("/dev/sr0", 0, serial="SER-A", label="00"),
        "/dev/sr1": _make_drive("/dev/sr1", 1, serial=None, label="01"),
        "/dev/sr2": _make_drive("/dev/sr2", 2, serial="SER-C", label="02"),
    }
    client = TestClient(api_main.app)

    saved_orders: list[list[str]] = []

    def fake_save_settings(s):
        saved_orders.append(list(s.drive_order))

    with (
        patch.object(api_main, "drive_manager", dm),
        patch.object(api_main, "save_settings", side_effect=fake_save_settings),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()) as ws_mock,
    ):
        res = client.post(
            "/api/drives/order",
            json={"order": ["/dev/sr2", "/dev/sr1", "/dev/sr0"]},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["drive_order"] == ["SER-C", "/dev/sr1", "SER-A"]
        assert [d["device_path"] for d in body["drives"]] == ["/dev/sr2", "/dev/sr1", "/dev/sr0"]
        assert saved_orders[-1] == ["SER-C", "/dev/sr1", "SER-A"]
        ws_mock.assert_awaited()

        # Reset to default tower_slot order
        res_reset = client.post("/api/drives/order", json={"order": []})
        assert res_reset.status_code == 200
        reset_body = res_reset.json()
        assert reset_body["drive_order"] == []
        assert [d["device_path"] for d in reset_body["drives"]] == ["/dev/sr0", "/dev/sr1", "/dev/sr2"]
        assert saved_orders[-1] == []
