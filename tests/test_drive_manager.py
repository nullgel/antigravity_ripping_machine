import pytest
from unittest.mock import patch, MagicMock
from backend.core.drive_manager import DriveManager, DriveState


def test_drive_manager_scan():
    dm = DriveManager(default_device="/dev/sr0")
    drives = dm.get_drives()
    assert isinstance(drives, list)
    # The scan should return drives or empty list without crashing
    assert dm.device_path is not None


def test_drive_manager_properties_and_state():
    dm = DriveManager(default_device="/dev/sr0")
    # Verify default state
    assert dm.current_state in [DriveState.NO_DRIVE, DriveState.EMPTY, DriveState.DISC_DETECTED, DriveState.TRAY_OPEN]


def test_drive_manager_multi_drive_mock():
    with patch("glob.glob", return_value=["/dev/sr0", "/dev/sr1", "/dev/sr2"]):
        with patch("pathlib.Path.exists", return_value=False):
            dm = DriveManager(default_device="/dev/sr0")
            drives = dm.scan_drives()
            assert len(drives) == 3
            # Drives are ordered sequentially by slot index derived from device path:
            # /dev/sr0 (slot 0) -> /dev/sr1 (slot 1) -> /dev/sr2 (slot 2)
            assert [d.device_path for d in drives] == ["/dev/sr0", "/dev/sr1", "/dev/sr2"]
            assert [d.tower_slot for d in drives] == [0, 1, 2]
            assert [d.tray_label for d in drives] == ["00", "01", "02"]

            # Test set_drive_busy
            dm.set_drive_busy("/dev/sr1", True, "job123")
            d1 = dm.get_drive("/dev/sr1")
            assert d1 is not None
            assert d1.state == "busy"
            assert d1.is_locked is True
            assert d1.active_job_id == "job123"

            # Test device_path prefers busy or detected drive
            assert dm.device_path == "/dev/sr1"

            dm.set_drive_read_speed_telemetry("/dev/sr1", 8.2, 11.4)
            assert dm.get_drive("/dev/sr1").read_speed_multiplier == 8.2
            assert dm.get_drive("/dev/sr1").read_speed_mb == 11.4

            dm.set_drive_busy("/dev/sr1", False)
            assert dm.get_drive("/dev/sr1").state == "empty"
            assert dm.get_drive("/dev/sr1").read_speed_multiplier is None
            assert dm.get_drive("/dev/sr1").read_speed_mb is None

            # Test drive error
            dm.set_drive_error("/dev/sr1", "Read error on sector 42")
            assert dm.get_drive("/dev/sr1").last_error == "Read error on sector 42"
            dm.clear_drive_error("/dev/sr1")
            assert dm.get_drive("/dev/sr1").last_error is None

            # Test drive profile override
            dm.set_profile_override("/dev/sr1", "dvd_animation")
            assert dm.get_profile_override("/dev/sr1") == "dvd_animation"
            assert dm.get_drive("/dev/sr1").active_profile == "dvd_animation"

            dm.clear_profile_override("/dev/sr1")
            assert dm.get_profile_override("/dev/sr1") is None


def test_tower_slot_and_tray_metadata():
    all_devs = [f"/dev/sr{i}" for i in range(8)]
    with patch("glob.glob", return_value=all_devs):
        with patch("pathlib.Path.exists", return_value=False):
            dm = DriveManager()
            drives = dm.scan_drives()
            assert len(drives) == 8
            # All 8 drives should be ordered sequentially from slot 0 to 7
            assert [d.tower_slot for d in drives] == list(range(8))
            assert [d.tray_label for d in drives] == [f"{i:02d}" for i in range(8)]
            for d in drives:
                assert d.tray_color == "yellow"

            # Blu-ray model gets 'blue' color and custom drive_labels override slot ordering
            dm.set_drive_labels({"/dev/sr7": "00", "/dev/sr0": "07"})
            dm._drives["/dev/sr7"].model = "GENERIC BD-RE DRIVE"
            dm.assign_tower_metadata(dm._drives["/dev/sr7"])
            ordered = dm.get_drives()
            assert ordered[0].device_path == "/dev/sr7"
            assert ordered[0].tray_label == "00"
            assert ordered[0].tray_color == "blue"
            assert ordered[-1].device_path == "/dev/sr0"
            assert ordered[-1].tray_label == "07"


def test_get_hardware_status_cached_label():
    dm = DriveManager(default_device="/dev/sr0")
    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("subprocess.run") as mock_sub:
        # CDS_DISC_OK (4) with cached label should NOT call subprocess (blkid)
        state, label, dtype = dm.get_hardware_status("/dev/sr0", cached_label="NEXTGEN", cached_type="DVD")
        assert state == DriveState.DISC_DETECTED
        assert label == "NEXTGEN"
        assert dtype == "DVD"
        assert mock_sub.call_count == 0


def test_get_hardware_status_bd_detection_blkid():
    dm = DriveManager(default_device="/dev/sr7")
    dm._drives["/dev/sr7"] = MagicMock(model="HL-DT-ST BD-RE BH16NS40")

    mock_label = MagicMock(stdout="STAR_TREK_DISC\n")
    mock_export = MagicMock(stdout='LABEL="STAR_TREK_DISC"\nVERSION="2.50"\n')

    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("subprocess.run", side_effect=[mock_label, mock_export]):
        state, label, dtype = dm.get_hardware_status("/dev/sr7")
        assert state == DriveState.DISC_DETECTED
        assert label == "STAR_TREK_DISC"
        assert dtype == "BD"


def test_get_hardware_status_bd_detection_vrs():
    dm = DriveManager(default_device="/dev/sr7")
    dm._drives["/dev/sr7"] = MagicMock(model="HL-DT-ST BD-RE BH16NS40")

    mock_blkid_label = MagicMock()
    mock_blkid_label.stdout = "INCEPTION"

    # Simulated VRS sectors with NSR03 (UDF 2.50 descriptor)
    mock_vrs_data = b"\x00" * 2048 + b"0BEA01" + b"\x00" * 2042 + b"0NSR03" + b"\x00" * 2042

    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("subprocess.run", side_effect=[mock_blkid_label, MagicMock(stdout="")]), \
         patch("builtins.open", MagicMock(return_value=MagicMock(__enter__=MagicMock(return_value=MagicMock(seek=MagicMock(), read=MagicMock(return_value=mock_vrs_data)))))):
        state, label, dtype = dm.get_hardware_status("/dev/sr7")
        assert state == DriveState.DISC_DETECTED
        assert label == "INCEPTION"
        assert dtype == "BD"


def test_get_hardware_status_4k_detection_by_size():
    import struct
    dm = DriveManager(default_device="/dev/sr7")
    dm._drives["/dev/sr7"] = MagicMock(model="HL-DT-ST BD-RE WH16NS60")

    mock_label = MagicMock(stdout="OPPENHEIMER\n")
    mock_export = MagicMock(stdout='LABEL="OPPENHEIMER"\nVERSION="2.50"\n')

    # Simulate 100 GB disc (BD-100) via BLKGETSIZE64 ioctl
    bd100_bytes = 100_000_000_000
    mock_ioctl = MagicMock(side_effect=[4, struct.pack("Q", bd100_bytes)])

    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", mock_ioctl), \
         patch("subprocess.run", side_effect=[mock_label, mock_export]):
        state, label, dtype = dm.get_hardware_status("/dev/sr7")
        assert state == DriveState.DISC_DETECTED
        assert label == "OPPENHEIMER"
        assert dtype == "4K"


def test_get_hardware_status_4k_detection_by_label():
    dm = DriveManager(default_device="/dev/sr7")
    dm._drives["/dev/sr7"] = MagicMock(model="HL-DT-ST BD-RE WH16NS60")

    mock_label = MagicMock(stdout="DUNE_PART_TWO_4K\n")
    mock_export = MagicMock(stdout='LABEL="DUNE_PART_TWO_4K"\nVERSION="2.50"\n')

    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", side_effect=[4, Exception("ioctl fail")]), \
         patch("subprocess.run", side_effect=[mock_label, mock_export]):
        state, label, dtype = dm.get_hardware_status("/dev/sr7")
        assert state == DriveState.DISC_DETECTED
        assert label == "DUNE_PART_TWO_4K"
        assert dtype == "4K"


def test_drive_serial_number_extraction():
    makemkv_output = (
        'MSG:1005,0,1,"MakeMKV started"\n'
        'DRV:0,0,999,0,"DVD-ROM GENERIC DVD-ROM DRIVE-A 1.00 TESTSERIAL001","","/dev/sr0"\n'
        'DRV:3,0,999,0,"DVD-ROM GENERIC DVD-ROM DRIVE-B 1.00 TESTSERIAL002","","/dev/sr2"\n'
        'DRV:6,0,999,0,"DVD-ROM GENERIC DVD-ROM DRIVE-C 1.00","","/dev/sr1"\n'
    )
    with patch("shutil.which", return_value="/usr/bin/makemkvcon"), \
         patch("subprocess.run", return_value=MagicMock(stdout=makemkv_output, returncode=0)), \
         patch("pathlib.Path.exists", return_value=True), \
         patch("pathlib.Path.read_text", return_value="1.00"):
        dm = DriveManager(default_device="/dev/sr0")
        serials = dm._fetch_drive_serials()
        assert serials.get("/dev/sr2") == "TESTSERIAL002"
        assert serials.get("/dev/sr0") == "TESTSERIAL001"
        # /dev/sr1 has no serial reported by firmware
        assert serials.get("/dev/sr1") is None


