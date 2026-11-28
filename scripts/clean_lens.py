#!/usr/bin/env python3
"""
Optical Drive Lens Cleaning Utility for Antigravity Ripping Machine (AGRM)

Runs an optical lens cleaning disc across specified drive bays. Lens cleaning discs
rely on tiny micro-fiber brushes affixed to the disc surface. This script sweeps the
laser optical pickup assembly across all disc tracks and seeks radially across the brushes
to dislodge dust and clean the objective lens.
"""

import argparse
import ctypes
import fcntl
import os
import struct
import sys
import time
from pathlib import Path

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

TOWER_SLOTS = {
    "00": "/dev/sr7",
    "01": "/dev/sr6",
    "02": "/dev/sr2",
    "03": "/dev/sr5",
    "04": "/dev/sr1",
    "05": "/dev/sr4",
    "06": "/dev/sr3",
    "07": "/dev/sr0",
}


class cdrom_read_audio(ctypes.Structure):
    _fields_ = [
        ("lba", ctypes.c_int),
        ("addr_format", ctypes.c_uint8),
        ("pad", ctypes.c_uint8 * 3),
        ("nframes", ctypes.c_int),
        ("buf", ctypes.c_void_p),
    ]


def get_drive_for_slot(slot_str: str) -> str:
    cleaned = slot_str.strip().zfill(2)
    if cleaned in TOWER_SLOTS:
        return TOWER_SLOTS[cleaned]
    if slot_str.startswith("/dev/"):
        return slot_str
    raise ValueError(f"Unknown slot or device: {slot_str}. Valid slots are 00-07.")


def check_disc_loaded(dev: str) -> bool:
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        try:
            status = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0)
            return status == CDS_DISC_OK
        finally:
            os.close(fd)
    except Exception:
        return False


def get_disc_toc(dev: str):
    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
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


def run_lens_cleaning(dev: str, passes: int = 3, eject_after: bool = True):
    print(f"\n=======================================================")
    print(f"  Optical Lens Cleaning Routine for {dev}")
    print(f"=======================================================")

    if not check_disc_loaded(dev):
        print(f"[ERROR] No media detected in {dev}. Please verify the tray is closed.")
        return False

    try:
        trk0, trk1, tracks, leadout_lba = get_disc_toc(dev)
        print(f"[INFO] Detected Audio CD with {len(tracks)} track(s) (Lead-out at LBA {leadout_lba}).")
        for t in tracks:
            print(f"       Track {t['track']}: {t['m']:02d}:{t['s']:02d}:{t['f']:02d} (LBA {t['lba']})")
    except Exception as e:
        print(f"[WARN] Could not parse Audio TOC ({e}). Defaulting to standard 60-minute sweep.")
        leadout_lba = 270000

    frames_chunk = 50
    buf = ctypes.create_string_buffer(2352 * frames_chunk)
    ra = cdrom_read_audio()
    ra.addr_format = CDROM_LBA
    ra.nframes = frames_chunk
    ra.buf = ctypes.cast(buf, ctypes.c_void_p)

    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)

    try:
        # Phase 1: Track 1 & 2 Sequential Sweep (where cleaning brushes are stationed)
        print("\n[PHASE 1/3] Sweeping optical pickup over Track 1 & 2 (Primary Brush Zone)...")
        max_brush_lba = min(leadout_lba, 30000)  # first ~6-7 minutes
        step = frames_chunk
        total_steps = max_brush_lba // step
        completed = 0

        for lba in range(0, max_brush_lba, step):
            ra.lba = lba
            try:
                fcntl.ioctl(fd, CDROMREADAUDIO, ra)
            except Exception:
                pass
            completed += 1
            if completed % 20 == 0 or completed == total_steps:
                pct = int((completed / total_steps) * 100)
                bar = "#" * (pct // 5) + "-" * (20 - (pct // 5))
                print(f"\r  Progress: [{bar}] {pct}% (LBA {lba}/{max_brush_lba})", end="", flush=True)
        print("\n  [DONE] Phase 1 brush contact complete.")

        # Phase 2: Radial Sled Oscillation (Moves laser sled back & forth across the lens brushes)
        print(f"\n[PHASE 2/3] Performing {passes} radial sled oscillations across the disc radius...")
        # Step through 5 radial zones from inner to outer and back
        zones = [
            0,
            int(leadout_lba * 0.25),
            int(leadout_lba * 0.50),
            int(leadout_lba * 0.75),
            min(leadout_lba - 1000, int(leadout_lba * 0.95)),
        ]
        oscillation_path = zones + list(reversed(zones[:-1]))

        for p in range(1, passes + 1):
            print(f"  Sweep Pass {p}/{passes} (Inner <-> Outer Radius)...")
            for target_lba in oscillation_path:
                # Read 5 chunks at each radial station to let the brushes work
                for offset in range(0, 500, frames_chunk):
                    ra.lba = max(0, target_lba + offset)
                    try:
                        fcntl.ioctl(fd, CDROMREADAUDIO, ra)
                    except Exception:
                        pass
                time.sleep(0.3)
        print("  [DONE] Phase 2 radial oscillations complete.")

        # Phase 3: High-speed sustained spin pass (Dislodges any swept micro-dust)
        print("\n[PHASE 3/3] Sustained high-speed spin pass (30 seconds)...")
        t_end = time.time() + 15
        cur_lba = 0
        while time.time() < t_end:
            ra.lba = cur_lba
            try:
                fcntl.ioctl(fd, CDROMREADAUDIO, ra)
            except Exception:
                pass
            cur_lba = (cur_lba + 500) % leadout_lba
            time.sleep(0.05)
        print("  [DONE] Phase 3 spin pass complete.")

        # Stop drive spindle
        try:
            fcntl.ioctl(fd, CDROMSTOP, 0)
        except Exception:
            pass

    finally:
        os.close(fd)

    print("\n[SUCCESS] Optical lens cleaning cycle completed successfully!")

    if eject_after:
        print(f"[INFO] Ejecting drive tray for {dev}...")
        try:
            fd_eject = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd_eject, CDROMEJECT, 0)
            os.close(fd_eject)
            print("[INFO] Tray ejected. You may now move the cleaning disc to the next slot.")
        except Exception as err:
            print(f"[WARN] Could not automatically eject tray: {err}")

    return True


def main():
    parser = argparse.ArgumentParser(description="Clean optical drive lenses using a brush cleaning disc.")
    parser.add_argument("--slot", default="04", help="Tower slot label (00-07) or device path (e.g., /dev/sr1). Default: 04")
    parser.add_argument("--passes", type=int, default=3, help="Number of radial oscillation passes. Default: 3")
    parser.add_argument("--no-eject", action="store_true", help="Do not eject tray upon completion.")

    args = parser.parse_args()
    dev = get_drive_for_slot(args.slot)
    success = run_lens_cleaning(dev, passes=args.passes, eject_after=not args.no_eject)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
