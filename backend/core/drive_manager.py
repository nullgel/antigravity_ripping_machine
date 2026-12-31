import asyncio
import csv
import errno
import fcntl
import glob
import io
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from backend.api.schemas import DriveInfo

logger = logging.getLogger("agrm.drive_manager")

# Linux CDROM & block ioctl constants
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS = 0x5327
CDROM_LOCKDOOR = 0x5329
BLKGETSIZE64 = 0x80081272

CDS_NO_INFO = 0
CDS_NO_DISC = 1
CDS_TRAY_OPEN = 2
CDS_DRIVE_NOT_READY = 3
CDS_DISC_OK = 4

# Optional hardware slot and tray label mappings (users customize via Settings / drive_labels)
DEFAULT_TOWER_MAPPINGS: list[dict] = []


class DriveState(str, Enum):
    NO_DRIVE = "no_drive"
    TRAY_OPEN = "tray_open"
    EMPTY = "empty"
    DISC_DETECTED = "disc_detected"
    BUSY = "busy"
    ERROR = "error"


_PLACEHOLDER_DISC_LABELS = frozenset({
    "", "DISC", "DVD", "DVDVIDEO", "DVDROM", "CDROM", "UNKNOWN",
    "UNTITLED", "BD", "BDROM", "BDMV", "BLURAY", "BLURAYDISC", "BDVIDEO",
    "NEW", "VOLUME1", "VOL1", "LOGICALVOLUMEID", "VOLUMEID",
    "MAINMOVIE", "FEATURE", "MYDISC", "MOVIE",
})


_UHD_4K_MODEL_MARKERS = (
    "WH16NS60", "BU40N", "BU50N", "BP60NB10", "WP50NB40",
    "BDR-S12U", "BDR-S13U", "BDR-S13J", "BDR-S13C",
    "BDR-212U", "BDR-212DBK", "BDR-213",
    "BDR-XD07U", "BDR-XD08U", "BDR-XS07U", "BDR-X13U",
    "BRXL-PUV6U3", "BRUHD-PU3",
    "BH16NS40", "BH16NS55", "BH14NS40", "WH16NS40", "WH14NS40",
    "BW-16D1HT", "BW-16D1H-U", "BC-12D2HT", "BP50NB40", "BP55EB40",
    "UHD",
)
_BD_MODEL_MARKERS = (
    "BD", "BDR", "BLU-RAY", "BH16", "BH14", "WH16", "WH14", "BW-16",
    "BP50", "BP55", "BP60", "BU40", "BU50", "WP50", "BC-12", "SBC-06",
    "UH12", "UJ260", "UJ272",
)