def test_set_drive_busy_restores_hardware_status_when_ejected():
    dm = DriveManager(default_device="/dev/sr0")
    with patch("glob.glob", return_value=["/dev/sr0"]):
        with patch("pathlib.Path.exists", return_value=False):
            dm.scan_drives()
            d = dm.get_drive("/dev/sr0")
            d.disc_label = "OLD_DISC"
            d.disc_type = "DVD"
            d.last_error = "Old CSS error"
            dm.set_drive_busy("/dev/sr0", True, "job_test")

            # Simulate physical manual eject while busy: hardware status is CDS_TRAY_OPEN (2)
            with patch("os.path.exists", return_value=True), \
                 patch("backend.core.drive_manager.DriveManager.get_hardware_status", return_value=(DriveState.TRAY_OPEN, None, None)):
                dm.set_drive_busy("/dev/sr0", False)
                d = dm.get_drive("/dev/sr0")
                assert d.state == "tray_open"
                assert d.disc_label is None
                assert d.active_job_id is None
                assert d.is_locked is False
                assert d.last_error is None


@pytest.mark.asyncio
async def test_poll_loop_recovers_orphaned_busy_drive():
    import asyncio
    dm = DriveManager(default_device="/dev/sr0", poll_interval=0.05)
    with patch("glob.glob", return_value=["/dev/sr0"]):
        with patch("pathlib.Path.exists", return_value=False):
            dm.scan_drives()
            d = dm.get_drive("/dev/sr0")
            d.state = "busy"
            d.active_job_id = None
            d.disc_label = "STUCK_DISC"
            # Set busy timestamp > 5s in the past to simulate orphaned busy drive
            dm._busy_timestamps["/dev/sr0"] = 100.0

            with patch("time.time", return_value=200.0), \
                 patch("backend.core.drive_manager.DriveManager.get_hardware_status", return_value=(DriveState.EMPTY, None, None)):
                # Run poll loop for one iteration
                task = asyncio.create_task(dm.poll_loop())
                await asyncio.sleep(0.1)
                dm.stop()
                await asyncio.sleep(0.1)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

                d = dm.get_drive("/dev/sr0")
                assert d.state == "empty"
                assert d.disc_label is None


def test_drive_manager_profile_confirmed():
    dm = DriveManager(default_device="/dev/sr0")
    with patch("glob.glob", return_value=["/dev/sr0"]), \
         patch("pathlib.Path.exists", return_value=False):
        dm.scan_drives()
        drv = dm.get_drive("/dev/sr0")
        assert drv.profile_confirmed is True

        # Custom checker that returns False for unconfirmed titles
        dm.set_profile_confirmed_checker(lambda label, dtype: label == "CONFIRMED_TITLE")

        drv.state = DriveState.DISC_DETECTED.value
        drv.disc_label = "RANDOM_UNKNOWN_DISC"
        drv.disc_type = "DVD"
        drv.profile_confirmed = None
        # get_drive should evaluate checker
        d = dm.get_drive("/dev/sr0")
        assert d.profile_confirmed is False

        # When confirmed title
        drv.disc_label = "CONFIRMED_TITLE"
        drv.profile_confirmed = None
        d = dm.get_drive("/dev/sr0")
        assert d.profile_confirmed is True

        # When manually overridden, profile_confirmed is set to True
        drv.disc_label = "RANDOM_UNKNOWN_DISC"
        drv.profile_confirmed = False
        dm.set_profile_override("/dev/sr0", "dvd_live_action")
        d = dm.get_drive("/dev/sr0")
        assert d.profile_confirmed is True


def test_drive_manager_firmware_revision():
    dm = DriveManager(default_device="/dev/sr0")

    def mock_exists(self):
        return str(self).endswith("/device/rev") or str(self).endswith("/device/model")

    def mock_read_text(self):
        if str(self).endswith("/device/rev"):
            return "1.03\n"
        if str(self).endswith("/device/model"):
            return "BH16NS40\n"
        return ""

    with patch("glob.glob", return_value=["/dev/sr0"]), \
         patch("pathlib.Path.exists", mock_exists), \
         patch("pathlib.Path.read_text", mock_read_text):
        drives = dm.scan_drives()
        assert len(drives) == 1
        assert drives[0].firmware_revision == "1.03"
        assert "BH16NS40" in drives[0].model


def test_custom_drive_labels():
    with patch("glob.glob", return_value=["/dev/sr0", "/dev/sr1"]):
        with patch("pathlib.Path.exists", return_value=False):
            dm = DriveManager(drive_labels={"/dev/sr0": "BD", "/dev/sr1": "04"})
            drives = dm.scan_drives()
            d0 = dm.get_drive("/dev/sr0")
            d1 = dm.get_drive("/dev/sr1")
            assert d0.tray_label == "BD"
            assert d1.tray_label == "04"
            assert d1.tower_slot == 4

            # Update label dynamically
            dm.set_drive_label("/dev/sr0", "A1")
            assert dm.get_drive("/dev/sr0").tray_label == "A1"

            # Clear label resets to default sequential mapping
            dm.set_drive_label("/dev/sr1", "")
            # /dev/sr1 default fallback is slot 1, label "01"
            assert dm.get_drive("/dev/sr1").tray_label == "01"


def test_api_set_drive_label():
    from fastapi.testclient import TestClient
    from backend.api.main import app, drive_manager
    from backend.api.schemas import DriveInfo

    client = TestClient(app)
    mock_drv = DriveInfo(
        device_path="/dev/sr0",
        state="empty",
        serial_number="TESTSERIAL123",
        tray_label="07"
    )
    with patch.object(drive_manager, "get_drive", return_value=mock_drv):
        with patch.object(drive_manager, "set_drive_label", return_value="BD"):
            res = client.post("/api/drive/label", json={"device_path": "/dev/sr0", "tray_label": "BD"})
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "ok"
            assert data["tray_label"] == "BD"


def test_active_job_preserves_profile_when_disc_label_missing():
    from backend.api.schemas import DriveInfo

    dm = DriveManager()
    dm._profile_resolver = lambda disc_type, disc_label: (
        "dvd_animation" if "GRAVITY_FALLS" in (disc_label or "") else "dvd_live_action"
    )
    dm._drives["/dev/sr7"] = DriveInfo(
        device_path="/dev/sr7",
        state=DriveState.TRAY_OPEN.value,
        disc_label=None,
        disc_type=None,
        active_job_id="d789ffd9",
        active_profile="dvd_animation",
    )

    drv = dm.get_drive("/dev/sr7")
    assert drv is not None
    assert drv.state == DriveState.BUSY.value
    assert drv.active_profile == "dvd_animation"

    drives_by_path = {d.device_path: d for d in dm.get_drives()}
    assert "/dev/sr7" in drives_by_path
    assert drives_by_path["/dev/sr7"].active_profile == "dvd_animation"

    # Manual override also applies even when disc_label is None
    dm.set_profile_override("/dev/sr7", "dvd_live_action")
    drv_overridden = dm.get_drive("/dev/sr7")
    assert drv_overridden.active_profile == "dvd_live_action"
    assert drv_overridden.profile_confirmed is True


