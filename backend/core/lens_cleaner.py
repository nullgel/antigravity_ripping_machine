"""
Optical Drive Lens Cleaning Utility for Antigravity Ripping Machine (AGRM)

Executes multi-phase cleaning cycles for brush-based optical lens cleaning discs.
"""

import asyncio
import ctypes
import fcntl
import logging
import os
import struct
import time
from typing import Callable, Optional, Dict, Any

logger = logging.getLogger("agrm.lens_cleaner")

# Linux CD-ROM ioctls
CDROMPLAYTRKIND = 0x5304
CDROMREADTOCHDR = 0x5305
CDROMREADTOCENTRY = 0x5306
CDROMSTOP = 0x5307
CDROMEJECT = 0x5309
CDROMCLOSETRAY = 0x5319
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS = 0x5327
CDROMREADAUDIO = 0x530e
CDROM_LBA = 0x01
CDROM_MSF = 0x02

CDS_NO_INFO = 0
CDS_NO_DISC = 1
CDS_TRAY_OPEN = 2
CDS_DRIVE_NOT_READY = 3
CDS_DISC_OK = 4


class cdrom_read_audio(ctypes.Structure):
    _fields_ = [
        ("lba", ctypes.c_int),
        ("addr_format", ctypes.c_uint8),
        ("pad", ctypes.c_uint8 * 3),
        ("nframes", ctypes.c_int),
        ("buf", ctypes.c_void_p),
    ]


def check_disc_status(device_path: str) -> int:
    """Returns CDROM_DRIVE_STATUS integer (CDS_DISC_OK, CDS_NO_DISC, CDS_TRAY_OPEN, etc)."""
    try:
        fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            return fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
        finally:
            os.close(fd)
    except Exception as e:
        logger.debug("Failed to query drive status for %s: %s", device_path, e)
        return CDS_NO_INFO


def get_disc_toc(device_path: str) -> tuple[int, int, list[dict], int]:
    """Reads Audio CD TOC header, track table, and lead-out LBA."""
    fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        tochdr = struct.pack("BB", 0, 0)
        hdr = fcntl.ioctl(fd, CDROMREADTOCHDR, tochdr)
        trk0, trk1 = struct.unpack("BB", hdr)

        tracks = []
        for trk in range(trk0, trk1 + 1):
            entry = struct.pack("BBB4sB", trk, 0, CDROM_MSF, b"\x00" * 4, 0)
            res = fcntl.ioctl(fd, CDROMREADTOCENTRY, entry)
            _, _, _, addr_bytes, _ = struct.unpack("BBB4sB", res)
            m, s, f, _ = struct.unpack("BBBB", addr_bytes)
            lba = (m * 60 + s) * 75 + f
            tracks.append({"track": trk, "m": m, "s": s, "f": f, "lba": lba})

        # Lead-out track
        entry = struct.pack("BBB4sB", 0xAA, 0, CDROM_MSF, b"\x00" * 4, 0)
        res = fcntl.ioctl(fd, CDROMREADTOCENTRY, entry)
        _, _, _, addr_bytes, _ = struct.unpack("BBB4sB", res)
        m, s, f, _ = struct.unpack("BBBB", addr_bytes)
        leadout_lba = (m * 60 + s) * 75 + f

        return trk0, trk1, tracks, leadout_lba
    finally:
        os.close(fd)