class DriveManager:
    """Manages detection, polling, tray locking, and ejection for single or multiple optical drives."""

    def __init__(
        self,
        default_device: str = "/dev/sr0",
        poll_interval: float = 2.0,
        drive_labels: Optional[dict[str, str]] = None,
        drive_order: Optional[list[str]] = None,
    ):
        self.default_device = default_device
        self.poll_interval = poll_interval
        self._drive_labels: dict[str, str] = dict(drive_labels or {})
        self._drive_order: list[str] = self._normalize_drive_order(drive_order)
        self._drives: dict[str, DriveInfo] = {}
        self._running = False
        self._callbacks: list[Callable[[DriveInfo, DriveState, DriveState], None]] = []
        self._legacy_callbacks: list[Callable[[DriveState, Optional[str], Optional[str]], None]] = []
        self._can_close_cache: dict[str, bool] = {}
        self._eject_cooldown: dict[str, float] = {}
        self._busy_timestamps: dict[str, float] = {}
        self._profile_resolver: Optional[Callable[[Optional[str], Optional[str]], Optional[str]]] = None
        self._profile_confirmed_checker: Optional[Callable[[Optional[str], Optional[str]], bool]] = None
        self._profile_overrides: dict[str, str] = {}
        self._completed_disc_fingerprints: dict[str, dict] = {}
        self._drive_last_ripped_fingerprint: dict[str, str] = {}
        self._retry_selections: dict[str, dict] = {}
        self._drive_serials: dict[str, str] = {}
        self._inflight_hardware_polls: dict[str, tuple[asyncio.Future, int]] = {}
        self._poll_generations: dict[str, int] = {}
        self._poll_timeout_last_log: dict[str, float] = {}
        self._fingerprints_file = Path(os.getenv("AGRM_CONFIG_DIR", "/config")) / "completed_disc_fingerprints.json"

        # Initial drive scan
        self.scan_drives()

    @property
    def device_path(self) -> str:
        """Returns the active drive path, defaulting to first loaded or first detected drive."""
        # Check if default device exists
        if self.default_device in self._drives:
            # If default has a disc, prefer it
            if self._drives[self.default_device].state in (DriveState.DISC_DETECTED, DriveState.BUSY):
                return self.default_device

        # Look for any drive with a disc in slot order
        sorted_drives = self.get_drives()
        for drive in sorted_drives:
            if drive.state in (DriveState.DISC_DETECTED, DriveState.BUSY):
                return drive.device_path

        if self.default_device in self._drives:
            return self.default_device

        # Fallback to first discovered in slot order or default string
        if sorted_drives:
            return sorted_drives[0].device_path
        return self.default_device

    @property
    def current_state(self) -> DriveState:
        dev = self.device_path
        if dev in self._drives:
            return DriveState(self._drives[dev].state)
        return DriveState.NO_DRIVE

    @property
    def disc_label(self) -> Optional[str]:
        dev = self.device_path
        if dev in self._drives:
            return self._drives[dev].disc_label
        return None

    @property
    def disc_type(self) -> Optional[str]:
        dev = self.device_path
        if dev in self._drives:
            return self._drives[dev].disc_type
        return None

    def set_profile_resolver(self, resolver: Callable[[Optional[str], Optional[str]], Optional[str]]) -> None:
        """Sets the callback used to dynamically resolve quality profiles for discs."""
        self._profile_resolver = resolver

    def set_profile_confirmed_checker(self, checker: Callable[[Optional[str], Optional[str]], bool]) -> None:
        """Sets the callback used to determine if a disc title was automatically confirmed."""
        self._profile_confirmed_checker = checker

    def set_profile_override(self, device_path: str, profile_id: Optional[str]) -> None:
        """Sets a manual quality profile override for a specific optical drive bay."""
        if not profile_id or profile_id == "auto":
            self._profile_overrides.pop(device_path, None)
        else:
            self._profile_overrides[device_path] = profile_id

        drive = self._drives.get(device_path)
        if drive:
            drive.profile_override = self._profile_overrides.get(device_path)
            if profile_id and profile_id != "auto":
                drive.active_profile = profile_id
                drive.profile_confirmed = True
            elif self._profile_resolver and drive.disc_label:
                try:
                    drive.active_profile = self._profile_resolver(drive.disc_type, drive.disc_label)
                    if getattr(self, "_profile_confirmed_checker", None):
                        drive.profile_confirmed = self._profile_confirmed_checker(drive.disc_label, drive.disc_type)
                except Exception:
                    drive.active_profile = None
            else:
                drive.active_profile = None

    def get_profile_override(self, device_path: str) -> Optional[str]:
        return self._profile_overrides.get(device_path)

    def clear_profile_override(self, device_path: str) -> None:
        self._profile_overrides.pop(device_path, None)
        drive = self._drives.get(device_path)
        if drive:
            drive.profile_override = None
            if self._profile_resolver and drive.disc_label:
                try:
                    drive.active_profile = self._profile_resolver(drive.disc_type, drive.disc_label)
                except Exception:
                    drive.active_profile = None

    def register_state_callback(self, cb: Callable[[DriveState, Optional[str], Optional[str]], None]) -> None:
        """Legacy callback registration (state, label, type)."""
        self._legacy_callbacks.append(cb)

    def register_drive_callback(self, cb: Callable[[DriveInfo, DriveState, DriveState], None]) -> None:
        """Drive-aware callback registration (drive_info, old_state, new_state)."""
        self._callbacks.append(cb)

    def _notify(self, drive: DriveInfo, old_state: DriveState, new_state: DriveState) -> None:
        override = self._profile_overrides.get(drive.device_path)
        drive.profile_override = override
        if override:
            drive.active_profile = override
        elif self._profile_resolver and drive.disc_label and drive.state in (DriveState.DISC_DETECTED.value, DriveState.BUSY.value):
            try:
                drive.active_profile = self._profile_resolver(drive.disc_type, drive.disc_label)
            except Exception:
                drive.active_profile = None
        else:
            drive.active_profile = None

        for cb in self._callbacks:
            try:
                cb(drive, old_state, new_state)
            except Exception as e:
                logger.error("Error in drive callback: %s", e)

        for lcb in self._legacy_callbacks:
            try:
                lcb(new_state, drive.disc_label, drive.disc_type)
            except Exception as e:
                logger.error("Error in legacy drive callback: %s", e)

    def _fetch_drive_serials(self) -> dict[str, str]:
        """Queries MakeMKV to extract hardware serial numbers for all connected optical drives."""
        serials: dict[str, str] = {}
        bin_path = shutil.which("makemkvcon")
        if not bin_path:
            for cand in ("/usr/bin/makemkvcon", "/snap/bin/makemkvcon"):
                if os.path.exists(cand):
                    bin_path = cand
                    break
        if not bin_path:
            return serials

        try:
            res = subprocess.run(
                [bin_path, "-r", "--noscan", "info", "disc:9999"],
                capture_output=True,
                text=True,
                timeout=12
            )
            for line in res.stdout.splitlines():
                if line.startswith("DRV:"):
                    reader = csv.reader(io.StringIO(line[4:]))
                    row = next(reader, [])
                    if len(row) >= 7 and row[6]:
                        desc, dev = row[4], row[6]
                        devname = os.path.basename(dev)
                        rev_path = Path(f"/sys/class/block/{devname}/device/rev")
                        rev = ""
                        if rev_path.exists():
                            try:
                                rev = rev_path.read_text().strip()
                            except Exception:
                                pass
                        serial = ""
                        if rev and rev in desc:
                            after_rev = desc.split(rev, 1)[1].strip()
                            if after_rev:
                                serial = after_rev.split()[0]
                        else:
                            tokens = desc.split()
                            if len(tokens) >= 5 and len(tokens[-1]) >= 6 and tokens[-1].isalnum():
                                serial = tokens[-1]
                        if serial:
                            serials[dev] = serial
        except Exception as e:
            logger.debug("Failed to query drive serial numbers via MakeMKV: %s", e)
        return serials

    @staticmethod
    def is_placeholder_disc_label(label: Optional[str]) -> bool:
        """Returns True when a disc volume label is a generic/placeholder string (e.g. DISC, DVD_VIDEO)."""
        norm = re.sub(r"[^A-Z0-9]", "", (label or "").upper())
        return norm in _PLACEHOLDER_DISC_LABELS

    @staticmethod
    def detect_drive_capabilities(model: Optional[str], disc_type: Optional[str] = None) -> list[str]:
        """Returns supported optical media tiers (`DVD`, `BD`, `4K`) inferred from drive model & disc type."""
        caps = ["DVD"]
        model_up = (model or "").upper()
        dtype_up = (disc_type or "").upper()
        is_4k = dtype_up in ("4K", "UHD", "4K UHD", "4K-UHD") or any(
            marker in model_up for marker in _UHD_4K_MODEL_MARKERS
        )
        is_bd = is_4k or dtype_up in ("BD", "BLURAY", "BLU-RAY", "BD-ROM") or any(
            marker in model_up for marker in _BD_MODEL_MARKERS
        )
        if is_bd:
            caps.append("BD")
        if is_4k:
            caps.append("4K")
        return caps

    def scan_drives(self) -> list[DriveInfo]:
        """Scans sysfs for all available optical /dev/sr* block devices."""
        found_sr = sorted(glob.glob("/dev/sr*"))

        # Fetch serial numbers if any discovered drives lack cached serial data
        if any(sr_path not in self._drive_serials for sr_path in found_sr):
            new_serials = self._fetch_drive_serials()
            for dev, sn in new_serials.items():
                self._drive_serials[dev] = sn
            for sr_path in found_sr:
                self._drive_serials.setdefault(sr_path, "")

        # Detect disappeared drives
        for path in list(self._drives.keys()):
            if path not in found_sr:
                logger.info("Optical drive removed: %s", path)
                del self._drives[path]

        for sr_path in found_sr:
            devname = os.path.basename(sr_path)
            sys_path = Path(f"/sys/class/block/{devname}")

            vendor = ""
            model = ""
            firmware = ""
            try:
                vendor_file = sys_path / "device" / "vendor"
                if vendor_file.exists():
                    vendor = vendor_file.read_text().strip()
                model_file = sys_path / "device" / "model"
                if model_file.exists():
                    model = model_file.read_text().strip()
                rev_file = sys_path / "device" / "rev"
                if rev_file.exists():
                    firmware = rev_file.read_text().strip()
            except Exception:
                pass

            full_model = f"{vendor} {model}".strip() or "Optical Drive"

            sg_dev = None
            try:
                scsi_gen = sys_path / "device" / "scsi_generic"
                if scsi_gen.exists():
                    for entry in os.listdir(scsi_gen):
                        if entry.startswith("sg"):
                            sg_dev = f"/dev/{entry}"
                            break
            except Exception:
                pass

            serial_num = self._drive_serials.get(sr_path) or None
            can_close = self.can_drive_close_tray(sr_path, full_model)
            caps = self.detect_drive_capabilities(full_model)
            if sr_path not in self._drives:
                logger.info("Discovered optical drive: %s (%s, rev: %s, serial: %s, sg: %s, can_close: %s)", sr_path, full_model, firmware or None, serial_num, sg_dev, can_close)
                self._drives[sr_path] = DriveInfo(
                    device_path=sr_path,
                    sg_device=sg_dev,
                    model=full_model,
                    vendor=vendor,
                    serial_number=serial_num,
                    firmware_revision=firmware or None,
                    state=DriveState.EMPTY.value,
                    can_close_tray=can_close,
                    capabilities=caps,
                )
            else:
                self._drives[sr_path].model = full_model
                self._drives[sr_path].sg_device = sg_dev
                self._drives[sr_path].vendor = vendor
                if firmware:
                    self._drives[sr_path].firmware_revision = firmware
                if serial_num:
                    self._drives[sr_path].serial_number = serial_num
                self._drives[sr_path].can_close_tray = can_close
                self._drives[sr_path].capabilities = self.detect_drive_capabilities(
                    full_model, self._drives[sr_path].disc_type
                )

            self.assign_tower_metadata(self._drives[sr_path])

        # Resolve any fallback collisions so two drives never share the same slot index
        claimed_slots = {
            d.tower_slot for d in self._drives.values()
            if d.tower_slot is not None and (
                (d.serial_number and d.serial_number in self._drive_labels)
                or (d.device_path in self._drive_labels)
                or any(
                    m.get("model_keyword") and m["model_keyword"].upper() in (d.model or "").upper() and m["slot"] == d.tower_slot
                    for m in DEFAULT_TOWER_MAPPINGS
                )
            )
        }
        for d in self._drives.values():
            is_custom = (d.serial_number and d.serial_number in self._drive_labels) or (d.device_path in self._drive_labels)
            is_model_matched = any(
                m.get("model_keyword") and m["model_keyword"].upper() in (d.model or "").upper()
                for m in DEFAULT_TOWER_MAPPINGS
            )
            if not is_custom and not is_model_matched and d.tower_slot in claimed_slots:
                next_slot = 0
                while next_slot in claimed_slots:
                    next_slot += 1
                d.tower_slot = next_slot
                d.tray_label = f"{next_slot:02d}"
                d.tray_color = "blue" if "BD" in (d.model or "").upper() else "yellow"
                claimed_slots.add(next_slot)

        return self._sort_drives(list(self._drives.values()))

    @staticmethod
    def _normalize_drive_order(order: Optional[list[str]]) -> list[str]:
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in order or []:
            if not isinstance(item, str):
                continue
            val = item.strip()
            if val and val not in seen:
                seen.add(val)
                cleaned.append(val)
        return cleaned

    def set_drive_order(self, order: Optional[list[str]]) -> list[str]:
        """Sets preferred display ordering for optical drives (by serial_number or device_path)."""
        self._drive_order = self._normalize_drive_order(order)
        return list(self._drive_order)

    def get_drive_order(self) -> list[str]:
        """Returns the current preferred display order list."""
        return list(self._drive_order)

    def _drive_sort_key(self, d: DriveInfo, order_index: dict[str, int]) -> tuple:
        if d.serial_number and d.serial_number in order_index:
            return (0, order_index[d.serial_number], d.device_path)
        if d.device_path in order_index:
            return (0, order_index[d.device_path], d.device_path)
        return (1, d.tower_slot if d.tower_slot is not None else 999, d.tray_label or "99", d.device_path)

    def _sort_drives(self, drives: list[DriveInfo]) -> list[DriveInfo]:
        order_index = {key: idx for idx, key in enumerate(self._drive_order)}
        drives.sort(key=lambda d: self._drive_sort_key(d, order_index))
        return drives

    def set_drive_labels(self, labels: dict[str, str]) -> None:
        """Sets custom drive labels dictionary and re-applies to all tracked drives."""
        self._drive_labels = dict(labels or {})
        for d in self._drives.values():
            self.assign_tower_metadata(d)

    def get_drive_labels(self) -> dict[str, str]:
        """Returns the current mapping of custom drive labels."""
        return dict(self._drive_labels)

    def set_drive_label(self, device_path: str, label: Optional[str]) -> Optional[str]:
        """Sets or clears a custom 1-2 character tray label for a specific optical drive."""
        drive = self.get_drive(device_path)
        if not drive:
            return None

        clean_label = (label.strip()[:2] if label else "").strip().upper()
        if clean_label:
            self._drive_labels[device_path] = clean_label
            if drive.serial_number:
                self._drive_labels[drive.serial_number] = clean_label
            drive.tray_label = clean_label
            if clean_label.isdigit():
                drive.tower_slot = int(clean_label)
        else:
            self._drive_labels.pop(device_path, None)
            if drive.serial_number:
                self._drive_labels.pop(drive.serial_number, None)
            self.assign_tower_metadata(drive)

        return drive.tray_label

    def assign_tower_metadata(self, drive: DriveInfo) -> None:
        """Assigns drive slot index, tray label, and indicator color to an optical drive."""
        model_upper = (drive.model or "").upper()
        default_color = "blue" if "BD" in model_upper else "yellow"

        # 1. Custom label overrides take highest precedence
        custom_label = None
        if drive.serial_number and drive.serial_number in self._drive_labels:
            custom_label = self._drive_labels[drive.serial_number]
        elif drive.device_path in self._drive_labels:
            custom_label = self._drive_labels[drive.device_path]

        if custom_label:
            drive.tray_label = custom_label
            if custom_label.isdigit():
                drive.tower_slot = int(custom_label)
            matching_default = next((m for m in DEFAULT_TOWER_MAPPINGS if m["label"] == custom_label), None)
            drive.tray_color = matching_default["color"] if matching_default else default_color
            return

        # 2. Optional model keyword or fallback device mapping
        for mapping in DEFAULT_TOWER_MAPPINGS:
            kw = mapping.get("model_keyword", "").upper()
            if kw and kw in model_upper:
                drive.tower_slot = mapping["slot"]
                drive.tray_label = mapping["label"]
                drive.tray_color = mapping["color"]
                return

        for mapping in DEFAULT_TOWER_MAPPINGS:
            if mapping.get("fallback_dev") == drive.device_path:
                drive.tower_slot = mapping["slot"]
                drive.tray_label = mapping["label"]
                drive.tray_color = mapping["color"]
                return

        # 3. Generic sequential numbering derived from device path (e.g. /dev/sr0 -> slot 0, '00')
        match = re.search(r"(\d+)$", drive.device_path or "")
        if match:
            idx = int(match.group(1))
            drive.tower_slot = idx
            drive.tray_label = f"{idx:02d}"
            drive.tray_color = default_color
            return

        drive.tower_slot = None
        drive.tray_label = None
        drive.tray_color = None

    def can_drive_close_tray(self, dev: str, model_name: str) -> bool:
        """Determines whether an optical drive has a motorized tray that can be retracted/closed."""
        if dev in self._can_close_cache:
            return self._can_close_cache[dev]

        # Check known portable/clamshell/slim drives that cannot motorize closed
        portable_identifiers = ["bdr-xd", "xd0", "portable", "clamshell", "slimtype"]
        low_model = model_name.lower()
        if any(ident in low_model for ident in portable_identifiers):
            self._can_close_cache[dev] = False
            return False

        # All standard 5.25" desktop optical drives have motorized trays.
        self._can_close_cache[dev] = True
        return True

    def _sync_drive_profile(self, drive: DriveInfo) -> None:
        """Synchronizes active_profile and confirmation state for a drive without clearing active jobs."""
        drive.capabilities = self.detect_drive_capabilities(drive.model, drive.disc_type)
        if drive.active_job_id:
            drive.state = DriveState.BUSY.value
        elif drive.state in (DriveState.EMPTY.value, DriveState.TRAY_OPEN.value) or not drive.disc_label:
            drive.already_ripped = False
            drive.already_ripped_info = None

        override = self._profile_overrides.get(drive.device_path)
        drive.profile_override = override
        if override:
            drive.active_profile = override
            drive.profile_confirmed = True
        elif drive.state in (DriveState.DISC_DETECTED.value, DriveState.BUSY.value) and (drive.disc_label or drive.active_job_id):
            if self._profile_resolver and (drive.disc_label or (not drive.active_profile and drive.disc_type)):
                try:
                    resolved = self._profile_resolver(drive.disc_type, drive.disc_label or "")
                    if resolved:
                        drive.active_profile = resolved
                except Exception:
                    pass
            if drive.disc_label and getattr(self, "_profile_confirmed_checker", None):
                try:
                    drive.profile_confirmed = self._profile_confirmed_checker(drive.disc_label, drive.disc_type)
                except Exception:
                    drive.profile_confirmed = True
        elif not drive.active_job_id and (not drive.disc_label or drive.state in (DriveState.EMPTY.value, DriveState.TRAY_OPEN.value)):
            drive.active_profile = None
            drive.profile_confirmed = True

    def get_drives(self) -> list[DriveInfo]:
        drives = list(self._drives.values())
        for d in drives:
            self._sync_drive_profile(d)
        return self._sort_drives(drives)

    def get_drive(self, device_path: str) -> Optional[DriveInfo]:
        drive = self._drives.get(device_path)
        if drive:
            self._sync_drive_profile(drive)
        return drive

    def _bump_poll_generation(self, device_path: str) -> None:
        generations = getattr(self, "_poll_generations", None)
        if generations is None:
            generations = {}
            self._poll_generations = generations
        generations[device_path] = generations.get(device_path, 0) + 1
        inflight = getattr(self, "_inflight_hardware_polls", None)
        if inflight is not None:
            existing = inflight.get(device_path)
            if existing is not None and existing[0].done():
                inflight.pop(device_path, None)

    def set_drive_busy(self, device_path: str, busy: bool, job_id: Optional[str] = None) -> None:
        drive = self._drives.get(device_path)
        if drive:
            if busy:
                self._bump_poll_generation(device_path)
                self._busy_timestamps[device_path] = time.time()
                drive.state = DriveState.BUSY.value
                drive.is_locked = True
                drive.active_job_id = job_id
                drive.last_error = None
            else:
                self._busy_timestamps.pop(device_path, None)
                drive.is_locked = False
                drive.active_job_id = None
                drive.already_ripped = False
                drive.already_ripped_info = None
                drive.read_speed_multiplier = None
                drive.read_speed_mb = None
                # Restore to real physical hardware status rather than guessing based on stale disc_label
                if drive.state == DriveState.BUSY.value:
                    if os.path.exists(device_path):
                        try:
                            hw_state, hw_label, hw_dtype = self.get_hardware_status(
                                device_path,
                                cached_label=drive.disc_label,
                                cached_type=drive.disc_type
                            )
                            drive.state = hw_state.value
                            drive.disc_label = hw_label
                            drive.disc_type = hw_dtype
                            if hw_state in (DriveState.EMPTY, DriveState.TRAY_OPEN):
                                drive.last_error = None
                                self.clear_retry_selection(device_path)
                        except Exception:
                            drive.state = DriveState.DISC_DETECTED.value if drive.disc_label else DriveState.EMPTY.value
                    else:
                        drive.state = DriveState.DISC_DETECTED.value if drive.disc_label else DriveState.EMPTY.value

    def set_drive_read_speed_telemetry(
        self,
        device_path: str,
        multiplier: Optional[float] = None,
        mb_s: Optional[float] = None
    ) -> None:
        drive = self._drives.get(device_path)
        if drive:
            drive.read_speed_multiplier = multiplier
            drive.read_speed_mb = mb_s

    def set_drive_error(self, device_path: str, error: Optional[str]) -> None:
        drive = self._drives.get(device_path)
        if drive:
            drive.last_error = error

    def clear_drive_error(self, device_path: str) -> None:
        drive = self._drives.get(device_path)
        if drive:
            drive.last_error = None

    def set_already_ripped(self, device_path: str, already_ripped: bool, info: Optional[dict] = None) -> None:
        drive = self._drives.get(device_path)
        if drive:
            drive.already_ripped = already_ripped
            drive.already_ripped_info = info

    def set_retry_selection(
        self,
        device_path: str,
        disc_label: Optional[str],
        selected_titles: Optional[list[int]],
        title_backend: Optional[str] = None,
    ) -> None:
        cleaned = [int(t) for t in selected_titles] if selected_titles else []
        drive = self._drives.get(device_path)
        if cleaned:
            self._retry_selections[device_path] = {
                "disc_label": disc_label,
                "selected_titles": cleaned,
                "title_backend": title_backend,
            }
            if drive:
                drive.retry_selected_titles = list(cleaned)
                drive.retry_title_backend = title_backend
        else:
            self._retry_selections.pop(device_path, None)
            if drive:
                drive.retry_selected_titles = None
                drive.retry_title_backend = None

    def get_retry_selection(
        self,
        device_path: str,
        disc_label: Optional[str] = None,
    ) -> tuple[Optional[list[int]], Optional[str]]:
        entry = self._retry_selections.get(device_path)
        if not entry:
            return None, None
        saved_label = entry.get("disc_label")
        if disc_label and saved_label and saved_label != disc_label:
            return None, None
        titles = entry.get("selected_titles")
        if not titles:
            return None, None
        return list(titles), entry.get("title_backend")

    def clear_retry_selection(self, device_path: str) -> None:
        self._retry_selections.pop(device_path, None)
        drive = self._drives.get(device_path)
        if drive:
            drive.retry_selected_titles = None
            drive.retry_title_backend = None

    def _read_live_disc_sectors(self, device_path: str) -> Optional[int]:
        """Queries live optical disc capacity in 512-byte sectors via BLKGETSIZE64."""
        nb_fd: Optional[int] = None
        try:
            nb_fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
            status = fcntl.ioctl(nb_fd, CDROM_DRIVE_STATUS, 0)
            if status != CDS_DISC_OK:
                return None
        except OSError as err:
            logger.debug("[%s] Live drive status check failed: %s", device_path, err)
            return None
        finally:
            if nb_fd is not None:
                try:
                    os.close(nb_fd)
                except OSError:
                    pass

        fd: Optional[int] = None
        try:
            # Blocking open forces sr_mod media-change revalidation & fresh READ CAPACITY
            fd = os.open(device_path, os.O_RDONLY)
            buf = fcntl.ioctl(fd, BLKGETSIZE64, struct.pack("Q", 0))
            dev_bytes = struct.unpack("Q", buf)[0]
            if dev_bytes <= 0:
                return None
            return dev_bytes // 512
        except OSError as err:
            logger.debug("[%s] Live BLKGETSIZE64 query failed: %s", device_path, err)
            return None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def get_disc_fingerprint(self, device_path: str, disc_label: Optional[str] = None) -> Optional[str]:
        """
        Builds a hardware-level fingerprint for the currently loaded optical media
        using its volume label and live device block capacity (BLKGETSIZE64).
        """
        try:
            sectors = self._read_live_disc_sectors(device_path)
            if not sectors or sectors <= 0:
                return None
            lbl = (disc_label or self._drives.get(device_path, DriveInfo(device_path=device_path)).disc_label or "DISC").strip().upper()
            return f"{lbl}:{sectors}"
        except Exception as e:
            logger.debug("[%s] Failed to read disc fingerprint: %s", device_path, e)
            return None

    def record_completed_disc(
        self,
        device_path: str,
        disc_label: str,
        job_id: Optional[str] = None,
        track_count: int = 0,
        canonical_show: Optional[str] = None,
        fingerprint: Optional[str] = None
    ) -> Optional[str]:
        """Records a completed physical disc fingerprint to prevent auto-close re-rip loops."""
        if not hasattr(self, "_completed_disc_fingerprints"):
            self._completed_disc_fingerprints = {}
        if not hasattr(self, "_drive_last_ripped_fingerprint"):
            self._drive_last_ripped_fingerprint = {}

        fp = fingerprint or self.get_disc_fingerprint(device_path, disc_label)
        if not fp:
            return None

        from datetime import datetime, timezone
        info = {
            "job_id": job_id,
            "disc_label": disc_label,
            "device_path": device_path,
            "track_count": track_count,
            "canonical_show": canonical_show,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "fingerprint": fp
        }
        self._completed_disc_fingerprints[fp] = info
        self._drive_last_ripped_fingerprint[device_path] = fp
        try:
            fp_file = getattr(self, "_fingerprints_file", Path("/config/completed_disc_fingerprints.json"))
            existing = {}
            if fp_file.exists():
                existing = json.loads(fp_file.read_text())
            existing[fp] = info
            fp_file.parent.mkdir(parents=True, exist_ok=True)
            fp_file.write_text(json.dumps(existing, indent=2))
        except Exception as e:
            logger.debug("Failed to persist completed disc fingerprint: %s", e)

        logger.info("[%s] Recorded completed physical disc fingerprint: %s (job=%s, tracks=%d)",
                    device_path, fp, job_id, track_count)
        return fp

    @staticmethod
    def _fingerprint_labels_compatible(
        inserted_label: Optional[str],
        stored_key_label: Optional[str],
        stored_disc_label: Optional[str],
    ) -> bool:
        """Checks whether two disc labels on matching-sector media likely represent the same disc."""
        generic = {
            "", "DISC", "DVD", "DVDVIDEO", "DVDROM", "CDROM", "UNKNOWN",
            "UNTITLED", "BD", "BDROM", "BLURAY", "NEW", "VOLUME1", "VOL1",
        }
        norm_ins = re.sub(r"[^A-Z0-9]", "", (inserted_label or "").upper())
        norm_key = re.sub(r"[^A-Z0-9]", "", (stored_key_label or "").upper())
        norm_stored = re.sub(r"[^A-Z0-9]", "", (stored_disc_label or "").upper())

        if norm_ins in generic or norm_stored in generic:
            return True

        # Exact or substring/prefix title match (e.g. "Jurassic Park" vs "JURASSIC_PARK_DOM")
        # when both share the exact same physical sector count.
        candidates = [c for c in (norm_stored, norm_key) if c and c not in generic]
        for cand in candidates:
            if min(len(norm_ins), len(cand)) >= 4 and (norm_ins in cand or cand in norm_ins):
                return True
        return False

    def _load_completed_fingerprints(self) -> None:
        """Loads persisted physical disc fingerprints into memory if not already populated."""
        if not hasattr(self, "_completed_disc_fingerprints"):
            self._completed_disc_fingerprints = {}
        try:
            fp_file = getattr(self, "_fingerprints_file", Path("/config/completed_disc_fingerprints.json"))
            if fp_file.exists():
                self._completed_disc_fingerprints.update(json.loads(fp_file.read_text()))
        except Exception:
            pass

    def clear_completed_disc_fingerprints_for_series(
        self,
        series_names: list[str],
        title_cleaner: Optional[Callable[[str], tuple]] = None,
    ) -> int:
        """Removes cached completed-disc fingerprints matching any of the given series names."""
        targets = [
            norm for norm in (re.sub(r"[^a-z0-9]", "", (s or "").lower()) for s in (series_names or []))
            if norm
        ]
        if not targets:
            return 0

        self._load_completed_fingerprints()
        if not hasattr(self, "_drive_last_ripped_fingerprint"):
            self._drive_last_ripped_fingerprint = {}

        def _matches_target(entry_key: str, entry: Any) -> bool:
            candidates: list[str] = []
            disc_lbl = entry.get("disc_label") if isinstance(entry, dict) else None
            canonical_show = entry.get("canonical_show") if isinstance(entry, dict) else None
            key_lbl = entry_key.rsplit(":", 1)[0] if ":" in entry_key else entry_key

            if canonical_show:
                candidates.append(str(canonical_show))
            if disc_lbl:
                if title_cleaner:
                    try:
                        cleaned, _, _ = title_cleaner(str(disc_lbl))
                        if cleaned:
                            candidates.append(str(cleaned))
                    except Exception:
                        pass
                candidates.append(str(disc_lbl))
            if key_lbl:
                candidates.append(str(key_lbl))

            for raw_cand in candidates:
                cand = re.sub(r"[^a-z0-9]", "", raw_cand.lower())
                if not cand:
                    continue
                for target in targets:
                    if cand == target or (min(len(cand), len(target)) >= 4 and (target in cand or cand in target)):
                        return True
            return False

        to_remove = [k for k, v in self._completed_disc_fingerprints.items() if _matches_target(k, v)]
        if not to_remove:
            return 0

        removed_set = set(to_remove)
        for k in to_remove:
            self._completed_disc_fingerprints.pop(k, None)
        for dev, fp in list(self._drive_last_ripped_fingerprint.items()):
            if fp in removed_set:
                self._drive_last_ripped_fingerprint.pop(dev, None)

        try:
            fp_file = getattr(self, "_fingerprints_file", Path("/config/completed_disc_fingerprints.json"))
            fp_file.parent.mkdir(parents=True, exist_ok=True)
            fp_file.write_text(json.dumps(self._completed_disc_fingerprints, indent=2))
        except Exception as e:
            logger.debug("Failed to persist updated completed disc fingerprints: %s", e)

        logger.info("Cleared %d completed disc fingerprint(s) for series: %s", len(to_remove), ", ".join(series_names))
        return len(to_remove)

    def get_completed_disc_match(self, device_path: str, disc_label: Optional[str] = None) -> Optional[dict]:
        """Checks if the physical disc currently in device_path matches an already-ripped disc fingerprint."""
        fp = self.get_disc_fingerprint(device_path, disc_label)
        if not fp:
            return None
        self._load_completed_fingerprints()

        exact = self._completed_disc_fingerprints.get(fp)
        if exact:
            return exact

        # Fallback: match by identical hardware sector size when MakeMKV vs blkid
        # produced a placeholder ("DISC") or shorter disc title for the same physical disc.
        if ":" in fp:
            inserted_lbl, sectors = fp.rsplit(":", 1)
            suffix = f":{sectors}"
            for key, entry in self._completed_disc_fingerprints.items():
                if not key.endswith(suffix):
                    continue
                stored_key_lbl = key.rsplit(":", 1)[0]
                stored_disc_lbl = entry.get("disc_label") if isinstance(entry, dict) else None
                if self._fingerprint_labels_compatible(inserted_lbl, stored_key_lbl, stored_disc_lbl):
                    return entry
        return None

    def has_distinct_completed_fingerprint(self, device_path: str, disc_label: Optional[str] = None) -> bool:
        """Returns True if a previously completed disc shares the volume label but has a different hardware sector count."""
        fp = self.get_disc_fingerprint(device_path, disc_label)
        if not fp or ":" not in fp:
            return False
        if self.get_completed_disc_match(device_path, disc_label) is not None:
            return False
        inserted_lbl, sectors = fp.rsplit(":", 1)
        for key, entry in self._completed_disc_fingerprints.items():
            if ":" not in key:
                continue
            stored_key_lbl, stored_sectors = key.rsplit(":", 1)
            if stored_sectors == sectors:
                continue
            stored_disc_lbl = entry.get("disc_label") if isinstance(entry, dict) else None
            if self._fingerprint_labels_compatible(inserted_lbl, stored_key_lbl, stored_disc_lbl):
                return True
        return False

    def get_fingerprint_for_job(self, job_id: Optional[str]) -> Optional[str]:
        """Returns the persisted physical disc fingerprint recorded for a given job_id, if any."""
        if not job_id:
            return None
        self._load_completed_fingerprints()
        for fp, info in self._completed_disc_fingerprints.items():
            if isinstance(info, dict) and info.get("job_id") == job_id:
                return fp
        return None

    @staticmethod
    def _parse_bluray_meta_xml(xml_text: str) -> Optional[str]:
        """Extracts `<di:name>` title from Blu-ray `bdmt_*.xml` metadata, rejecting placeholders."""
        if not xml_text or not xml_text.strip():
            return None
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return None

        for elem in root.iter():
            tag_local = elem.tag.rsplit("}", 1)[-1].lower()
            if tag_local == "name" and elem.text:
                cand = re.sub(r"\s+", " ", elem.text).strip()
                norm = re.sub(r"[^A-Z0-9]", "", cand.upper())
                if cand and norm not in _PLACEHOLDER_DISC_LABELS and len(norm) >= 2:
                    return cand
        return None

    def _read_bluray_xml_title(self, device_path: str) -> Optional[str]:
        """Attempts a brief read-only UDF mount to read BDMV/META/DL/bdmt_eng.xml title."""
        tmpdir = None
        mounted = False
        try:
            tmpdir = tempfile.mkdtemp(prefix="agrm-bdmeta-")
            res = subprocess.run(
                ["mount", "-o", "ro,nosuid,nodev,noexec", "-t", "udf", device_path, tmpdir],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
            if res.returncode != 0:
                return None
            mounted = True
            meta_dir = Path(tmpdir) / "BDMV" / "META" / "DL"
            if not meta_dir.is_dir():
                return None
            candidates = []
            eng_xml = meta_dir / "bdmt_eng.xml"
            if eng_xml.is_file():
                candidates.append(eng_xml)
            candidates.extend(sorted(p for p in meta_dir.glob("bdmt_*.xml") if p != eng_xml))
            for xml_path in candidates:
                try:
                    title = self._parse_bluray_meta_xml(xml_path.read_text(encoding="utf-8", errors="ignore"))
                    if title:
                        return title
                except Exception:
                    continue
        except Exception as e:
            logger.debug("[%s] Blu-ray XML metadata read skipped: %s", device_path, e)
        finally:
            if mounted and tmpdir:
                try:
                    subprocess.run(["umount", tmpdir], capture_output=True, timeout=4.0)
                except Exception:
                    pass
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)
        return None

    @staticmethod
    def _decode_udf_dstring(raw: bytes) -> Optional[str]:
        """Decodes an OSTA Compressed Unicode dstring (last byte holds byte length incl. comp ID)."""
        if not raw or len(raw) < 2:
            return None
        length = raw[-1]
        if length <= 1 or length >= len(raw):
            return None
        comp_id = raw[0]
        payload = raw[1:length]
        if comp_id == 8:
            text = payload.decode("latin-1", errors="ignore")
        elif comp_id == 16:
            if len(payload) % 2:
                payload = payload[:-1]
            text = payload.decode("utf-16-be", errors="ignore")
        else:
            return None
        text = text.replace("\x00", "").strip()
        return text or None

    @staticmethod
    def _udf_tag_valid(sector: bytes, expected_tag_id: int) -> bool:
        """Validates an ECMA-167 / UDF descriptor tag ID and header checksum."""
        if len(sector) < 16:
            return False
        tag_id = struct.unpack_from("<H", sector, 0)[0]
        if tag_id != expected_tag_id:
            return False
        checksum = (sum(sector[0:4]) + sum(sector[5:16])) & 0xFF
        return sector[4] == checksum

    def _read_optical_volume_info(self, device_path: str) -> tuple[Optional[str], bool, bool]:
        """
        Reads volume label and Blu-ray UDF header markers directly from the front of the
        optical disc (ISO9660 PVD near sector 16 and UDF AVDP/MVDS starting at sector 256)
        without seeking to end-of-disc backup anchors.

        Returns (label, is_bd_header, header_read_ok).
        """
        sector_size = 2048
        iso_label: Optional[str] = None
        udf_lvd_label: Optional[str] = None
        udf_pvd_label: Optional[str] = None
        is_bd_header = False
        vrs_and_iso = b""

        try:
            with open(device_path, "rb") as bf:
                bf.seek(16 * sector_size)
                vrs_and_iso = bf.read(16 * sector_size)
                if not vrs_and_iso:
                    return None, False, False

                is_bd_header = b"NSR03" in vrs_and_iso

                # Parse ISO 9660 volume descriptors (sector 16+)
                for offset in range(0, len(vrs_and_iso) - sector_size + 1, sector_size):
                    chunk = vrs_and_iso[offset:offset + sector_size]
                    if len(chunk) < sector_size:
                        break
                    if chunk[1:6] == b"CD001":
                        vd_type = chunk[0]
                        if vd_type == 1 and not iso_label:
                            val = chunk[40:72].decode("latin-1", errors="ignore").replace("\x00", "").strip()
                            if val:
                                iso_label = val
                        elif vd_type == 255:
                            break

                # Parse UDF Anchor Volume Descriptor Pointer (sector 256) -> Main VDS (front of disc only)
                try:
                    bf.seek(256 * sector_size)
                    avdp = bf.read(sector_size)
                    if len(avdp) == sector_size and self._udf_tag_valid(avdp, 2):
                        mvds_len, mvds_loc = struct.unpack_from("<II", avdp, 16)
                        if mvds_len >= sector_size and 1 <= mvds_loc < 65536:
                            read_len = min(mvds_len, 32 * sector_size)
                            bf.seek(mvds_loc * sector_size)
                            mvds = bf.read(read_len)
                            for offset in range(0, len(mvds) - sector_size + 1, sector_size):
                                chunk = mvds[offset:offset + sector_size]
                                if len(chunk) < 248:
                                    break
                                if self._udf_tag_valid(chunk, 8):
                                    break
                                if self._udf_tag_valid(chunk, 6):
                                    decoded = self._decode_udf_dstring(chunk[84:212])
                                    if decoded and not udf_lvd_label:
                                        udf_lvd_label = decoded
                                    if chunk[217:240].startswith(b"*OSTA UDF Compliant"):
                                        udf_rev = struct.unpack_from("<H", chunk, 240)[0]
                                        if udf_rev >= 0x0250:
                                            is_bd_header = True
                                elif self._udf_tag_valid(chunk, 1) and not udf_pvd_label:
                                    decoded = self._decode_udf_dstring(chunk[24:56])
                                    if decoded:
                                        udf_pvd_label = decoded
                except Exception as ue:
                    logger.debug("[%s] UDF front-of-disc parse skipped: %s", device_path, ue)
        except Exception as e:
            logger.debug("[%s] Direct optical header read skipped: %s", device_path, e)
            return None, False, False

        udf_label = udf_lvd_label or udf_pvd_label
        if udf_label and (
            not self.is_placeholder_disc_label(udf_label)
            or not iso_label
            or self.is_placeholder_disc_label(iso_label)
        ):
            label = udf_label
        else:
            label = iso_label or udf_label

        header_read_ok = bool(
            label
            or is_bd_header
            or b"CD001" in vrs_and_iso
            or b"BEA01" in vrs_and_iso
            or b"NSR02" in vrs_and_iso
        )
        return label, is_bd_header, header_read_ok

    def get_drive_ioctl_status(self, device_path: Optional[str] = None) -> Optional[int]:
        """Queries pure kernel CDROM_DRIVE_STATUS ioctl without triggering blkid or media reads."""
        dev = device_path or self.device_path
        if not dev or not os.path.exists(dev):
            return None
        fd: Optional[int] = None
        try:
            import fcntl
            fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
            return int(fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0))
        except Exception:
            return None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def get_hardware_status(
        self,
        device_path: Optional[str] = None,
        cached_label: Optional[str] = None,
        cached_type: Optional[str] = None
    ) -> tuple[DriveState, Optional[str], Optional[str]]:
        """Queries kernel ioctl and blkid/udevadm directly for drive and disc status."""
        dev = device_path or self.device_path
        if not os.path.exists(dev):
            return DriveState.NO_DRIVE, None, None

        # Check drive status via ioctl
        try:
            import fcntl
            fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
            try:
                status = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
                if status == CDS_TRAY_OPEN:
                    return DriveState.TRAY_OPEN, None, None
                elif status == CDS_NO_DISC:
                    return DriveState.EMPTY, None, None
                elif status == CDS_DISC_OK:
                    if cached_label:
                        # Disc is still loaded and already identified. Return immediately without spinning disc.
                        return DriveState.DISC_DETECTED, cached_label, cached_type or "DVD"

                    drive = self._drives.get(dev)
                    model_up = (drive.model or "").upper() if drive else ""
                    is_bd_drive = any(kw in model_up for kw in ("BD", "BDR", "BLU-RAY", "BH16", "WH16", "PIONEER"))

                    # Newly inserted disc: read ISO9660/UDF headers from the front of the disc first
                    # so we avoid seeking to end-of-disc backup anchors via blkid.
                    label, is_bd_header, header_read_ok = self._read_optical_volume_info(dev)

                    if not label:
                        try:
                            res = subprocess.run(
                                ["blkid", "-c", "/dev/null", "-o", "value", "-s", "LABEL", dev],
                                capture_output=True,
                                text=True,
                                timeout=5.0
                            )
                            val = res.stdout.strip()
                            if val:
                                label = val
                        except Exception as be:
                            logger.debug("[%s] blkid read error: %s", dev, be)

                    if not label:
                        label = "DISC"

                    # Determine disc type (only BD-capable drives can read Blu-ray/4K media)
                    disc_type = "BD" if (is_bd_drive and is_bd_header) else "DVD"

                    # Fallback blkid filesystem probe strictly for BD drives when front-of-disc parsing failed
                    if disc_type == "DVD" and is_bd_drive and not header_read_ok:
                        try:
                            res = subprocess.run(
                                ["blkid", "-p", "-u", "filesystem", "-o", "export", dev],
                                capture_output=True,
                                text=True,
                                timeout=4.0
                            )
                            b_out = res.stdout
                            if any(bd_marker in b_out for bd_marker in ('VERSION="2.50"', 'VERSION="2.60"', 'APPLICATION_ID="Scenarist BD', 'APPLICATION_ID="Blu-ray')):
                                disc_type = "BD"
                        except Exception:
                            pass

                    # 3. Detect 4K Ultra HD Blu-ray:
                    # - Physical media capacity > 52 GB (commercial BD-66 and BD-100 are exclusively 4K UHD)
                    # - Or volume label explicitly indicates 4K / UHD
                    if disc_type in ("BD", "DVD") and is_bd_drive:
                        try:
                            buf = fcntl.ioctl(fd, BLKGETSIZE64, struct.pack("Q", 0))
                            dev_bytes = struct.unpack("Q", buf)[0]
                            if dev_bytes > 52 * 1024 * 1024 * 1024:
                                disc_type = "4K"
                        except Exception:
                            pass

                    if disc_type != "4K" and is_bd_drive:
                        norm_lbl = (label or "").upper()
                        if any(kw in norm_lbl for kw in ("_4K", "4K_", "-4K", "4K-", " UHD", "_UHD", "UHD_", "ULTRA_HD", "ULTRAHD", "2160P")):
                            disc_type = "4K"

                    norm_label_key = re.sub(r"[^A-Z0-9]", "", (label or "").upper())
                    if disc_type in ("BD", "4K") and norm_label_key in _PLACEHOLDER_DISC_LABELS:
                        xml_title = self._read_bluray_xml_title(dev)
                        if xml_title:
                            logger.info("[%s] Recovered Blu-ray XML title '%s' (replacing '%s')", dev, xml_title, label)
                            label = xml_title

                    return DriveState.DISC_DETECTED, label, disc_type
                elif status == CDS_DRIVE_NOT_READY:
                    # Drive is transitioning (opening/closing or spinning up).
                    return (DriveState.DISC_DETECTED, cached_label, cached_type or "DVD") if cached_label else (DriveState.EMPTY, None, None)
            finally:
                os.close(fd)
        except Exception as e:
            logger.debug("ioctl check failed for %s: %s", dev, e)

        return DriveState.EMPTY, None, None

    def lock_tray(self, device_path: Optional[str] = None) -> bool:
        """Locks optical drive tray to prevent physical ejection during ripping."""
        dev = device_path or self.device_path
        try:
            import fcntl
            fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
            try:
                fcntl.ioctl(fd, CDROM_LOCKDOOR, 1)
                logger.info("Optical drive tray locked for %s", dev)
                if dev in self._drives:
                    self._drives[dev].is_locked = True
                return True
            finally:
                os.close(fd)
        except Exception as e:
            logger.warning("Could not lock drive tray for %s: %s", dev, e)
            return False

    def unlock_tray(self, device_path: Optional[str] = None) -> bool:
        """Unlocks optical drive tray without ejecting it."""
        dev = device_path or self.device_path
        try:
            import fcntl
            if os.path.exists(dev):
                fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
                try:
                    fcntl.ioctl(fd, CDROM_LOCKDOOR, 0)
                    logger.info("Optical drive tray unlocked for %s", dev)
                    if dev in self._drives:
                        self._drives[dev].is_locked = False
                    return True
                finally:
                    os.close(fd)
        except Exception as e:
            logger.warning("Could not unlock drive tray for %s: %s", dev, e)
        return False

    def unlock_and_eject(self, device_path: Optional[str] = None) -> bool:
        """Unlocks optical drive tray and triggers physical ejection."""
        dev = device_path or self.device_path
        self._bump_poll_generation(dev)
        # Enforce an 8-second polling cooldown on dev so background loops do not poll moving tray
        self._eject_cooldown[dev] = time.time() + 8.0
        try:
            import fcntl
            if os.path.exists(dev):
                try:
                    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
                    try:
                        fcntl.ioctl(fd, CDROM_LOCKDOOR, 0)
                    finally:
                        os.close(fd)
                except Exception:
                    pass

            res = subprocess.run(["eject", dev], capture_output=True, text=True, timeout=10)
            logger.info("Drive %s ejected: returncode=%d", dev, res.returncode)

            if dev in self._drives:
                d = self._drives[dev]
                old_state = DriveState(d.state)
                d.state = DriveState.TRAY_OPEN.value
                d.disc_label = None
                d.disc_type = None
                d.is_locked = False
                d.already_ripped = False
                d.already_ripped_info = None
                d.last_error = None
                self.clear_retry_selection(dev)
                d.read_speed_multiplier = None
                d.read_speed_mb = None
                self._notify(d, old_state, DriveState.TRAY_OPEN)

            return res.returncode == 0
        except Exception as e:
            logger.error("Failed to eject drive %s: %s", dev, e)
            return False

    def close_tray(self, device_path: Optional[str] = None) -> bool:
        """Retracts / closes optical drive tray."""
        dev = device_path or self.device_path
        self._bump_poll_generation(dev)
        self._eject_cooldown.pop(dev, None)
        try:
            res = subprocess.run(["eject", "-t", dev], capture_output=True, text=True, timeout=5)
            logger.info("Drive %s retract tray: returncode=%d", dev, res.returncode)
            return res.returncode == 0
        except Exception as e:
            logger.error("Failed to close tray for %s: %s", dev, e)
            return False

    def set_drive_read_speed(self, device_path: Optional[str] = None, speed_multiplier: int = 0) -> bool:
        """
        Sets optical drive read speed.
        speed_multiplier: 0 for max speed, 4 for 4x, 8 for 8x, 12 for 12x.
        Returns True if drive accepted speed change.
        """
        dev = device_path or self.device_path
        # DVD 1x = 1385 KB/s; BD / 4K 1x = 4495 KB/s; 0xFFFF represents maximum unthrottled speed
        drive = self._drives.get(dev)
        dtype = (drive.disc_type or "").upper() if drive else ""
        model_up = (drive.model or "").upper() if drive else ""
        if dtype == "DVD":
            is_bd_or_4k = False
        elif dtype in ("BD", "4K", "BLURAY", "UHD"):
            is_bd_or_4k = True
        else:
            is_bd_or_4k = any(kw in model_up for kw in ("BD", "BDR", "BLU-RAY", "BH16", "WH16", "PIONEER"))
        base_kbps = 4495 if is_bd_or_4k else 1385

        kbps = speed_multiplier * base_kbps if speed_multiplier > 0 else 0xFFFF
        msb = (kbps >> 8) & 0xFF
        lsb = kbps & 0xFF

        # SCSI MMC SET CD SPEED (0xBB): BB 00 [Read MSB] [Read LSB] [Write MSB] [Write LSB] 00 00 00 00 00 00
        cmd = ["sg_raw", dev, "bb", "00", f"{msb:02x}", f"{lsb:02x}", "ff", "ff", "00", "00", "00", "00", "00", "00"]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=5.0)
            if res.returncode == 0:
                logger.info(
                    "[%s] Successfully set optical read speed to %s (%d KB/s)",
                    dev, f"{speed_multiplier}x" if speed_multiplier else "max", kbps
                )
                return True
        except Exception as e:
            logger.debug("[%s] Failed to set optical drive speed: %s", dev, e)
        return False

    def ensure_dvd_region(self, device_path: Optional[str] = None, target_region: int = 1) -> bool:
        """
        Ensures optical drive RPC-2 region is configured (default Region 1 for North America).
        Setting this allows MakeMKV to perform CSS authentication natively without hardware
        scrambled-sector rejection.
        """
        dev = device_path or self.device_path
        try:
            res = subprocess.run(
                ["regionset", dev],
                input="n\n",
                capture_output=True,
                text=True,
                timeout=5
            )
            output = res.stdout + res.stderr
            if f"Drive plays discs from this region(s): {target_region}" in output:
                logger.info("[%s] Optical drive is already configured for Region %d.", dev, target_region)
                return True
            if "region free" in output.lower():
                logger.info("[%s] Optical drive is region-free / LibreDrive.", dev)
                return True

            logger.info("[%s] Drive region not configured. Setting to Region %d...", dev, target_region)
            set_res = subprocess.run(
                ["regionset", dev],
                input=f"y\n{target_region}\ny\n",
                capture_output=True,
                text=True,
                timeout=10
            )
            set_output = set_res.stdout + set_res.stderr
            if "Region code set successfully" in set_output or "already configured" in set_output:
                logger.info("[%s] Successfully set optical drive to Region %d!", dev, target_region)
                return True
            else:
                logger.warning("[%s] regionset output: %s", dev, set_output.strip())
                return False
        except Exception as e:
            logger.warning("[%s] Could not verify/set DVD region: %s", dev, e)
            return False

    async def poll_loop(self) -> None:
        """Background async loop monitoring disc transitions across all drives."""
        self._running = True
        logger.info("Started optical drive monitor loop for %d drives", len(self._drives))

        while self._running:
            try:
                # Re-scan hardware immediately whenever /dev/sr* nodes appear or disappear
                current_sr = sorted(glob.glob("/dev/sr*"))
                if current_sr != sorted(list(self._drives.keys())):
                    await asyncio.wait_for(asyncio.to_thread(self.scan_drives), timeout=15.0)
                    # Notify connected clients via legacy/drive callbacks using remaining drives or a sentinel
                    remaining = self.get_drives()
                    if remaining:
                        first = remaining[0]
                        st = DriveState(first.state)
                        self._notify(first, st, st)

                drives_list = list(self._drives.values())
                for drive in drives_list:
                    if not os.path.exists(drive.device_path):
                        await asyncio.wait_for(asyncio.to_thread(self.scan_drives), timeout=15.0)
                        break

                    # Skip polling while ripping/processing with an active job
                    if drive.active_job_id:
                        continue

                    # If marked busy without an active job, give a 5-second grace period for job creation;
                    # if >5s has elapsed, it is an orphaned busy state - allow polling to self-heal.
                    if drive.state == DriveState.BUSY.value:
                        busy_start = self._busy_timestamps.get(drive.device_path, 0)
                        if time.time() - busy_start < 5.0:
                            continue
                        logger.warning(
                            "[%s] Drive marked BUSY with no active job for >5s; polling hardware to self-heal.",
                            drive.device_path
                        )

                    # If drive was recently ejected, keep it in TRAY_OPEN and do not poll hardware
                    cooldown = self._eject_cooldown.get(drive.device_path, 0)
                    if time.time() < cooldown:
                        if drive.state != DriveState.TRAY_OPEN.value:
                            old_st = DriveState(drive.state)
                            drive.state = DriveState.TRAY_OPEN.value
                            drive.disc_label = None
                            drive.disc_type = None
                            self._notify(drive, old_st, DriveState.TRAY_OPEN)
                        continue

                    old_state = DriveState(drive.state)
                    old_label = drive.disc_label
                    cached_label = drive.disc_label if old_state == DriveState.DISC_DETECTED else None
                    cached_dtype = drive.disc_type if old_state == DriveState.DISC_DETECTED else None

                    dev = drive.device_path
                    inflight = getattr(self, "_inflight_hardware_polls", None)
                    if inflight is None:
                        inflight = {}
                        self._inflight_hardware_polls = inflight
                    generations = getattr(self, "_poll_generations", None)
                    if generations is None:
                        generations = {}
                        self._poll_generations = generations
                    last_log = getattr(self, "_poll_timeout_last_log", None)
                    if last_log is None:
                        last_log = {}
                        self._poll_timeout_last_log = last_log

                    harvested = False
                    state: DriveState = old_state
                    label: Optional[str] = old_label
                    dtype: Optional[str] = drive.disc_type

                    existing = inflight.get(dev)
                    if existing is not None:
                        fut, gen = existing
                        if not fut.done():
                            now = time.time()
                            if now - last_log.get(dev, 0.0) >= 30.0:
                                last_log[dev] = now
                                logger.warning(
                                    "[%s] Hardware status poll still in progress; skipping duplicate poll.",
                                    dev,
                                )
                            if not os.path.exists(dev):
                                await asyncio.wait_for(asyncio.to_thread(self.scan_drives), timeout=15.0)
                                break
                            continue
                        inflight.pop(dev, None)
                        if gen == generations.get(dev, 0) and not fut.cancelled() and fut.exception() is None:
                            state, label, dtype = fut.result()
                            harvested = True

                    if not harvested:
                        gen = generations.get(dev, 0)
                        poll_task = asyncio.ensure_future(
                            asyncio.to_thread(
                                self.get_hardware_status, dev, cached_label, cached_dtype
                            )
                        )
                        poll_task.add_done_callback(
                            lambda f: f.exception() if (not f.cancelled() and f.done()) else None
                        )
                        inflight[dev] = (poll_task, gen)
                        try:
                            state, label, dtype = await asyncio.wait_for(
                                asyncio.shield(poll_task),
                                timeout=12.0,
                            )
                        except asyncio.TimeoutError:
                            if poll_task.done():
                                inflight.pop(dev, None)
                            else:
                                last_log[dev] = time.time()
                            logger.warning(
                                "[%s] Hardware status poll timed out after 12s (drive powered off or bus resetting).",
                                dev,
                            )
                            if not os.path.exists(dev):
                                await asyncio.wait_for(asyncio.to_thread(self.scan_drives), timeout=15.0)
                                break
                            continue
                        inflight.pop(dev, None)
                        if generations.get(dev, 0) != gen:
                            continue
                    # Double-check drive didn't start a job while get_hardware_status was running in worker thread
                    if drive.active_job_id:
                        continue
                    if drive.state == DriveState.BUSY.value and (time.time() - self._busy_timestamps.get(drive.device_path, 0) < 5.0):
                        continue

                    if state != old_state or label != old_label:
                        logger.info("Drive %s changed: %s -> %s (label=%s, type=%s)",
                                    drive.device_path, old_state, state, label, dtype)
                        drive.state = state.value
                        drive.disc_label = label
                        drive.disc_type = dtype
                        if state in (DriveState.EMPTY, DriveState.TRAY_OPEN):
                            drive.already_ripped = False
                            drive.already_ripped_info = None
                            drive.last_error = None
                            self.clear_retry_selection(drive.device_path)
                            drive.disc_type = None
                            drive.disc_label = None
                            drive.active_profile = None
                            drive.profile_override = None
                            drive.profile_confirmed = True
                            self._profile_overrides.pop(drive.device_path, None)
                        elif state == DriveState.DISC_DETECTED and label != old_label:
                            drive.last_error = None
                            self.clear_retry_selection(drive.device_path)
                        self._notify(drive, old_state, state)
                    elif drive.state in (DriveState.EMPTY.value, DriveState.TRAY_OPEN.value) and (
                        drive.last_error or drive.retry_selected_titles
                    ):
                        drive.last_error = None
                        self.clear_retry_selection(drive.device_path)
                        self._notify(drive, old_state, old_state)
            except Exception as e:
                logger.error("Error in drives poll loop: %s", e)

            await asyncio.sleep(self.poll_interval)

    def stop(self) -> None:
        self._running = False