def test_api_drives_recovers_active_job_metadata_and_quality_profile_persists():
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from backend.api.main import app, drive_manager, job_store
    from backend.api.schemas import DriveInfo

    client = TestClient(app)
    drv = DriveInfo(
        device_path="/dev/sr7",
        state=DriveState.BUSY.value,
        disc_label=None,
        disc_type=None,
        active_job_id="job-anim-1",
        active_profile=None,
    )

    with patch.object(drive_manager, "_drives", {"/dev/sr7": drv}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.object(drive_manager, "_profile_resolver", return_value="dvd_animation"), \
         patch.object(job_store, "get_job", new=AsyncMock(return_value={
             "id": "job-anim-1",
             "disc_label": "GRAVITY_FALLS_S1_D2",
             "disc_type": "DVD",
             "active_profile": "dvd_animation",
         })):
        res = client.get("/api/drives")
        assert res.status_code == 200
        payload = res.json()
        assert len(payload) == 1
        assert payload[0]["disc_label"] == "GRAVITY_FALLS_S1_D2"
        assert payload[0]["disc_type"] == "DVD"
        assert payload[0]["active_profile"] == "dvd_animation"

    with patch.object(drive_manager, "_drives", {"/dev/sr7": drv}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.object(job_store, "update_job", new=AsyncMock()) as mock_update_job, \
         patch.object(job_store, "get_transcoding_tracks", new=AsyncMock(return_value=[])):
        res = client.post(
            "/api/drive/quality-profile",
            json={"device_path": "/dev/sr7", "profile_id": "dvd_animation"},
        )
        assert res.status_code == 200
        assert res.json()["active_profile"] == "dvd_animation"
        mock_update_job.assert_awaited_once_with("job-anim-1", active_profile="dvd_animation")


def test_identify_and_confirm_discovered_title():
    import asyncio
    from unittest.mock import AsyncMock
    from backend.api.main import _identify_and_confirm_drive_title, drive_manager, job_store, metadata_fetcher
    from backend.api.schemas import DriveInfo

    drv = DriveInfo(
        device_path="/dev/sr7",
        state=DriveState.BUSY.value,
        disc_label="Jurassic Park",
        disc_type="BD",
        active_job_id="job-jp-1",
        active_profile="bluray_live_action",
        profile_confirmed=False,
    )

    with patch.object(drive_manager, "_drives", {"/dev/sr7": drv}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.object(drive_manager, "_profile_confirmed_checker", None), \
         patch.object(metadata_fetcher, "is_show_animated", new=AsyncMock(return_value=False)), \
         patch.object(metadata_fetcher, "search_show", new=AsyncMock(return_value=None)), \
         patch("backend.api.main.is_title_confirmed", return_value=True), \
         patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
         patch.object(job_store, "update_job", new=AsyncMock()):
        asyncio.run(_identify_and_confirm_drive_title("/dev/sr7", "Jurassic Park", "BD", job_id="job-jp-1"))
        assert drv.profile_confirmed is True
        assert drv.active_profile == "bluray_live_action"

    # When animated title is discovered late, auto-switches to animation and updates job
    drv_anim = DriveInfo(
        device_path="/dev/sr6",
        state=DriveState.BUSY.value,
        disc_label="TOY_STORY",
        disc_type="DVD",
        active_job_id="job-ts-1",
        active_profile="dvd_live_action",
        profile_confirmed=False,
    )
    with patch.object(drive_manager, "_drives", {"/dev/sr6": drv_anim}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.dict(metadata_fetcher._cache, {}, clear=False), \
         patch.object(metadata_fetcher, "is_show_animated", new=AsyncMock(return_value=True)), \
         patch.object(metadata_fetcher, "search_show", new=AsyncMock(return_value=None)), \
         patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
         patch("backend.api.main.emit_log", new=AsyncMock()), \
         patch.object(job_store, "update_job", new=AsyncMock()) as mock_upd:
        asyncio.run(_identify_and_confirm_drive_title("/dev/sr6", "TOY_STORY", "DVD", job_id="job-ts-1"))
        assert drv_anim.active_profile == "dvd_animation"
        assert drv_anim.profile_confirmed is True
        mock_upd.assert_awaited_once_with("job-ts-1", active_profile="dvd_animation")


def test_completed_disc_match_handles_disc_placeholder_and_title_variants():
    dm = DriveManager()
    dm._completed_disc_fingerprints = {
        "DISC:92414208": {
            "job_id": "bc6d9f5b",
            "disc_label": "Jurassic Park",
            "fingerprint": "DISC:92414208",
        },
        "GRAVITY_FALLS_S1_D1:9144448": {
            "job_id": "f4b96acb",
            "disc_label": "GRAVITY_FALLS_S1_D1",
            "fingerprint": "GRAVITY_FALLS_S1_D1:9144448",
        },
    }

    with patch.object(dm, "get_disc_fingerprint", return_value="JURASSIC_PARK_DOM:92414208"):
        match = dm.get_completed_disc_match("/dev/sr7", "JURASSIC_PARK_DOM")
        assert match is not None
        assert match["job_id"] == "bc6d9f5b"

    with patch.object(dm, "get_disc_fingerprint", return_value="DISC:9144448"):
        match = dm.get_completed_disc_match("/dev/sr5", "DISC")
        assert match is not None
        assert match["job_id"] == "f4b96acb"

    # Same sector count but distinct disc label must NOT falsely match
    with patch.object(dm, "get_disc_fingerprint", return_value="GRAVITY_FALLS_S2_D1:9144448"):
        assert dm.get_completed_disc_match("/dev/sr6", "GRAVITY_FALLS_S2_D1") is None

    # Same volume label with a DIFFERENT sector count (studio duplicate label, e.g. Zim D3 vs D5)
    dm._completed_disc_fingerprints["ZIM VOL 02 DISC 03:16378304"] = {
        "job_id": "38ecfe6e",
        "disc_label": "Zim Vol 02 Disc 03",
        "fingerprint": "ZIM VOL 02 DISC 03:16378304",
    }
    with patch.object(dm, "get_disc_fingerprint", return_value="ZIM VOL 02 DISC 03:16310976"):
        assert dm.get_completed_disc_match("/dev/sr8", "Zim Vol 02 Disc 03") is None
        assert dm.has_distinct_completed_fingerprint("/dev/sr8", "Zim Vol 02 Disc 03") is True
    with patch.object(dm, "get_disc_fingerprint", return_value="ZIM VOL 02 DISC 03:16378304"):
        assert dm.get_completed_disc_match("/dev/sr3", "Zim Vol 02 Disc 03") is not None
        assert dm.has_distinct_completed_fingerprint("/dev/sr3", "Zim Vol 02 Disc 03") is False
    assert dm.get_fingerprint_for_job("38ecfe6e") == "ZIM VOL 02 DISC 03:16378304"
    assert dm.get_fingerprint_for_job("missing") is None


def test_load_completed_fingerprints_from_disk(tmp_path):
    """Ensures persisted fingerprints on disk load cleanly for job lookups."""
    import json
    from pathlib import Path
    fp_path = tmp_path / "completed_disc_fingerprints.json"
    fp_path.write_text(json.dumps({
        "ZIM VOL 02 DISC 03:16310976": {
            "job_id": "d0cc862c",
            "disc_label": "Zim Vol 02 Disc 03",
            "fingerprint": "ZIM VOL 02 DISC 03:16310976",
        }
    }))
    dm = DriveManager.__new__(DriveManager)
    dm._completed_disc_fingerprints = {}
    real_path = Path
    with patch(
        "backend.core.drive_manager.Path",
        side_effect=lambda p: fp_path if str(p) == "/config/completed_disc_fingerprints.json" else real_path(p),
    ):
        assert dm.get_fingerprint_for_job("d0cc862c") == "ZIM VOL 02 DISC 03:16310976"


def test_eject_cancels_ripper_and_is_drive_ejected_detects_open_or_cooldown():
    import time
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.api.main import app, drive_manager, ripper, _is_drive_ejected

    client = TestClient(app)
    with patch.object(api_main, "active_pipeline_drives", {"/dev/sr7"}), \
         patch.object(drive_manager, "clear_drive_error") as mock_clear, \
         patch.object(ripper, "cancel", new=AsyncMock()) as mock_cancel, \
         patch.object(drive_manager, "unlock_and_eject", return_value=True) as mock_eject:
        res = client.post("/api/drive/eject", json={"device_path": "/dev/sr7"})
        assert res.status_code == 200
        assert res.json()["success"] is True
        mock_clear.assert_called_once_with("/dev/sr7")
        mock_cancel.assert_awaited_once_with("/dev/sr7")
        mock_eject.assert_called_once_with("/dev/sr7")

    with patch.dict(drive_manager._eject_cooldown, {"/dev/sr7": time.time() + 10.0}, clear=False):
        assert _is_drive_ejected("/dev/sr7") is True

    with patch.dict(drive_manager._eject_cooldown, {"/dev/sr7": 0.0}, clear=False), \
         patch.object(drive_manager, "get_hardware_status", return_value=(DriveState.TRAY_OPEN, None, None)):
        assert _is_drive_ejected("/dev/sr7") is True

    with patch.dict(drive_manager._eject_cooldown, {"/dev/sr7": 0.0}, clear=False), \
         patch.object(drive_manager, "get_hardware_status", return_value=(DriveState.DISC_DETECTED, "DISC", "BD")):
        assert _is_drive_ejected("/dev/sr7") is False


def test_poll_loop_removes_powered_off_drives_and_recovers_from_timeout():
    import asyncio
    from backend.api.schemas import DriveInfo

    dm = DriveManager()
    dm._drives = {
        "/dev/sr0": DriveInfo(device_path="/dev/sr0", state=DriveState.EMPTY.value),
        "/dev/sr7": DriveInfo(device_path="/dev/sr7", state=DriveState.EMPTY.value),
    }

    async def run_one_iteration():
        async def fake_sleep(_sec):
            dm._running = False

        def fake_scan():
            dm._drives.pop("/dev/sr0", None)
            return list(dm._drives.values())

        with patch("backend.core.drive_manager.glob.glob", return_value=["/dev/sr7"]), \
             patch.object(dm, "scan_drives", side_effect=fake_scan) as mock_scan, \
             patch("backend.core.drive_manager.os.path.exists", side_effect=lambda p: p == "/dev/sr7"), \
             patch.object(dm, "get_hardware_status", return_value=(DriveState.EMPTY, None, None)), \
             patch("backend.core.drive_manager.asyncio.sleep", side_effect=fake_sleep):
            await dm.poll_loop()
            assert mock_scan.called
            assert "/dev/sr0" not in dm._drives
            assert "/dev/sr7" in dm._drives

    asyncio.run(run_one_iteration())

    # Verify TimeoutError on hardware poll does not wedge poll_loop
    dm2 = DriveManager()
    dm2._drives = {"/dev/sr0": DriveInfo(device_path="/dev/sr0", state=DriveState.EMPTY.value)}

    async def run_timeout_iteration():
        polls = 0
        orig_wait_for = asyncio.wait_for

        async def fake_sleep(_sec):
            dm2._running = False

        async def fake_wait_for(coro, timeout=None):
            nonlocal polls
            polls += 1
            if hasattr(coro, "close"):
                coro.close()
            raise asyncio.TimeoutError()

        with patch("backend.core.drive_manager.glob.glob", return_value=["/dev/sr0"]), \
             patch("backend.core.drive_manager.os.path.exists", return_value=True), \
             patch.object(dm2, "get_hardware_status", return_value=(DriveState.EMPTY, None, None)), \
             patch("backend.core.drive_manager.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("backend.core.drive_manager.asyncio.sleep", side_effect=fake_sleep):
            await dm2.poll_loop()
            assert polls == 1

    asyncio.run(run_timeout_iteration())


def test_set_drive_read_speed_uses_dvd_base_in_bd_drive():
    from backend.api.schemas import DriveInfo

    dm = DriveManager(default_device="/dev/sr6")
    dm._drives = {
        "/dev/sr6": DriveInfo(
            device_path="/dev/sr6",
            model="HL-DT-ST BD-RE  BH16NS40",
            state=DriveState.DISC_DETECTED.value,
            disc_type="DVD",
        ),
        "/dev/sr8": DriveInfo(
            device_path="/dev/sr8",
            model="PIONEER BD-RW  BDR-XD08U",
            state=DriveState.DISC_DETECTED.value,
            disc_type="BD",
        ),
    }

    with patch("backend.core.drive_manager.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)

        # DVD inside BD drive uses 1385 KB/s base: 2x -> 2770 KB/s (0x0ad2)
        assert dm.set_drive_read_speed("/dev/sr6", 2) is True
        dvd_cmd = mock_run.call_args_list[0][0][0]
        assert dvd_cmd[2:6] == ["bb", "00", "0a", "d2"]

        # BD inside BD drive uses 4495 KB/s base: 2x -> 8990 KB/s (0x231e)
        assert dm.set_drive_read_speed("/dev/sr8", 2) is True
        bd_cmd = mock_run.call_args_list[1][0][0]
        assert bd_cmd[2:6] == ["bb", "00", "23", "1e"]


def test_detect_drive_capabilities():
    assert DriveManager.detect_drive_capabilities("HL-DT-ST DVD+-RW GH82N") == ["DVD"]
    assert DriveManager.detect_drive_capabilities("TSSTcorp DVD-ROM TS-H353C") == ["DVD"]
    assert DriveManager.detect_drive_capabilities("PIONEER BD-RW BDR-209D") == ["DVD", "BD"]
    assert DriveManager.detect_drive_capabilities("HL-DT-ST BD-RE  WH16NS60") == ["DVD", "BD", "4K"]
    assert DriveManager.detect_drive_capabilities("HL-DT-ST BD-RE  BH16NS40") == ["DVD", "BD", "4K"]
    assert DriveManager.detect_drive_capabilities("PIONEER BD-RW  BDR-XD08U") == ["DVD", "BD", "4K"]
    assert DriveManager.detect_drive_capabilities("Optical Drive", disc_type="4K") == ["DVD", "BD", "4K"]


def test_get_disc_fingerprint_uses_live_blkgetsize64_and_ignores_stale_sysfs():
    import errno
    import os
    import struct
    from backend.core.drive_manager import BLKGETSIZE64, CDROM_DRIVE_STATUS, CDS_DISC_OK, CDS_NO_DISC

    dm = DriveManager(default_device="/dev/sr4")
    dm._completed_disc_fingerprints["AB_D4:15107712"] = {
        "job_id": "d93e52f0",
        "disc_label": "AB_D4",
        "fingerprint": "AB_D4:15107712",
    }

    # 1. Valid loaded disc returns exact BLKGETSIZE64 sector count
    opened_flags: list[int] = []

    def fake_open_ok(path, flags, *args):
        opened_flags.append(flags)
        return 10 if (flags & os.O_NONBLOCK) else 11

    def fake_ioctl_ok(fd, request, arg):
        if request == CDROM_DRIVE_STATUS:
            return CDS_DISC_OK
        if request == BLKGETSIZE64:
            return struct.pack("Q", 15107712 * 512)
        raise AssertionError(f"Unexpected ioctl {request}")

    with patch("backend.core.drive_manager.os.open", side_effect=fake_open_ok), \
         patch("backend.core.drive_manager.os.close"), \
         patch("backend.core.drive_manager.fcntl.ioctl", side_effect=fake_ioctl_ok):
        assert dm.get_disc_fingerprint("/dev/sr4", "AB_D4") == "AB_D4:15107712"
        assert opened_flags == [os.O_RDONLY | os.O_NONBLOCK, os.O_RDONLY]

    # 2. Stale sysfs with ENOMEDIUM on blocking open must return None and NOT match previous AB_D4 disc
    def fake_open_nomedium(path, flags, *args):
        if flags & os.O_NONBLOCK:
            return 10
        raise OSError(errno.ENOMEDIUM, "No medium found")

    with patch("backend.core.drive_manager.os.open", side_effect=fake_open_nomedium), \
         patch("backend.core.drive_manager.os.close"), \
         patch("backend.core.drive_manager.fcntl.ioctl", return_value=CDS_DISC_OK), \
         patch.object(dm, "_load_completed_fingerprints"):
        assert dm.get_disc_fingerprint("/dev/sr4", "DISC") is None
        assert dm.get_completed_disc_match("/dev/sr4", "DISC") is None

    # 3. Empty/open tray returns None immediately without calling blocking os.open
    open_calls: list[int] = []

    def fake_open_empty(path, flags, *args):
        open_calls.append(flags)
        if not (flags & os.O_NONBLOCK):
            raise AssertionError("Blocking open should not run when drive status is CDS_NO_DISC")
        return 10

    with patch("backend.core.drive_manager.os.open", side_effect=fake_open_empty), \
         patch("backend.core.drive_manager.os.close"), \
         patch("backend.core.drive_manager.fcntl.ioctl", return_value=CDS_NO_DISC):
        assert dm.get_disc_fingerprint("/dev/sr4", "DISC") is None
        assert open_calls == [os.O_RDONLY | os.O_NONBLOCK]


def test_is_placeholder_disc_label_and_skip_label_only_history():
    from backend.api import main as api_main
    from backend.services.pipeline import _should_skip_label_only_history

    assert DriveManager.is_placeholder_disc_label("DISC") is True
    assert DriveManager.is_placeholder_disc_label("DVD_VIDEO") is True
    assert DriveManager.is_placeholder_disc_label("BD-ROM") is True
    assert DriveManager.is_placeholder_disc_label("") is True
    assert DriveManager.is_placeholder_disc_label(None) is True
    assert DriveManager.is_placeholder_disc_label("BATTERIES_NOT_INCLUDED") is False
    assert DriveManager.is_placeholder_disc_label("VOYAGER_S6D2") is False

    dm = api_main.drive_manager
    with patch.object(dm, "has_distinct_completed_fingerprint", return_value=False), \
         patch.object(dm, "get_disc_fingerprint", return_value=None):
        assert _should_skip_label_only_history("/dev/sr6", "DISC") is True
        assert _should_skip_label_only_history("/dev/sr6", "DVD_VIDEO") is True
        assert _should_skip_label_only_history("/dev/sr6", "BLADE_RUNNER") is False


def test_fetch_drive_serials_uses_noscan():
    dm = DriveManager(default_device="/dev/sr0")
    mock_res = MagicMock(returncode=0, stdout='DRV:0,0,999,0,"DVD-ROM VENDOR MODEL D.02 ABC12345","","/dev/sr0"\n')
    with patch("shutil.which", return_value="/usr/bin/makemkvcon"), \
         patch("subprocess.run", return_value=mock_res) as mock_run:
        serials = dm._fetch_drive_serials()

    cmd = mock_run.call_args[0][0]
    assert "--noscan" in cmd
    assert "disc:9999" in cmd
    assert serials.get("/dev/sr0") == "ABC12345"


def test_identify_and_confirm_drive_title_prefers_movie_on_standalone_bluray():
    import asyncio
    from unittest.mock import AsyncMock, patch
    from backend.api.main import drive_manager, job_store, metadata_fetcher
    from backend.api.schemas import DriveInfo
    from backend.services.pipeline import _identify_and_confirm_drive_title

    # 1. Standalone BD 'THE_MUMMY' matches live-action TMDB movie and does NOT mark bluray_animation
    drv_mv = DriveInfo(
        device_path="/dev/sr7",
        state=DriveState.BUSY.value,
        disc_label="THE_MUMMY",
        disc_type="BD",
        active_job_id="job-mummy-bd",
        active_profile="bluray_live_action",
        profile_confirmed=False,
    )
    tv_search = AsyncMock(return_value={"name": "The Mummy", "is_animated": True, "episodes": []})
    tv_anim = AsyncMock(return_value=True)
    with patch.object(drive_manager, "_drives", {"/dev/sr7": drv_mv}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.dict(metadata_fetcher._cache, {}, clear=False), \
         patch.object(metadata_fetcher, "search_movie", new=AsyncMock(return_value={"title": "The Mummy", "year": 1999, "is_animated": False})), \
         patch.object(metadata_fetcher, "is_show_animated", new=tv_anim), \
         patch.object(metadata_fetcher, "search_show", new=tv_search), \
         patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
         patch.object(job_store, "update_job", new=AsyncMock()):
        asyncio.run(_identify_and_confirm_drive_title("/dev/sr7", "THE_MUMMY", "BD", drive=drv_mv, job_id="job-mummy-bd"))
        assert drv_mv.active_profile == "bluray_live_action"
        assert drv_mv.profile_confirmed is True
        tv_search.assert_not_awaited()
        tv_anim.assert_not_awaited()

    # 2. TV BD 'THE_MUMMY_S1_DISC1' still checks TV catalog and selects bluray_animation
    drv_tv = DriveInfo(
        device_path="/dev/sr6",
        state=DriveState.BUSY.value,
        disc_label="THE_MUMMY_S1_DISC1",
        disc_type="BD",
        active_job_id="job-mummy-tv",
        active_profile="bluray_live_action",
        profile_confirmed=False,
    )
    with patch.object(drive_manager, "_drives", {"/dev/sr6": drv_tv}), \
         patch.object(drive_manager, "_profile_overrides", {}), \
         patch.dict(metadata_fetcher._cache, {}, clear=False), \
         patch.object(metadata_fetcher, "search_movie", new=AsyncMock(return_value={"title": "The Mummy", "year": 1999, "is_animated": False})) as mv_mock, \
         patch.object(metadata_fetcher, "is_show_animated", new=AsyncMock(return_value=True)), \
         patch.object(metadata_fetcher, "search_show", new=AsyncMock(return_value={"name": "The Mummy", "is_animated": True, "episodes": []})), \
         patch("backend.api.main.broadcast_ws", new=AsyncMock()), \
         patch("backend.api.main.emit_log", new=AsyncMock()), \
         patch.object(job_store, "update_job", new=AsyncMock()):
        asyncio.run(_identify_and_confirm_drive_title("/dev/sr6", "THE_MUMMY_S1_DISC1", "BD", drive=drv_tv, job_id="job-mummy-tv"))
        assert drv_tv.active_profile == "bluray_animation"
        assert drv_tv.profile_confirmed is True
        mv_mock.assert_not_awaited()


def test_idle_eject_close_and_pipeline_clear_stale_cancel_flag(tmp_path):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, MagicMock, patch
    from backend.api import main as api_main
    from backend.api.routers.drives import close_drive, eject_drive
    from backend.api.schemas import DriveActionRequest, DriveInfo
    from backend.core.ripper import MakeMKVRipper
    from backend.services.pipeline import run_disc_pipeline

    dev = "/dev/sr7"
    ripper = MakeMKVRipper()
    drv = DriveInfo(
        device_path=dev,
        state=DriveState.EMPTY.value,
        disc_label="LEGEND_OF_ZORRO",
        disc_type="BD",
    )

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "close_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))

        # 1. Idle eject must NOT leave a stale cancel flag behind
        ripper._cancelled_devices.add(dev)
        asyncio.run(eject_drive(DriveActionRequest(device_path=dev)))
        assert ripper.is_cancelled(dev) is False

        # 2. Eject while pipeline is active DOES mark device cancelled
        api_main.active_pipeline_drives.add(dev)
        asyncio.run(eject_drive(DriveActionRequest(device_path=dev)))
        assert ripper.is_cancelled(dev) is True
        api_main.active_pipeline_drives.clear()

        # 3. Close tray clears any leftover cancel flag
        ripper._cancelled_devices.add(dev)
        asyncio.run(close_drive(DriveActionRequest(device_path=dev)))
        assert ripper.is_cancelled(dev) is False

        # 4. Eject with an active ripper subprocess also marks device cancelled
        ripper._active_processes[dev] = MagicMock()
        cancel_spy = AsyncMock(side_effect=lambda d=None: ripper._cancelled_devices.add(d))
        with patch.object(ripper, "cancel", new=cancel_spy):
            asyncio.run(eject_drive(DriveActionRequest(device_path=dev)))
            cancel_spy.assert_awaited_once_with(dev)
            assert ripper.is_cancelled(dev) is True
        ripper._active_processes.clear()

    # 5. run_disc_pipeline clears any pre-existing stale cancel flag before attempt 1
    ripper._cancelled_devices.add(dev)
    mock_mkv = tmp_path / "title_t00.mkv"
    mock_mkv.write_bytes(b"\x00" * 1024)
    rip_disc_mock = AsyncMock(return_value=[mock_mkv])

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-zorro"))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc"))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Legend of Zorro", None, None)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=False)))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_disc_mock))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=lambda coro, **kw: coro.close() if hasattr(coro, "close") else None))
        asyncio.run(run_disc_pipeline("LEGEND_OF_ZORRO", "BD", dev))

    rip_disc_mock.assert_awaited_once()
    assert ripper.is_cancelled(dev) is False


def test_pipeline_open_timeout_retry_preserves_speed_and_labels_attempt(tmp_path):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, patch
    from backend.api import main as api_main
    from backend.api.schemas import DriveInfo
    from backend.core.ripper import MakeMKVRipper
    from backend.services.pipeline import run_disc_pipeline

    dev = "/dev/sr0"
    ripper = MakeMKVRipper()
    drv = DriveInfo(
        device_path=dev,
        state=DriveState.EMPTY.value,
        disc_label="REGULAR_SHOW_S1D1",
        disc_type="DVD",
    )
    mock_mkv = tmp_path / "title_t00.mkv"
    mock_mkv.write_bytes(b"\x00" * 1024)

    attempt_counter = [0]
    speed_calls: list[int] = []
    ws_events: list[tuple[str, dict]] = []

    async def fake_rip_disc(*, progress_callback=None, **_kwargs):
        attempt_counter[0] += 1
        if attempt_counter[0] == 1:
            raise RuntimeError(
                f"MakeMKV stalled on {dev}: Opening disc exceeded 600s at 0.0% "
                "during 'Analyzing seamless segments' with no titles written."
            )
        if progress_callback:
            progress_callback(0.0, "Analyzing seamless segments (120 MB read)...", None)
        return [mock_mkv]

    async def capture_ws(event, payload):
        if event == "job_progress":
            ws_events.append((event, payload))

    def capture_spawn(coro, **_kw):
        if asyncio.iscoroutine(coro):
            return asyncio.get_running_loop().create_task(coro)
        return None

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "max_read_speed", 0))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-rs1"))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", side_effect=lambda _d, s: speed_calls.append(s) or True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc"))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 1, 1)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
        stack.enter_context(patch("backend.services.pipeline.process_ripped_tracks", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", side_effect=capture_ws))
        stack.enter_context(patch.object(ripper, "rip_disc", side_effect=fake_rip_disc))
        stack.enter_context(patch("backend.services.pipeline.asyncio.sleep", new=AsyncMock()))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=capture_spawn))
        asyncio.run(run_disc_pipeline("REGULAR_SHOW_S1D1", "DVD", dev))

    assert attempt_counter[0] == 2
    # Attempt 1 (0), Attempt 2 open-timeout retry (0, NOT throttled to 8x), post-rip reset (0), finally (0)
    assert all(s == 0 for s in speed_calls), f"Expected no speed throttling on open timeout, got {speed_calls}"
    assert any(
        p.get("operation") == "Attempt 2/3: Analyzing seamless segments (120 MB read)..."
        for _ev, p in ws_events
    )


def test_scan_drive_titles_endpoint_for_dvd_and_bluray():
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.api.main import app, drive_manager, ripper, transcoder
    from backend.api.schemas import DriveInfo

    client = TestClient(app)

    # 1. DVD uses HandBrake scan_dvd_titles and detects Play All even with extra featurettes
    dvd_drv = DriveInfo(
        device_path="/dev/sr3",
        state=DriveState.DISC_DETECTED.value,
        disc_label="REGULAR_SHOW_S1D1",
        disc_type="DVD",
    )
    scanned_dvd = [
        {"index": 1, "name": "Title 1", "duration_seconds": 8163, "chapters": 12, "no_dvdnav": True},
        {"index": 2, "name": "Title 2", "duration_seconds": 680, "chapters": 3, "no_dvdnav": True},
        {"index": 3, "name": "Title 3", "duration_seconds": 681, "chapters": 3, "no_dvdnav": True},
        {"index": 4, "name": "Title 4", "duration_seconds": 681, "chapters": 3, "no_dvdnav": True},
        {"index": 5, "name": "Title 5", "duration_seconds": 680, "chapters": 3, "no_dvdnav": True},
        {"index": 6, "name": "Title 6", "duration_seconds": 681, "chapters": 3, "no_dvdnav": True},
        {"index": 7, "name": "Title 7", "duration_seconds": 679, "chapters": 3, "no_dvdnav": True},
        {"index": 8, "name": "Title 8", "duration_seconds": 682, "chapters": 3, "no_dvdnav": True},
        {"index": 9, "name": "Title 9", "duration_seconds": 681, "chapters": 3, "no_dvdnav": True},
        {"index": 10, "name": "Title 10", "duration_seconds": 679, "chapters": 3, "no_dvdnav": True},
        {"index": 11, "name": "Title 11", "duration_seconds": 680, "chapters": 3, "no_dvdnav": True},
        {"index": 12, "name": "Title 12", "duration_seconds": 680, "chapters": 3, "no_dvdnav": True},
        {"index": 13, "name": "Title 13", "duration_seconds": 680, "chapters": 3, "no_dvdnav": True},
        {"index": 17, "name": "Title 17", "duration_seconds": 478, "chapters": 1, "no_dvdnav": True},
    ]
    slow_scan = AsyncMock(return_value=scanned_dvd)
    with patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(drive_manager, "_drives", {"/dev/sr3": dvd_drv}), \
         patch.object(drive_manager, "ensure_dvd_region", return_value=True) as mock_region, \
         patch.object(transcoder, "scan_dvd_titles_fast", new=AsyncMock(return_value=scanned_dvd)), \
         patch.object(transcoder, "scan_dvd_titles", new=slow_scan):
        res = client.get("/api/drive/titles?device_path=/dev/sr3")

    assert res.status_code == 200
    slow_scan.assert_not_awaited()
    mock_region.assert_not_called()
    body = res.json()
    assert body["backend"] == "handbrake"
    assert body["titles"][0]["is_play_all"] is True
    assert all(t["is_play_all"] is False for t in body["titles"][1:])

    # 1b. DVD falls back to scan_dvd_titles if scan_dvd_titles_fast returns empty
    with patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(drive_manager, "_drives", {"/dev/sr3": dvd_drv}), \
         patch.object(drive_manager, "ensure_dvd_region", return_value=True) as mock_region_fb, \
         patch.object(transcoder, "scan_dvd_titles_fast", new=AsyncMock(return_value=[])), \
         patch.object(transcoder, "scan_dvd_titles", new=AsyncMock(return_value=scanned_dvd)) as slow_fb:
        res_fb = client.get("/api/drive/titles?device_path=/dev/sr3")

    assert res_fb.status_code == 200
    mock_region_fb.assert_called_once_with("/dev/sr3", 1)
    slow_fb.assert_awaited_once()

    # 2. Blu-ray uses MakeMKV get_disc_info
    bd_drv = DriveInfo(
        device_path="/dev/sr7",
        state=DriveState.DISC_DETECTED.value,
        disc_label="LEGEND_OF_ZORRO",
        disc_type="BD",
    )
    bd_info = {
        "titles": [
            {"index": 0, "name": "Legend of Zorro", "duration_seconds": 7827, "chapters": 28, "size": "28.4 GB", "source_file": "00001.mpls"},
            {"index": 1, "name": "Bonus", "duration_seconds": 2400, "chapters": 5, "size": "4.1 GB", "source_file": "00002.mpls"},
        ]
    }
    with patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(drive_manager, "_drives", {"/dev/sr7": bd_drv}), \
         patch.object(ripper, "get_disc_info", new=AsyncMock(return_value=bd_info)):
        res_bd = client.get("/api/drive/titles?device_path=/dev/sr7")

    assert res_bd.status_code == 200
    body_bd = res_bd.json()
    assert body_bd["backend"] == "makemkv"
    assert len(body_bd["titles"]) == 2
    assert body_bd["titles"][0]["source_file"] == "00001.mpls"


def test_pipeline_selective_titles_handbrake_skips_boxset_and_fingerprint(tmp_path):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, MagicMock
    from backend.api import main as api_main
    from backend.api.schemas import DriveInfo
    from backend.core.ripper import MakeMKVRipper
    from backend.services.pipeline import run_disc_pipeline

    dev = "/dev/sr3"
    ripper = MakeMKVRipper()
    drv = DriveInfo(
        device_path=dev,
        state=DriveState.DISC_DETECTED.value,
        disc_label="REGULAR SHOW SEASON 1 DISC 1",
        disc_type="DVD",
    )
    selected_mkv = tmp_path / "raw" / "sel" / "selected_t04.mkv"
    selected_mkv.parent.mkdir(parents=True, exist_ok=True)
    selected_mkv.write_bytes(b"\x00" * 1024)

    rip_disc_mock = AsyncMock()
    hb_rip_mock = AsyncMock(return_value=[selected_mkv])
    boxset_mock = AsyncMock()
    record_fp_mock = MagicMock()
    process_mock = AsyncMock()

    def capture_spawn(coro, **_kw):
        if asyncio.iscoroutine(coro):
            return asyncio.get_running_loop().create_task(coro)
        return None

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "max_read_speed", 0))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-rs1"))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc", new=record_fp_mock))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 1, 1)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
        stack.enter_context(patch("backend.services.pipeline._validate_or_salvage_boxset_rip", new=boxset_mock))
        stack.enter_context(patch("backend.services.pipeline.process_ripped_tracks", new=process_mock))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_disc_mock))
        stack.enter_context(patch.object(api_main.transcoder, "rip_dvd_titles", new=hb_rip_mock))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=capture_spawn))
        asyncio.run(run_disc_pipeline("REGULAR SHOW SEASON 1 DISC 1", "DVD", dev, selected_titles=[4], title_backend="handbrake"))

    rip_disc_mock.assert_not_awaited()
    hb_rip_mock.assert_awaited_once()
    assert hb_rip_mock.call_args.kwargs["target_titles"] == [{"index": 4, "output_name": "selected_t04.mkv", "no_dvdnav": False}]
    boxset_mock.assert_not_awaited()
    record_fp_mock.assert_not_called()
    process_mock.assert_awaited_once()
    assert process_mock.call_args.kwargs["salvaged_filenames"] == {"selected_t04.mkv"}
    assert process_mock.call_args.kwargs["is_selective"] is True