def perform_cleaning_sync(
    device_path: str,
    passes: int = 3,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    eject_on_finish: bool = True
) -> bool:
    """
    Synchronous execution of multi-phase optical lens cleaning routine.
    progress_callback(pct, phase, message)
    """
    st = check_disc_status(device_path)
    if st == CDS_TRAY_OPEN:
        # Attempt to retract tray first
        try:
            fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd, CDROMCLOSETRAY, 0)
            os.close(fd)
            time.sleep(3.0)
            st = check_disc_status(device_path)
        except Exception:
            pass

    if st != CDS_DISC_OK:
        raise RuntimeError(f"No disc detected in {device_path}. Please insert the cleaning disc and close the tray.")

    if progress_callback:
        progress_callback(5, 1, "Detecting cleaning disc structure and audio tracks...")

    try:
        _, _, tracks, leadout_lba = get_disc_toc(device_path)
        logger.info("[%s] Cleaning disc TOC loaded: %d tracks, lead-out LBA %d", device_path, len(tracks), leadout_lba)
    except Exception as e:
        logger.warning("[%s] Failed to read TOC (%s). Using fallback 60-second LBA span.", device_path, e)
        leadout_lba = 270000

    frames_chunk = 50
    buf = ctypes.create_string_buffer(2352 * frames_chunk)
    ra = cdrom_read_audio()
    ra.addr_format = CDROM_LBA
    ra.nframes = frames_chunk
    ra.buf = ctypes.cast(buf, ctypes.c_void_p)

    fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        # Phase 1: Track 1 & 2 Sequential Sweep (Primary Brush Zone)
        max_brush_lba = min(leadout_lba, 30000)
        step = frames_chunk
        total_steps = max(1, max_brush_lba // step)
        completed = 0

        for lba in range(0, max_brush_lba, step):
            ra.lba = lba
            try:
                fcntl.ioctl(fd, CDROMREADAUDIO, ra)
            except Exception:
                pass
            completed += 1
            if completed % 15 == 0 or completed == total_steps:
                pct = int(10 + (completed / total_steps) * 35) # 10% -> 45%
                if progress_callback:
                    progress_callback(pct, 1, f"Phase 1/3: Sweeping primary brush zone (LBA {lba}/{max_brush_lba})...")

        # Phase 2: Radial Sled Oscillation
        zones = [
            0,
            int(leadout_lba * 0.25),
            int(leadout_lba * 0.50),
            int(leadout_lba * 0.75),
            min(leadout_lba - 1000, int(leadout_lba * 0.95)),
        ]
        oscillation_path = zones + list(reversed(zones[:-1]))

        for p in range(1, passes + 1):
            if progress_callback:
                pct = 45 + int((p / passes) * 35) # 45% -> 80%
                progress_callback(pct, 2, f"Phase 2/3: Radial sled sweep {p}/{passes} (inner <-> outer radius)...")
            for target_lba in oscillation_path:
                for offset in range(0, 500, frames_chunk):
                    ra.lba = max(0, target_lba + offset)
                    try:
                        fcntl.ioctl(fd, CDROMREADAUDIO, ra)
                    except Exception:
                        pass
                time.sleep(0.2)

        # Phase 3: High-speed sustained spin pass
        if progress_callback:
            progress_callback(85, 3, "Phase 3/3: Sustained high-speed spin pass to dislodge micro-dust...")

        t_end = time.time() + 15
        cur_lba = 0
        while time.time() < t_end:
            ra.lba = cur_lba
            try:
                fcntl.ioctl(fd, CDROMREADAUDIO, ra)
            except Exception:
                pass
            cur_lba = (cur_lba + 500) % max(1, leadout_lba)
            time.sleep(0.05)

        # Stop spindle
        try:
            fcntl.ioctl(fd, CDROMSTOP, 0)
        except Exception:
            pass

    finally:
        os.close(fd)

    if eject_on_finish:
        if progress_callback:
            progress_callback(95, 3, "Halting spindle and ejecting optical tray...")
        try:
            fd_eject = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd_eject, CDROMEJECT, 0)
            os.close(fd_eject)
        except Exception as e:
            logger.warning("[%s] Could not eject tray after cleaning: %s", device_path, e)

    if progress_callback:
        progress_callback(100, 3, "Optical lens cleaning complete! Tray ejected.")

    return True


async def clean_optical_drive_lens(
    device_path: str,
    passes: int = 3,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    eject_on_finish: bool = True
) -> bool:
    """Asynchronously runs optical drive lens cleaning routine in a worker thread."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        perform_cleaning_sync,
        device_path,
        passes,
        progress_callback,
        eject_on_finish
    )