def test_scan_drive_titles_hba_dvd_routes_to_makemkv_and_fallback():
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from backend.api import main as api_main
    from backend.api.main import app, drive_manager, ripper, transcoder
    from backend.api.schemas import DriveInfo

    client = TestClient(app)
    hba_drv = DriveInfo(
        device_path="/dev/sr5",
        state=DriveState.DISC_DETECTED.value,
        disc_label="REGULAR_SHOW_SEASON_4_DISC_2",
        disc_type="DVD",
    )
    mkv_info = {
        "titles": [
            {"index": 0, "name": "Play All", "duration_seconds": 2737, "chapters": 12, "size": "4.8 GB", "filename": "E1_t00.mkv"},
            {"index": 3, "name": "Title 4", "duration_seconds": 684, "chapters": 0, "size": "424 MB", "filename": "C3_t03.mkv"},
            {"index": 4, "name": "Title 5", "duration_seconds": 685, "chapters": 0, "size": "425 MB", "filename": "C4_t04.mkv"},
            {"index": 11, "name": "Title 12", "duration_seconds": 684, "chapters": 0, "size": "424 MB", "filename": "D5_t11.mkv"},
            {"index": 12, "name": "Title 13", "duration_seconds": 684, "chapters": 0, "size": "424 MB", "filename": "D6_t12.mkv"},
        ]
    }
    fast_scan = AsyncMock(return_value=[{"index": 1, "name": "Title 1", "duration_seconds": 684, "chapters": 0}])

    with patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(drive_manager, "_drives", {"/dev/sr5": hba_drv}), \
         patch.object(transcoder.salvage_ripper, "_needs_scsi_css_unlock", return_value=True), \
         patch.object(ripper, "get_disc_info", new=AsyncMock(return_value=mkv_info)), \
         patch.object(transcoder, "scan_dvd_titles_fast", new=fast_scan):
        res = client.get("/api/drive/titles?device_path=/dev/sr5")

    assert res.status_code == 200
    body = res.json()
    assert body["backend"] == "makemkv"
    fast_scan.assert_not_awaited()
    assert [t["filename"] for t in body["titles"]] == ["E1_t00.mkv", "C3_t03.mkv", "C4_t04.mkv", "D5_t11.mkv", "D6_t12.mkv"]
    assert body["titles"][0]["is_play_all"] is True

    # Falls back to lsdvd/handbrake if MakeMKV returns no titles
    with patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(drive_manager, "_drives", {"/dev/sr5": hba_drv}), \
         patch.object(transcoder.salvage_ripper, "_needs_scsi_css_unlock", return_value=True), \
         patch.object(ripper, "get_disc_info", new=AsyncMock(return_value={"titles": []})), \
         patch.object(transcoder, "scan_dvd_titles_fast", new=fast_scan):
        res_fb = client.get("/api/drive/titles?device_path=/dev/sr5")

    assert res_fb.status_code == 200
    assert res_fb.json()["backend"] == "handbrake"
    fast_scan.assert_awaited_once()


def test_pipeline_selective_hba_dvd_uses_makemkv_and_preserves_selected_tracks(tmp_path):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, MagicMock
    from backend.api import main as api_main
    from backend.api.schemas import DriveInfo
    from backend.core.ripper import MakeMKVRipper
    from backend.services.pipeline import process_ripped_tracks, run_disc_pipeline

    dev = "/dev/sr5"
    ripper = MakeMKVRipper()
    drv = DriveInfo(
        device_path=dev,
        state=DriveState.DISC_DETECTED.value,
        disc_label="REGULAR_SHOW_SEASON_4_DISC_2",
        disc_type="DVD",
    )
    sel_dir = tmp_path / "raw" / "hba_sel"
    sel_dir.mkdir(parents=True, exist_ok=True)
    f_c3 = sel_dir / "C3_t03.mkv"
    f_c4 = sel_dir / "C4_t04.mkv"
    f_d6 = sel_dir / "D6_t12.mkv"
    for fp in (f_c3, f_c4, f_d6):
        fp.write_bytes(b"\x00" * 1024)

    async def fake_rip_disc(**kwargs):
        return [{"3": f_c3, "4": f_c4, "12": f_d6}[kwargs["title_spec"]]]

    rip_disc_mock = AsyncMock(side_effect=fake_rip_disc)
    hb_rip_mock = AsyncMock()
    process_mock = AsyncMock()

    def capture_spawn(coro, **_kw):
        if asyncio.iscoroutine(coro):
            return asyncio.get_running_loop().create_task(coro)
        return None

    with ExitStack() as stack:
        stack.enter_context(patch.object(api_main, "ripper", ripper))
        stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
        stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
        stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
        stack.enter_context(patch.object(api_main.settings, "max_read_speed", 0))
        stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
        stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-rs4d2"))
        stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
        stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc", new=MagicMock()))
        stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
        stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
        stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 4, 2)))
        stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
        stack.enter_context(patch("backend.services.pipeline.process_ripped_tracks", new=process_mock))
        stack.enter_context(patch.object(api_main.job_store, "create_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "update_job", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
        stack.enter_context(patch.object(api_main.job_store, "get_staged_tracks", new=AsyncMock(return_value=[])))
        stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
        stack.enter_context(patch.object(api_main, "broadcast_ws", new=AsyncMock()))
        stack.enter_context(patch.object(ripper, "rip_disc", new=rip_disc_mock))
        stack.enter_context(patch.object(api_main.transcoder, "rip_dvd_titles", new=hb_rip_mock))
        stack.enter_context(patch.object(api_main.transcoder.salvage_ripper, "_needs_scsi_css_unlock", return_value=True))
        stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=capture_spawn))
        asyncio.run(run_disc_pipeline("REGULAR_SHOW_SEASON_4_DISC_2", "DVD", dev, selected_titles=[3, 4, 12], title_backend=None))

    hb_rip_mock.assert_not_awaited()
    assert [c.kwargs["title_spec"] for c in rip_disc_mock.call_args_list] == ["3", "4", "12"]
    assert process_mock.call_args.kwargs["is_selective"] is True

    # Verify process_ripped_tracks(..., is_selective=True) stages all selected files even if flagged as dup cut / extra
    from backend.core.job_store import JobStore

    async def verify_selective_staging():
        job_id = "sel_preserve_1"
        raw_dir = tmp_path / "raw" / "sel_preserve_1_RS4D2"
        raw_dir.mkdir(parents=True, exist_ok=True)
        for name in ("C3_t03.mkv", "C4_t04.mkv", "D6_t12.mkv"):
            (raw_dir / name).write_bytes(b"\x00" * 1024)
        local_store = JobStore(tmp_path / "sel_preserve.db")
        await local_store.init_db()
        await local_store.create_job(job_id=job_id, disc_label="REGULAR_SHOW_SEASON_4_DISC_2", disc_type="DVD", device=dev)

        dup_catalog = [
            {"track_id": f"{job_id}_t04", "canonical_show": "Regular Show", "canonical_season": 4, "canonical_episode": 16, "canonical_title": "Quips", "confidence": 0.9, "reasoning": "catalog"},
            {"track_id": f"{job_id}_t05", "canonical_show": "Regular Show", "canonical_season": 4, "canonical_episode": None, "canonical_title": "Special Feature 5", "confidence": 0.95, "reasoning": "short extra"},
            {"track_id": f"{job_id}_t13", "canonical_show": "Regular Show", "canonical_season": 4, "canonical_episode": None, "canonical_title": "Duplicate Play-All Track (D6_t12.mkv)", "is_duplicate_cut": True, "confidence": 0.99, "reasoning": "Duplicate DVD title cut"},
        ]

        orig_staging = api_main.settings.staging_dir
        orig_transcode = api_main.settings.transcode_enabled
        orig_triage = api_main.settings.pre_transcode_ai_triage
        orig_excl = api_main.settings.exclude_extras
        orig_review = api_main.settings.review_mode
        try:
            api_main.settings.staging_dir = tmp_path / "staging"
            api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
            api_main.settings.transcode_enabled = False
            api_main.settings.pre_transcode_ai_triage = False
            api_main.settings.exclude_extras = True
            api_main.settings.review_mode = True
            with ExitStack() as stack:
                stack.enter_context(patch.object(api_main, "job_store", local_store))
                stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=684))
                stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 720, "height": 480}]}))
                stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 4, 2)))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new_callable=AsyncMock, return_value=[]))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "Regular Show", "year": 2010}))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "map_disc_tracks_deterministically", return_value=dup_catalog))
                stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
                await process_ripped_tracks(job_id, "REGULAR_SHOW_SEASON_4_DISC_2", "DVD", raw_dir, device_path=dev, is_selective=True)
        finally:
            api_main.settings.staging_dir = orig_staging
            api_main.settings.transcode_enabled = orig_transcode
            api_main.settings.pre_transcode_ai_triage = orig_triage
            api_main.settings.exclude_extras = orig_excl
            api_main.settings.review_mode = orig_review

        saved = await local_store.get_tracks_for_job(job_id)
        assert len(saved) == 3
        assert all(t["status"] == "staged" for t in saved)

    asyncio.run(verify_selective_staging())


def test_pipeline_selective_makemkv_progress_callback_with_speed_args(tmp_path):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, MagicMock
    from backend.api import main as api_main
    from backend.api.schemas import DriveInfo
    from backend.core.job_store import JobStore
    from backend.core.ripper import MakeMKVRipper
    from backend.services.pipeline import run_disc_pipeline

    async def verify_progress_callback():
        dev = "/dev/sr5"
        ripper = MakeMKVRipper()
        drv = DriveInfo(
            device_path=dev,
            state=DriveState.DISC_DETECTED.value,
            disc_label="REGULAR_SHOW_SEASON_4_DISC_2",
            disc_type="DVD",
        )
        local_store = JobStore(tmp_path / "sel_prog.db")
        await local_store.init_db()
        out_mkv = tmp_path / "raw" / "sel_mkv" / "C3_t03.mkv"
        out_mkv.parent.mkdir(parents=True, exist_ok=True)
        out_mkv.write_bytes(b"\x00" * 1024)

        async def fake_rip_disc(*, progress_callback=None, **_kwargs):
            assert progress_callback is not None
            progress_callback(50.0, "Saving...", 10, 8.2, 5.9)
            return [out_mkv]

        process_mock = AsyncMock()
        ws_mock = AsyncMock()
        def capture_spawn(coro, **_kw):
            if asyncio.iscoroutine(coro):
                return asyncio.get_running_loop().create_task(coro)
            return None

        with ExitStack() as stack:
            stack.enter_context(patch.object(api_main, "job_store", local_store))
            stack.enter_context(patch.object(api_main, "ripper", ripper))
            stack.enter_context(patch.object(api_main, "active_pipeline_drives", set()))
            stack.enter_context(patch.object(api_main, "_is_drive_ejected", return_value=False))
            stack.enter_context(patch.object(api_main.settings, "staging_dir", tmp_path))
            stack.enter_context(patch.object(api_main.settings, "max_read_speed", 0))
            stack.enter_context(patch.object(api_main.drive_manager, "_drives", {dev: drv}))
            stack.enter_context(patch.object(api_main.drive_manager, "get_disc_fingerprint", return_value="fp-rs4d2"))
            stack.enter_context(patch.object(api_main.drive_manager, "lock_tray", return_value=True))
            stack.enter_context(patch.object(api_main.drive_manager, "unlock_tray", return_value=True))
            stack.enter_context(patch.object(api_main.drive_manager, "set_drive_busy"))
            stack.enter_context(patch.object(api_main.drive_manager, "ensure_dvd_region", return_value=True))
            stack.enter_context(patch.object(api_main.drive_manager, "set_drive_read_speed", return_value=True))
            stack.enter_context(patch.object(api_main.drive_manager, "record_completed_disc", new=MagicMock()))
            stack.enter_context(patch.object(api_main.drive_manager, "unlock_and_eject", return_value=True))
            stack.enter_context(patch.object(api_main.drive_manager, "clear_drive_error"))
            stack.enter_context(patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Regular Show", 4, 2)))
            stack.enter_context(patch("backend.services.pipeline._check_pre_rip_animated", new=AsyncMock(return_value=True)))
            stack.enter_context(patch("backend.services.pipeline._validate_or_salvage_boxset_rip", new=AsyncMock()))
            stack.enter_context(patch("backend.services.pipeline.process_ripped_tracks", new=process_mock))
            stack.enter_context(patch.object(api_main.job_store, "record_drive_rip_result", new=AsyncMock()))
            stack.enter_context(patch.object(api_main, "emit_log", new=AsyncMock()))
            stack.enter_context(patch.object(api_main, "broadcast_ws", new=ws_mock))
            stack.enter_context(patch.object(ripper, "rip_disc", side_effect=fake_rip_disc))
            stack.enter_context(patch("backend.services.pipeline.spawn", side_effect=capture_spawn))
            await run_disc_pipeline(
                "REGULAR_SHOW_SEASON_4_DISC_2",
                "DVD",
                dev,
                selected_titles=[3],
                title_backend="makemkv",
            )

        process_mock.assert_awaited_once()
        progress_msgs = [
            call.args[1] for call in ws_mock.call_args_list
            if call.args and call.args[0] == "job_progress"
        ]
        assert any(msg.get("read_speed_mb") == 8.2 and msg.get("read_speed_multiplier") == 5.9 for msg in progress_msgs)

    asyncio.run(verify_progress_callback())


def _build_udf_sector(tag_id: int, body: bytes = b"") -> bytes:
    """Builds a 2048-byte UDF descriptor sector with a valid ECMA-167 tag checksum."""
    import struct

    buf = bytearray(2048)
    struct.pack_into("<H", buf, 0, tag_id)
    if body:
        buf[16:16 + len(body)] = body
    buf[4] = (sum(buf[0:4]) + sum(buf[5:16])) & 0xFF
    return bytes(buf)


def _encode_udf_dstring(text: str, field_len: int, comp_id: int = 8) -> bytes:
    """Encodes an OSTA Compressed Unicode dstring of fixed field_len."""
    buf = bytearray(field_len)
    if comp_id == 8:
        payload = bytes([8]) + text.encode("latin-1")
    else:
        payload = bytes([16]) + text.encode("utf-16-be")
    buf[:len(payload)] = payload
    buf[-1] = len(payload)
    return bytes(buf)


def _build_optical_image(
    *,
    iso_label: str | None = None,
    udf_lvd_label: str | None = None,
    udf_comp_id: int = 8,
    udf_revision: int = 0x0102,
    mvds_loc: int = 32,
) -> bytes:
    import struct

    total_sectors = max(300, (mvds_loc + 4) if mvds_loc < 65536 else 300)
    img = bytearray(total_sectors * 2048)

    if iso_label is not None:
        pvd = bytearray(2048)
        pvd[0] = 1
        pvd[1:6] = b"CD001"
        pvd[6] = 1
        encoded = iso_label.encode("latin-1")[:32].ljust(32, b" ")
        pvd[40:72] = encoded
        img[16 * 2048:17 * 2048] = pvd

        term = bytearray(2048)
        term[0] = 255
        term[1:6] = b"CD001"
        img[17 * 2048:18 * 2048] = term

    if udf_lvd_label is not None:
        avdp_body = struct.pack("<II", 4 * 2048, mvds_loc)
        img[256 * 2048:257 * 2048] = _build_udf_sector(2, avdp_body)

        if 1 <= mvds_loc < 65536:
            lvd_body = bytearray(2032)
            # Logical Volume Identifier sits at sector offset 84..211 (body offset 68..195)
            lvd_body[68:196] = _encode_udf_dstring(udf_lvd_label, 128, comp_id=udf_comp_id)
            # Domain Identifier sits at sector offset 216..247 (body offset 200..231)
            lvd_body[200] = 0
            lvd_body[201:220] = b"*OSTA UDF Compliant"
            struct.pack_into("<H", lvd_body, 224, udf_revision)
            img[mvds_loc * 2048:(mvds_loc + 1) * 2048] = _build_udf_sector(6, bytes(lvd_body))
            img[(mvds_loc + 1) * 2048:(mvds_loc + 2) * 2048] = _build_udf_sector(8)

    return bytes(img)


def test_get_hardware_status_reads_iso9660_pvd_directly_without_blkid():
    import io

    dm = DriveManager(default_device="/dev/sr0")
    dm._drives["/dev/sr0"] = MagicMock(model="MATSHITA DVD-ROM SW410")
    image = _build_optical_image(iso_label="SIMPSONS_S19_D1")

    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("builtins.open", side_effect=lambda *a, **kw: io.BytesIO(image)), \
         patch("subprocess.run") as mock_sub:
        state, label, dtype = dm.get_hardware_status("/dev/sr0")

    assert (state, label, dtype) == (DriveState.DISC_DETECTED, "SIMPSONS_S19_D1", "DVD")
    assert mock_sub.call_count == 0


def test_get_hardware_status_reads_udf_lvd_and_bd_revision_without_blkid():
    import io

    dm = DriveManager(default_device="/dev/sr0")
    dm._drives["/dev/sr0"] = MagicMock(model="HL-DT-ST DVD+-RW GH50N")
    dvd_image = _build_optical_image(
        iso_label="DISC",
        udf_lvd_label="the simpsons s19 d3",
        udf_comp_id=8,
        udf_revision=0x0102,
    )
    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("builtins.open", side_effect=lambda *a, **kw: io.BytesIO(dvd_image)), \
         patch("subprocess.run") as mock_sub:
        state, label, dtype = dm.get_hardware_status("/dev/sr0")
    assert (state, label, dtype) == (DriveState.DISC_DETECTED, "the simpsons s19 d3", "DVD")
    assert mock_sub.call_count == 0

    dm._drives["/dev/sr6"] = MagicMock(model="HL-DT-ST BD-RE WH16NS60")
    bd_image = _build_optical_image(
        iso_label="GENERIC",
        udf_lvd_label="Blade Runner 2049",
        udf_comp_id=16,
        udf_revision=0x0250,
    )
    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("builtins.open", side_effect=lambda *a, **kw: io.BytesIO(bd_image)), \
         patch("subprocess.run") as mock_sub:
        state, label, dtype = dm.get_hardware_status("/dev/sr6")
    assert (state, label, dtype) == (DriveState.DISC_DETECTED, "Blade Runner 2049", "BD")
    assert mock_sub.call_count == 0

    # Out-of-range MVDS location (>= 65536) must be ignored (never seek toward end-of-disc)
    far_image = _build_optical_image(
        iso_label="SAFE_ISO_LABEL",
        udf_lvd_label="SHOULD_NOT_BE_READ",
        udf_comp_id=8,
        udf_revision=0x0102,
        mvds_loc=200000,
    )
    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("builtins.open", side_effect=lambda *a, **kw: io.BytesIO(far_image)), \
         patch("subprocess.run") as mock_sub:
        state, label, dtype = dm.get_hardware_status("/dev/sr0")
    assert (state, label, dtype) == (DriveState.DISC_DETECTED, "SAFE_ISO_LABEL", "DVD")
    assert mock_sub.call_count == 0


def test_get_hardware_status_dvd_drive_never_runs_blkid_probe():
    dm = DriveManager(default_device="/dev/sr0")
    dm._drives["/dev/sr0"] = MagicMock(model="MATSHITA DVD-ROM SW410")

    mock_label = MagicMock(stdout="SIMPSONS_S19_D1\n")
    with patch("os.path.exists", return_value=True), \
         patch("os.open", return_value=99), \
         patch("os.close"), \
         patch("fcntl.ioctl", return_value=4), \
         patch("builtins.open", side_effect=OSError("device read error")), \
         patch("subprocess.run", return_value=mock_label) as mock_sub:
        state, label, dtype = dm.get_hardware_status("/dev/sr0")

    assert (state, label, dtype) == (DriveState.DISC_DETECTED, "SIMPSONS_S19_D1", "DVD")
    assert mock_sub.call_count == 1
    cmd = mock_sub.call_args[0][0]
    assert "-p" not in cmd
    assert cmd[0] == "blkid"


def test_poll_loop_deduplicates_inflight_hardware_polls_and_harvests_completion():
    import asyncio
    import threading
    from backend.api.schemas import DriveInfo

    async def run_test():
        dm = DriveManager(poll_interval=0.01)
        dm._drives = {
            "/dev/sr0": DriveInfo(device_path="/dev/sr0", state=DriveState.TRAY_OPEN.value),
            "/dev/sr1": DriveInfo(device_path="/dev/sr1", state=DriveState.EMPTY.value),
        }

        sr0_release = threading.Event()
        sr0_calls = 0
        sr1_calls = 0
        iteration = 0
        real_wait_for = asyncio.wait_for
        real_sleep = asyncio.sleep

        def fake_hw_status(dev, cached_label=None, cached_type=None):
            nonlocal sr0_calls, sr1_calls
            if dev == "/dev/sr0":
                sr0_calls += 1
                sr0_release.wait(timeout=2.0)
                return DriveState.DISC_DETECTED, "LATE_DISC", "DVD"
            sr1_calls += 1
            return DriveState.DISC_DETECTED, "FAST_DISC", "DVD"

        async def fast_wait_for(aw, timeout=None):
            # Shrink the 12s hardware poll timeout so the test runs in milliseconds
            return await real_wait_for(aw, timeout=0.05 if timeout == 12.0 else timeout)

        async def fake_sleep(_sec):
            nonlocal iteration
            iteration += 1
            if iteration == 2:
                # While sr0 is still blocked, verify no duplicate poll was launched
                assert sr0_calls == 1
                sr0_release.set()
                await real_sleep(0.05)
            elif iteration >= 3:
                dm._running = False

        with patch("backend.core.drive_manager.glob.glob", return_value=["/dev/sr0", "/dev/sr1"]), \
             patch("backend.core.drive_manager.os.path.exists", return_value=True), \
             patch.object(dm, "get_hardware_status", side_effect=fake_hw_status), \
             patch("backend.core.drive_manager.asyncio.wait_for", side_effect=fast_wait_for), \
             patch("backend.core.drive_manager.asyncio.sleep", side_effect=fake_sleep):
            await dm.poll_loop()

        # sr0 was only polled ONCE and its late result was harvested cleanly on iteration 3
        assert sr0_calls == 1
        assert dm._drives["/dev/sr0"].state == DriveState.DISC_DETECTED.value
        assert dm._drives["/dev/sr0"].disc_label == "LATE_DISC"
        assert dm._drives["/dev/sr1"].state == DriveState.DISC_DETECTED.value
        assert dm._drives["/dev/sr1"].disc_label == "FAST_DISC"
        assert sr1_calls >= 1

        # Verify generation bump discards a late stale result from before eject
        dm2 = DriveManager(poll_interval=0.01)
        dm2._drives = {
            "/dev/sr0": DriveInfo(device_path="/dev/sr0", state=DriveState.TRAY_OPEN.value),
        }
        stale_release = threading.Event()
        stale_calls = 0

        def fake_stale_status(dev, cached_label=None, cached_type=None):
            nonlocal stale_calls
            stale_calls += 1
            if stale_calls == 1:
                stale_release.wait(timeout=2.0)
                return DriveState.DISC_DETECTED, "STALE_PRE_EJECT", "DVD"
            return DriveState.TRAY_OPEN, None, None

        iter2 = 0

        async def fake_sleep2(_sec):
            nonlocal iter2
            iter2 += 1
            if iter2 == 1:
                with patch("backend.core.drive_manager.subprocess.run", return_value=MagicMock(returncode=0)):
                    dm2.unlock_and_eject("/dev/sr0")
                dm2._eject_cooldown.pop("/dev/sr0", None)
                stale_release.set()
                await real_sleep(0.05)
            elif iter2 >= 2:
                dm2._running = False

        with patch("backend.core.drive_manager.glob.glob", return_value=["/dev/sr0"]), \
             patch("backend.core.drive_manager.os.path.exists", return_value=True), \
             patch.object(dm2, "get_hardware_status", side_effect=fake_stale_status), \
             patch("backend.core.drive_manager.asyncio.wait_for", side_effect=fast_wait_for), \
             patch("backend.core.drive_manager.asyncio.sleep", side_effect=fake_sleep2):
            await dm2.poll_loop()

        assert dm2._drives["/dev/sr0"].state == DriveState.TRAY_OPEN.value
        assert dm2._drives["/dev/sr0"].disc_label is None
        assert stale_calls == 2

    asyncio.run(run_test())










