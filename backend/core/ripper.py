import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import AsyncGenerator, Callable, Optional

logger = logging.getLogger("agrm.ripper")

MAKEMKV_META_FILENAME = ".agrm_makemkv_meta.json"


def _track_sort_key(p: Path) -> int:
    m = re.search(r'_t(\d+)', p.stem)
    if m:
        return int(m.group(1))
    m = re.search(r'title_(\d+)', p.stem)
    if m:
        return int(m.group(1))
    m = re.search(r'(\d+)', p.stem)
    return int(m.group(1)) if m else 999


_MAKEMKV_BANNER_RE = re.compile(
    r"^(?:"
    r"makemkv\s+v[\d.]+\s+.*\bstarted\b|"
    r"the\s+new\s+version\s+[\d.]+\s+is\s+available\s+for\s+download|"
    r"using\s+direct\s+disc\s+access\s+mode|"
    r"using\s+libre\s?drive\s+mode|"
    r"opening\s+(?:dvd|blu-?ray)\s+disc"
    r")",
    re.IGNORECASE,
)


def _summarize_makemkv_errors(error_messages: list[str], fallback: str) -> str:
    """Joins the last 3 meaningful MakeMKV messages, excluding routine startup/update banners."""
    if not error_messages:
        return fallback
    filtered = [m for m in error_messages if m and not _MAKEMKV_BANNER_RE.search(m.strip())]
    chosen = filtered[-3:] if filtered else error_messages[-3:]
    return "; ".join(chosen) if chosen else fallback


def _write_makemkv_meta_sidecar(
    output_dir: Path,
    actual_files: list[Path],
    makemkv_title_meta: dict[int, dict],
    is_selective: bool,
) -> None:
    if not makemkv_title_meta:
        return
    try:
        sidecar_path = output_dir / MAKEMKV_META_FILENAME
        meta_by_filename: dict[str, dict] = {}
        if is_selective and sidecar_path.exists():
            try:
                loaded = json.loads(sidecar_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta_by_filename.update(loaded)
            except Exception:
                pass
        file_by_idx = {_track_sort_key(f): f.name for f in actual_files}
        for t_idx, meta in makemkv_title_meta.items():
            fname = meta.get("filename") or file_by_idx.get(t_idx)
            if fname:
                meta_by_filename[fname] = {"title_idx": t_idx, **meta}
        if meta_by_filename:
            sidecar_path.write_text(
                json.dumps(meta_by_filename, indent=2),
                encoding="utf-8",
            )
    except Exception as meta_err:
        logger.debug("Could not write MakeMKV metadata sidecar in %s: %s", output_dir, meta_err)


class PartialExtractionError(RuntimeError):
    """Raised when MakeMKV hits non-CSS extraction failures or incomplete title counts."""

    def __init__(
        self,
        message: str,
        saved_files: Optional[list[Path]] = None,
        failed_count: int = 0,
        total_titles: int = 0,
        makemkv_titles: Optional[dict[int, int]] = None,
        is_read_error: bool = False,
    ):
        super().__init__(message)
        self.saved_files = list(saved_files or [])
        self.failed_count = failed_count
        self.total_titles = total_titles
        self.makemkv_titles = dict(makemkv_titles or {})
        self.is_read_error = is_read_error


class HardwareCSSError(PartialExtractionError):
    """Raised when drive hardware rejects encrypted DVD sectors due to CSS auth loss or failure."""


class RipCancelledError(RuntimeError):
    """Raised when MakeMKV extraction is explicitly cancelled by user/eject."""


class MakeMKVRipper:
    """Manages MakeMKV robotic-mode disc ripping with isolated per-drive process tracking."""

    _DMESG_TS_RE = re.compile(r"^\s*\[\s*(\d+(?:\.\d+)?)\s*\]")
    DISC_OPEN_TIMEOUT: float = 120.0          # Max seconds without stdout while opening disc / analyzing DVD VM
    MAX_DISC_OPEN_DURATION: float = 300.0     # Hard cap at 0.0% open phase with zero output even if stdout trickles
    ACTIVE_RIP_TIMEOUT: float = 360.0         # Max seconds without stdout while actively writing MKVs
    HEAVY_OPEN_STAGES: tuple[str, ...] = (
        "decrypting",
        "analyzing seamless",
        "seamless segment",
        "complex multiplex",
    )
    HEAVY_DISC_OPEN_TIMEOUT: float = 240.0       # Quiet stdout grace during CSS decryption / seamless analysis
    HEAVY_MAX_DISC_OPEN_DURATION: float = 600.0  # Hard cap (10 min) for legitimate heavy DVD/BD open phases

    @classmethod
    def _is_heavy_open_stage(cls, op_name: str) -> bool:
        """Returns True when MakeMKV is in a known long-running decryption or seamless-segment scan stage."""
        op_l = (op_name or "").lower()
        return any(tok in op_l for tok in cls.HEAVY_OPEN_STAGES)

    @staticmethod
    def _probe_mkv_duration(path: Path) -> Optional[float]:
        """Returns MKV duration in seconds, -1.0 if ffprobe is unavailable, or None if corrupt/unprobeable."""
        try:
            res = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except FileNotFoundError:
            return -1.0
        except Exception:
            return None
        if res.returncode != 0:
            return None
        raw = (res.stdout or "").strip()
        if not raw or raw.upper() == "N/A":
            return None
        try:
            dur = float(raw)
        except ValueError:
            return None
        return dur if dur > 0 else None

    @classmethod
    def _filter_healthy_stalled_mkvs(
        cls,
        output_dir: Path,
        makemkv_titles: dict[int, int],
        makemkv_title_meta: Optional[dict[int, dict]] = None,
    ) -> list[Path]:
        """Keeps completed healthy MKV files after a mid-rip stall and unlinks corrupt/truncated ones."""
        expected_by_name: dict[str, int] = {}
        if makemkv_title_meta:
            for t_idx, meta in makemkv_title_meta.items():
                fname = meta.get("filename")
                dur = meta.get("duration_seconds") or makemkv_titles.get(t_idx)
                if fname and dur:
                    expected_by_name[fname] = int(dur)

        healthy: list[Path] = []
        candidates = sorted(
            [f for f in output_dir.glob("*.mkv") if f.is_file() and not f.name.startswith(".")],
            key=_track_sort_key,
        )
        for f in candidates:
            try:
                size_bytes = f.stat().st_size
            except OSError:
                continue
            if size_bytes == 0:
                logger.warning("Removing empty stalled MKV file: %s", f.name)
                f.unlink(missing_ok=True)
                continue

            probed_dur = cls._probe_mkv_duration(f)
            if probed_dur == -1.0:
                if size_bytes > 10 * 1024 * 1024:
                    healthy.append(f)
                else:
                    logger.warning(
                        "ffprobe unavailable; removing small incomplete stalled MKV file: %s (%d bytes)",
                        f.name,
                        size_bytes,
                    )
                    f.unlink(missing_ok=True)
                continue

            if probed_dur is None or probed_dur <= 0:
                logger.warning("Removing corrupt/unfinalized stalled MKV file: %s", f.name)
                f.unlink(missing_ok=True)
                continue

            expected_dur = expected_by_name.get(f.name) or makemkv_titles.get(_track_sort_key(f))
            if expected_dur and expected_dur > 0 and probed_dur < expected_dur * 0.90:
                logger.warning(
                    "Removing truncated stalled MKV file: %s (probed %.1fs vs expected %ds)",
                    f.name,
                    probed_dur,
                    expected_dur,
                )
                f.unlink(missing_ok=True)
                continue

            healthy.append(f)

        return healthy

    def __init__(self, makemkvcon_bin: str = "makemkvcon", sdf_stop: str = ""):
        self.makemkvcon_bin = makemkvcon_bin
        self.sdf_stop = (sdf_stop or "").strip().strip('"').strip("'")
        self._active_processes: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled_devices: set[str] = set()
        self._launch_lock = asyncio.Lock()

    def is_cancelled(self, device: str) -> bool:
        """Returns True if extraction on device was marked cancelled."""
        return device in self._cancelled_devices

    def clear_cancelled(self, device: str) -> None:
        """Clears cancellation flag for device once handled or before a new rip."""
        self._cancelled_devices.discard(device)

    def has_active_process(self, device: str) -> bool:
        """Returns True if MakeMKV currently has an active subprocess for device."""
        return device in self._active_processes

    def set_sdf_stop(self, sdf_stop: Optional[str]) -> None:
        """Updates the MakeMKV SDF_STOP drive identifier string used when launching makemkvcon."""
        self.sdf_stop = (sdf_stop or "").strip().strip('"').strip("'")

    def _makemkv_env(self) -> dict[str, str]:
        """Builds subprocess environment including SDF_STOP when configured."""
        env = dict(os.environ)
        if self.sdf_stop:
            env["SDF_STOP"] = self.sdf_stop
        return env

    def _resolve_binary(self) -> str:
        candidates = [
            self.makemkvcon_bin,
            "/snap/bin/makemkvcon",
            "/usr/bin/makemkvcon",
            shutil.which("makemkvcon") or ""
        ]
        for c in candidates:
            if c and os.path.exists(c) and os.access(c, os.X_OK):
                return c
        return self.makemkvcon_bin

    @staticmethod
    def _get_dmesg_lines() -> list[str]:
        try:
            res = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=3)
            return res.stdout.splitlines()
        except Exception:
            return []

    @classmethod
    def _parse_dmesg_timestamp(cls, line: str) -> Optional[float]:
        """Parses the leading kernel monotonic timestamp from a dmesg line."""
        m = cls._DMESG_TS_RE.match(line)
        if not m:
            return None
        try:
            return float(m.group(1))
        except ValueError:
            return None

    @classmethod
    def _get_dmesg_marker(cls, lines: list[str]) -> tuple[Optional[float], int]:
        """Captures the latest kernel timestamp and line count before an operation."""
        for line in reversed(lines):
            ts = cls._parse_dmesg_timestamp(line)
            if ts is not None:
                return ts, len(lines)
        return None, len(lines)

    def check_scrambled_errors(
        self,
        device: str,
        since_line_count: int | tuple[Optional[float], int] = 0,
    ) -> bool:
        """Checks kernel logs for SCSI sense errors indicating CSS scrambled sector read rejections."""
        dev_name = Path(device).name
        lines = self._get_dmesg_lines()
        if isinstance(since_line_count, tuple):
            since_ts, since_count = since_line_count
        else:
            since_ts, since_count = None, since_line_count

        if since_ts is not None:
            new_lines = [
                line for line in lines
                if (ts := self._parse_dmesg_timestamp(line)) is not None and ts > since_ts
            ]
        else:
            new_lines = lines[since_count:] if 0 <= since_count < len(lines) else []

        for line in new_lines:
            if f"[{dev_name}]" in line or f"{dev_name}:" in line or f"dev {dev_name}" in line:
                if "scrambled sector" in line.lower() or "read of scrambled sector" in line.lower():
                    return True
        return False

    async def get_disc_info(self, device: str = "/dev/sr0", min_length_seconds: int = 120) -> dict:
        """Runs makemkvcon info to inspect titles, track lengths, and chapter markers."""
        binary = self._resolve_binary()
        cmd = [binary, "-r", "--noscan", "info", f"dev:{device}", f"--minlength={int(min_length_seconds)}"]
        logger.info("Executing: %s", " ".join(cmd))

        async with self._launch_lock:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._makemkv_env(),
            )
            await asyncio.sleep(0.5)

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=180.0)
        except asyncio.CancelledError:
            try:
                proc.kill()
            except Exception:
                pass
            raise
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            stdout = b""
            if self.check_scrambled_errors(device):
                logger.warning("MakeMKV info timed out due to scrambled sector errors on %s", device)

        titles = []
        disc_title = "Unknown Disc"

        for line in stdout.decode("utf-8", errors="ignore").splitlines():
            line = line.strip()
            # CINFO:2,0,"Disc Name"
            if line.startswith("CINFO:2,0,"):
                disc_title = line.split(",", 2)[2].strip('"')
            # TINFO:title_idx,code,param,value
            elif line.startswith("TINFO:"):
                parts = line[6:].split(",", 3)
                if len(parts) >= 4:
                    t_idx = int(parts[0])
                    code = int(parts[1])
                    val = parts[3].strip('"')

                    if len(titles) <= t_idx:
                        titles.extend([{} for _ in range(t_idx - len(titles) + 1)])

                    titles[t_idx]["index"] = t_idx
                    if code == 2:  # Title name
                        titles[t_idx]["name"] = val
                    elif code == 9:  # Duration (HH:MM:SS)
                        titles[t_idx]["duration"] = val
                        m_dur = re.match(r'^(\d+):(\d+)(?::(\d+))?$', val)
                        if m_dur:
                            if m_dur.group(3) is not None:
                                dur_s = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + int(m_dur.group(3))
                            else:
                                dur_s = int(m_dur.group(1)) * 60 + int(m_dur.group(2))
                            titles[t_idx]["duration_seconds"] = dur_s
                    elif code == 10:  # File size
                        titles[t_idx]["size"] = val
                    elif code == 8:  # Chapter count
                        titles[t_idx]["chapters"] = int(val) if val.isdigit() else val
                    elif code == 16:  # Source playlist / stream (e.g. 00800.mpls)
                        titles[t_idx]["source_file"] = val
                    elif code == 26:  # Segment map (e.g. 1,2,5)
                        titles[t_idx]["segment_map"] = [s.strip() for s in val.split(",") if s.strip()]
                    elif code == 27:  # Output filename
                        titles[t_idx]["filename"] = val

        valid_titles = [t for t in titles if t.get("duration")]
        return {
            "disc_title": disc_title,
            "device": device,
            "title_count": len(valid_titles),
            "titles": valid_titles
        }

    async def rip_disc(
        self,
        device: str,
        output_dir: Path,
        min_length_seconds: int = 120,
        progress_callback: Optional[Callable[..., None]] = None,
        disc_type: Optional[str] = None,
        on_disc_title: Optional[Callable[[str], None]] = None,
        title_spec: str = "all",
    ) -> list[Path]:
        """
        Rips selected or all valid titles from optical disc to output_dir with an isolated process per drive.
        Emits progress (0.0 to 100.0), operation strings, ETA, and live optical read speed via progress_callback.
        Monitors for hardware CSS authentication errors and process hangs.
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        self._cancelled_devices.discard(device)
        binary = self._resolve_binary()
        spec = str(title_spec or "all").strip() or "all"
        is_selective = spec.lower() != "all"
        cmd = [
            binary,
            "-r",
            "--noscan",
            "--progress=-stdout",
            f"--minlength={min_length_seconds}",
            "mkv",
            f"dev:{device}",
            spec,
            str(output_dir)
        ]
        logger.info("Starting MakeMKV rip on %s: %s", device, " ".join(cmd))

        dmesg_baseline = self._get_dmesg_marker(self._get_dmesg_lines())

        import inspect as _inspect

        proc = None

        async def _cleanup_proc() -> None:
            self._active_processes.pop(device, None)
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    wait_res = proc.wait()
                    if _inspect.isawaitable(wait_res):
                        await asyncio.wait_for(wait_res, timeout=5.0)
                except Exception:
                    pass

        # Stagger concurrent starts by 8.0s so drives don't contend for initial SCSI probe
        try:
            async with self._launch_lock:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=self._makemkv_env(),
                )
                self._active_processes[device] = proc
                await asyncio.sleep(8.0)
        except BaseException:
            await _cleanup_proc()
            raise

        ripped_files = []
        current_title_progress = 0.0
        total_progress = 0.0
        max_reported_progress = 0.0
        is_saving_titles = False
        current_op = "Opening disc"
        error_messages = []
        has_scrambled_error = False
        has_read_error = False
        failed_title_count = 0
        total_qualifying_titles = 0
        makemkv_titles: dict[int, int] = {}
        makemkv_title_meta: dict[int, dict] = {}
        rip_start_time: Optional[float] = None
        samples: list[tuple[float, float]] = []
        last_eta: Optional[int] = None
        last_file_bytes = 0
        last_read_bytes = 0
        last_write_bytes = 0
        last_wchar = 0
        heavy_stage_io_seeded = False
        last_growth_time = time.monotonic()
        last_progress_tick = time.monotonic()
        title_discovered = False
        last_title_check = 0.0

        # Optical read speed tracking state
        speed_byte_samples: list[tuple[float, int]] = []
        last_speed_check_time = 0.0
        current_read_speed_mb: Optional[float] = None
        current_read_speed_mult: Optional[float] = None
        base_1x_mb = 4.5 if (disc_type and "BD" in disc_type.upper()) else 1.385

        def _get_read_bytes() -> int:
            if proc.pid:
                try:
                    io_path = Path(f"/proc/{proc.pid}/io")
                    if io_path.exists():
                        with open(io_path) as io_f:
                            for l in io_f:
                                if l.startswith("rchar:"):
                                    return int(l.split()[1])
                except Exception:
                    pass
            # Fallback to output directory written file bytes
            try:
                return sum(f.stat().st_size for f in output_dir.glob("*.mkv") if f.is_file() and not f.name.startswith("."))
            except Exception:
                return 0

        def _notify_progress(pct: float, op: str, eta: Optional[int]):
            if progress_callback:
                try:
                    progress_callback(pct, op, eta, current_read_speed_mb, current_read_speed_mult)
                except TypeError:
                    progress_callback(pct, op, eta)

        def _output_mkv_bytes() -> int:
            try:
                return sum(f.stat().st_size for f in output_dir.glob("*.mkv") if f.is_file() and not f.name.startswith("."))
            except Exception:
                return 0

        async def _abort_stalled(log_msg: str, err_msg: str) -> None:
            is_scrambled = has_scrambled_error or self.check_scrambled_errors(device, dmesg_baseline)
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass
            if is_scrambled:
                logger.error("MakeMKV hung due to hardware CSS scrambled sector rejection on %s. Terminating process.", device)
                partial_files = [
                    f for f in output_dir.glob("*.mkv")
                    if f.is_file() and not f.name.startswith(".") and f.stat().st_size > 10 * 1024 * 1024
                ]
                raise HardwareCSSError(
                    f"Hardware CSS Error on {device}: The drive hardware rejected reading encrypted DVD sectors "
                    "('Read of scrambled sector without authentication'). This drive enforces RPC-2 region restrictions "
                    "and cannot authenticate CSS for this disc. The tray will remain closed; please try another drive bay.",
                    saved_files=partial_files,
                    is_read_error=True,
                )
            if is_saving_titles or total_progress > 0.0 or _output_mkv_bytes() > 0:
                healthy_files = await asyncio.to_thread(
                    self._filter_healthy_stalled_mkvs,
                    output_dir,
                    makemkv_titles,
                    makemkv_title_meta,
                )
                if healthy_files:
                    _write_makemkv_meta_sidecar(output_dir, healthy_files, makemkv_title_meta, is_selective)
                    expected_total = max(total_qualifying_titles, len(healthy_files) + 1)
                    missing_count = max(1, expected_total - len(healthy_files))
                    logger.warning(
                        "%s Preserved %d healthy completed track(s) for salvage/continuation.",
                        log_msg,
                        len(healthy_files),
                    )
                    raise PartialExtractionError(
                        err_msg,
                        saved_files=healthy_files,
                        failed_count=missing_count,
                        total_titles=expected_total,
                        makemkv_titles=makemkv_titles,
                        is_read_error=has_read_error,
                    )
            if has_read_error and "read error" not in err_msg.lower():
                log_msg = f"{log_msg} [SCSI medium/read error]"
                err_msg = f"{err_msg} (SCSI medium/read error detected)"
            logger.warning("%s", log_msg)
            raise RuntimeError(err_msg)

        def _read_proc_io() -> tuple[int, int, int]:
            """Reads Linux /proc/<pid>/io counters (read_bytes, write_bytes, wchar)."""
            if not proc.pid:
                return 0, 0, 0
            r_bytes = 0
            w_bytes = 0
            w_char = 0
            try:
                io_path = Path(f"/proc/{proc.pid}/io")
                if io_path.exists():
                    with open(io_path) as io_f:
                        for l in io_f:
                            if l.startswith("read_bytes:"):
                                r_bytes = int(l.split()[1])
                            elif l.startswith("write_bytes:"):
                                w_bytes = int(l.split()[1])
                            elif l.startswith("wchar:"):
                                w_char = int(l.split()[1])
            except Exception:
                pass
            return r_bytes, w_bytes, w_char

        async def _check_open_phase_timeout(now_mono: float) -> None:
            if is_saving_titles or total_progress != 0.0 or ripped_files:
                return
            max_open_dur = (
                self.HEAVY_MAX_DISC_OPEN_DURATION
                if self._is_heavy_open_stage(current_op)
                else self.MAX_DISC_OPEN_DURATION
            )
            if (now_mono - open_phase_start) >= max_open_dur and _output_mkv_bytes() == 0:
                await _abort_stalled(
                    f"MakeMKV stalled on {device}: Opening disc exceeded {int(max_open_dur)}s at 0.0% "
                    f"during '{current_op}' with no titles written. Terminating process.",
                    f"MakeMKV stalled on {device}: Opening disc exceeded {int(max_open_dur)}s at 0.0% "
                    f"during '{current_op}' with no titles written. The disc may have read errors or copy protection.",
                )

        open_phase_start = time.monotonic()

        try:
            # Notify initial opening state so UI immediately reflects active work
            _notify_progress(0.0, "Opening disc & reading TOC...", None)
            assert proc.stdout is not None
            while True:
                # Dynamic timeout based on phase
                if total_progress == 0.0 and not ripped_files:
                    timeout = (
                        self.HEAVY_DISC_OPEN_TIMEOUT
                        if self._is_heavy_open_stage(current_op)
                        else self.DISC_OPEN_TIMEOUT
                    )
                else:
                    timeout = self.ACTIVE_RIP_TIMEOUT
                try:
                    line_bytes = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
                except asyncio.TimeoutError:
                    if proc.returncode is None:
                        curr_file_bytes = _output_mkv_bytes()
                        now_mono = time.monotonic()
                        await _check_open_phase_timeout(now_mono)

                        # Check actual block I/O read_bytes (and write_bytes/wchar during heavy SG_IO decryption)
                        curr_read_bytes, curr_write_bytes, curr_wchar = _read_proc_io()

                        if curr_read_bytes >= last_read_bytes + (1024 * 1024):
                            last_read_bytes = curr_read_bytes
                            last_growth_time = now_mono
                            mb_read = curr_read_bytes // (1024 * 1024)
                            logger.info("MakeMKV stdout quiet on %s but actively reading disc sectors (%d MB read). Continuing rip...",
                                        device, mb_read)
                            scan_label = (
                                f"Scanning disc structure ({mb_read} MB read)..."
                                if current_op.lower() in ("opening disc", "")
                                else f"{current_op} ({mb_read} MB read)..."
                            )
                            _notify_progress(0.0, scan_label, None)
                            continue
                        elif self._is_heavy_open_stage(current_op):
                            delta_w = max(curr_write_bytes - last_write_bytes, curr_wchar - last_wchar)
                            if delta_w >= (64 * 1024):
                                last_write_bytes = max(last_write_bytes, curr_write_bytes)
                                last_wchar = max(last_wchar, curr_wchar)
                                last_growth_time = now_mono
                                logger.info(
                                    "MakeMKV stdout quiet on %s during '%s' but actively processing (+%d KB state I/O). Continuing rip...",
                                    device,
                                    current_op,
                                    delta_w // 1024,
                                )
                                _notify_progress(0.0, f"{current_op} (active)...", None)
                                continue
                        if curr_file_bytes > last_file_bytes:
                            last_file_bytes = curr_file_bytes
                            last_growth_time = now_mono
                            logger.info("MakeMKV stdout quiet on %s but files actively growing (%d MB written). Continuing rip...",
                                        device, curr_file_bytes // (1024 * 1024))
                            continue
                        elif (curr_file_bytes > 0 or last_read_bytes > 0) and (now_mono - last_growth_time) < 180.0:
                            # Files exist or real disc sectors were read recently
                            continue

                        await _abort_stalled(
                            f"MakeMKV stalled on {device} (no output for {int(timeout)}s with progress={total_progress:.1f}%). Terminating process.",
                            f"MakeMKV stalled on {device}: No response received for {int(timeout)}s during '{current_op}'. "
                            "The disc may be unreadable or copy-protected.",
                        )
                    break

                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="ignore").strip()

                if line.startswith("MSG:"):
                    parts = line[4:].split(",", 3)
                    if len(parts) >= 4:
                        msg_text = parts[3].split('","')[0].strip('"')
                        error_messages.append(msg_text)
                        msg_upper = msg_text.upper()
                        if "SCRAMBLED SECTOR" in msg_upper:
                            has_scrambled_error = True
                        if any(tok in msg_upper for tok in ("READ ERROR", "MEDIUM ERROR", "UNCORRECTABLE", "FAILED TO SAVE TITLE")):
                            has_read_error = True
                        if "FAILED TO SAVE TITLE" in msg_upper:
                            failed_title_count += 1
                        m_fail = re.search(r'(\d+)\s+titles?\s+failed', msg_text, re.IGNORECASE)
                        if m_fail:
                            failed_title_count = max(failed_title_count, int(m_fail.group(1)))

                if line.startswith("TINFO:"):
                    parts = line[6:].split(",", 3)
                    if len(parts) >= 4:
                        try:
                            t_idx = int(parts[0])
                            code = int(parts[1])
                            val = parts[3].strip().strip('"')
                            meta = makemkv_title_meta.setdefault(t_idx, {})
                            if code == 8:
                                if val.isdigit():
                                    meta["chapters"] = int(val)
                            elif code == 9:
                                m_dur = re.match(r'^(\d+):(\d+)(?::(\d+))?$', val)
                                if m_dur:
                                    if m_dur.group(3) is not None:
                                        dur_s = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + int(m_dur.group(3))
                                    else:
                                        dur_s = int(m_dur.group(1)) * 60 + int(m_dur.group(2))
                                    makemkv_titles[t_idx] = dur_s
                                    meta["duration_seconds"] = dur_s
                            elif code == 16 and val:
                                meta["source_file"] = val
                            elif code == 25:
                                if val.isdigit():
                                    meta["segment_count"] = int(val)
                            elif code == 26 and val:
                                segs = [s.strip() for s in val.split(",") if s.strip()]
                                if segs:
                                    meta["segment_map"] = segs
                            elif code == 27 and val:
                                meta["filename"] = Path(val).name
                        except Exception:
                            pass

                if line.startswith("CINFO:2,0,"):
                    parts = line.split(",", 2)
                    if len(parts) >= 3:
                        dt = parts[2].strip('"').strip()
                        if dt and on_disc_title:
                            try:
                                on_disc_title(dt)
                            except Exception as te:
                                logger.debug("[%s] on_disc_title callback error: %s", device, te)

                if line.startswith("TCOUNT:"):
                    try:
                        total_qualifying_titles = int(line[7:].strip())
                    except Exception:
                        pass

                # Parse PRGC:code,id,name
                if line.startswith("PRGC:"):
                    parts = line[5:].split(",", 2)
                    if len(parts) >= 3:
                        current_op = parts[2].strip('"')
                        op_lower = current_op.lower()
                        if self._is_heavy_open_stage(current_op) and not heavy_stage_io_seeded:
                            _, last_write_bytes, last_wchar = _read_proc_io()
                            heavy_stage_io_seeded = True
                        if ("saving" in op_lower or "copy" in op_lower or "mkv" in op_lower) and not is_saving_titles:
                            is_saving_titles = True
                            rip_start_time = None
                            samples.clear()
                            speed_byte_samples.clear()
                            last_speed_check_time = 0.0
                            current_read_speed_mb = None
                            current_read_speed_mult = None
                            last_eta = None
                            total_progress = 0.0
                            max_reported_progress = 0.0
                        _notify_progress(total_progress, current_op, last_eta)

                # Parse PRGV:cur,total,max
                elif line.startswith("PRGV:"):
                    parts = line[5:].split(",")
                    if len(parts) >= 3:
                        try:
                            cur = float(parts[0])
                            total = float(parts[1])
                            max_val = float(parts[2])
                            if max_val > 0:
                                now = time.monotonic()
                                if not is_saving_titles:
                                    # Disc open / TOC scan phase: do NOT report as rip progress
                                    total_progress = 0.0
                                    last_eta = None
                                    _notify_progress(0.0, current_op, None)
                                else:
                                    current_title_progress = (cur / max_val) * 100.0
                                    raw_pct = (total / max_val) * 100.0
                                    # Strictly monotonic and capped below 100% while process is still executing
                                    total_progress = max(max_reported_progress, min(99.0, raw_pct))
                                    max_reported_progress = total_progress

                                    # Update optical read speed telemetry
                                    if now - last_speed_check_time >= 0.5:
                                        last_speed_check_time = now
                                        curr_bytes = _get_read_bytes()
                                        if curr_bytes > 0:
                                            prev_sample = speed_byte_samples[-1] if speed_byte_samples else None
                                            speed_byte_samples.append((now, curr_bytes))
                                            # Keep samples within last 8.0 seconds, always preserving at least the prior sample
                                            speed_byte_samples = [(t, b) for t, b in speed_byte_samples if now - t <= 8.0]
                                            if len(speed_byte_samples) < 2 and prev_sample and (now - prev_sample[0] <= 60.0):
                                                speed_byte_samples.insert(0, prev_sample)
                                            if len(speed_byte_samples) >= 2:
                                                dt_speed = speed_byte_samples[-1][0] - speed_byte_samples[0][0]
                                                db_speed = speed_byte_samples[-1][1] - speed_byte_samples[0][1]
                                                if dt_speed >= 0.5 and db_speed >= 0:
                                                    instant_mb = (db_speed / dt_speed) / (1024 * 1024)
                                                    if instant_mb >= 0.2:
                                                        if current_read_speed_mb is None:
                                                            current_read_speed_mb = instant_mb
                                                        else:
                                                            current_read_speed_mb = (0.65 * instant_mb) + (0.35 * current_read_speed_mb)
                                                        current_read_speed_mult = current_read_speed_mb / base_1x_mb

                                    if rip_start_time is None and total_progress >= 0.1:
                                        rip_start_time = now

                                    eta_seconds = last_eta
                                    if rip_start_time and (now - rip_start_time) >= 15.0 and total_progress >= 1.0:
                                        samples.append((now, total_progress))
                                        # Keep samples within last 60 seconds to span inter-title gaps
                                        samples = [(t, p) for t, p in samples if now - t <= 60.0]

                                        elapsed_total = now - rip_start_time
                                        rate_total = total_progress / elapsed_total if elapsed_total > 0 else 0.0

                                        dt = now - samples[0][0]
                                        dp = total_progress - samples[0][1]

                                        if dt >= 10.0 and dp >= 0.1:
                                            rate_window = dp / dt
                                            effective_rate = (rate_window * 0.75) + (rate_total * 0.25)
                                            if effective_rate > 0.005:
                                                rem_pct = max(0.0, 100.0 - total_progress)
                                                raw_eta = int(rem_pct / effective_rate)
                                                if last_eta is not None:
                                                    if raw_eta < last_eta:
                                                        # Responsive downward adjustment when drive speeds up / recovers from stall
                                                        target_eta = int(0.50 * raw_eta + 0.50 * last_eta)
                                                        max_step_down = max(30, int(0.35 * last_eta))
                                                        eta_seconds = max(raw_eta, max(last_eta - max_step_down, target_eta))
                                                    else:
                                                        # Heavily damped upward adjustment to filter out momentary inter-title pauses
                                                        target_eta = int(0.15 * raw_eta + 0.85 * last_eta)
                                                        max_step_up = max(10, int(0.10 * last_eta))
                                                        eta_seconds = min(last_eta + max_step_up, target_eta)
                                                else:
                                                    eta_seconds = raw_eta
                                                last_eta = min(5400, max(0, eta_seconds))
                                        elif last_eta is not None and last_eta > 0:
                                            # Inter-title transition or optical track pause: smoothly count down
                                            time_since_tick = now - last_progress_tick
                                            if time_since_tick >= 1.0:
                                                last_eta = max(1, last_eta - int(time_since_tick))
                                                eta_seconds = last_eta

                                    last_progress_tick = now

                                    # Early disc title detection from output directory files
                                    if on_disc_title and not title_discovered and (now - last_title_check) >= 2.0:
                                        last_title_check = now
                                        for f in output_dir.glob("*.mkv"):
                                            stem = re.sub(r'_t\d+$', '', f.stem).strip()
                                            clean = re.sub(r'(\(.*?\))[\s\-_]+[A-Za-z]\d*$', r'\1', stem).strip()
                                            clean_no_noise = re.sub(r'[-_][A-Za-z]\d*$', '', clean).strip()
                                            if clean_no_noise:
                                                title_discovered = True
                                                try:
                                                    on_disc_title(clean_no_noise)
                                                except Exception as te:
                                                    logger.debug("[%s] on_disc_title callback error: %s", device, te)
                                                break

                                    _notify_progress(total_progress, current_op, last_eta)
                        except Exception:
                            pass

                # Detect saved files
                elif "was saved as" in line or "Saving to" in line or "saving to" in line.lower():
                    if not is_saving_titles:
                        is_saving_titles = True
                        rip_start_time = None
                        samples.clear()
                        speed_byte_samples.clear()
                        last_speed_check_time = 0.0
                        current_read_speed_mb = None
                        current_read_speed_mult = None
                        last_eta = None
                        total_progress = 0.0
                        max_reported_progress = 0.0
                    m = re.search(r'saved as file (.*?\.mkv)', line, re.IGNORECASE)
                    if not m:
                        m = re.search(r'Saving to (.*?\.mkv)', line, re.IGNORECASE)
                    if m:
                        fpath = output_dir / Path(m.group(1)).name
                        if fpath not in ripped_files:
                            ripped_files.append(fpath)
                            if on_disc_title:
                                stem_prefix = re.sub(r'_t\d+$', '', fpath.stem).strip()
                                clean_prefix = re.sub(r'[-_][A-Za-z]\d*$', '', stem_prefix).strip()
                                if clean_prefix:
                                    try:
                                        on_disc_title(clean_prefix)
                                    except Exception as te:
                                        logger.debug("[%s] on_disc_title callback error: %s", device, te)

                await _check_open_phase_timeout(time.monotonic())

            await proc.wait()
            rc = proc.returncode
        finally:
            await _cleanup_proc()

        was_cancelled = (device in self._cancelled_devices) or (rc in (-15, -9, 143, 137))
        if was_cancelled:
            self._cancelled_devices.discard(device)
            logger.warning("MakeMKV extraction on %s was cancelled (returncode=%s). Discarding partial output.", device, rc)
            raise RipCancelledError(f"MakeMKV extraction on {device} was cancelled (returncode={rc}).")

        actual_files = sorted([f for f in output_dir.glob("*.mkv") if not f.name.startswith(".")], key=_track_sort_key)
        logger.info("MakeMKV completed on %s (returncode=%d). Found %d files in %s",
                    device, rc, len(actual_files), output_dir)

        _write_makemkv_meta_sidecar(output_dir, actual_files, makemkv_title_meta, is_selective)
        # Check for failures or incomplete extractions
        has_missing = (not is_selective and total_qualifying_titles > 0 and len(actual_files) < total_qualifying_titles)
        has_failures = (failed_title_count > 0)
        is_empty = (len(actual_files) == 0)

        if has_failures or has_missing or is_empty or (rc != 0 and not actual_files):
            is_scrambled = has_scrambled_error or self.check_scrambled_errors(device, dmesg_baseline)
            if is_scrambled:
                raise HardwareCSSError(
                    f"Hardware CSS Error on {device}: Drive hardware rejected reading encrypted DVD sectors "
                    f"('Read of scrambled sector without authentication'). Extracted {len(actual_files)} file(s) before "
                    "read failure. This drive enforces RPC-2 region restrictions and could not authenticate CSS keys. "
                    "The tray will remain closed; please try another drive bay.",
                    saved_files=actual_files,
                    failed_count=failed_title_count,
                    total_titles=total_qualifying_titles,
                    makemkv_titles=makemkv_titles,
                    is_read_error=True,
                )

            if has_failures:
                err_summary = _summarize_makemkv_errors(error_messages, "One or more titles failed during extraction")
                raise PartialExtractionError(
                    f"MakeMKV extraction failure on {device}: {failed_title_count} title(s) failed to save. "
                    f"Extracted {len(actual_files)} file(s). Error: {err_summary}",
                    saved_files=actual_files,
                    failed_count=failed_title_count,
                    total_titles=total_qualifying_titles,
                    makemkv_titles=makemkv_titles,
                    is_read_error=has_read_error or True,
                )

            if has_missing:
                missing_count = total_qualifying_titles - len(actual_files)
                err_summary = _summarize_makemkv_errors(error_messages, "Incomplete disc extraction")
                raise PartialExtractionError(
                    f"Incomplete extraction on {device}: MakeMKV detected {total_qualifying_titles} title(s) but only "
                    f"extracted {len(actual_files)} ({missing_count} missing). Error: {err_summary}",
                    saved_files=actual_files,
                    failed_count=max(0, missing_count),
                    total_titles=total_qualifying_titles,
                    makemkv_titles=makemkv_titles,
                    is_read_error=has_read_error,
                )

            if rc != 0 and not actual_files:
                err_summary = _summarize_makemkv_errors(error_messages, f"MakeMKV exited with return code {rc}")
                raise PartialExtractionError(
                    f"MakeMKV failed on {device}: {err_summary}",
                    saved_files=actual_files,
                    failed_count=failed_title_count,
                    total_titles=total_qualifying_titles,
                    makemkv_titles=makemkv_titles,
                    is_read_error=has_read_error,
                )

            if is_empty:
                raise PartialExtractionError(
                    f"Extraction completed on {device} without generating any video tracks.",
                    saved_files=[],
                    failed_count=failed_title_count,
                    total_titles=total_qualifying_titles,
                    makemkv_titles=makemkv_titles,
                    is_read_error=has_read_error,
                )

        return actual_files

    async def cancel(self, device: Optional[str] = None) -> None:
        if device:
            self._cancelled_devices.add(device)
            proc = self._active_processes.pop(device, None)
            if proc:
                logger.warning("Canceling MakeMKV process for %s...", device)
                try:
                    proc.terminate()
                    await asyncio.sleep(0.5)
                    if proc.returncode is None:
                        proc.kill()
                except Exception as e:
                    logger.error("Error terminating MakeMKV for %s: %s", device, e)
        else:
            self._cancelled_devices.update(self._active_processes.keys())
            for dev, p in list(self._active_processes.items()):
                try:
                    p.kill()
                except Exception:
                    pass
            self._active_processes.clear()

    DEFAULT_BETA_KEY = ""

    def apply_registration_key(
        self,
        key: Optional[str] = None,
        config_dir: Optional[Path] = None,
        sdf_stop: Optional[str] = None,
    ) -> bool:
        """
        Saves MakeMKV registration key and/or sdf_Stop drive override to settings.conf
        and registers with makemkvcon when a registration key is provided.
        """
        clean_key = (key or "").strip().strip('"').strip("'")
        if not clean_key:
            clean_key = self.DEFAULT_BETA_KEY
        clean_sdf: Optional[str] = None
        if sdf_stop is not None:
            clean_sdf = sdf_stop.strip().strip('"').strip("'")
            self.sdf_stop = clean_sdf

        if not clean_key and clean_sdf is None:
            logger.info("No MakeMKV registration key configured; skipping registration.")
            return False

        paths_to_update = [
            Path.home() / ".MakeMKV" / "settings.conf",
            Path("/root/.MakeMKV" if os.getuid() == 0 else str(Path.home() / ".MakeMKV")) / "settings.conf"
        ]
        if config_dir:
            paths_to_update.append(config_dir / ".MakeMKV" / "settings.conf")

        for conf_path in set(paths_to_update):
            try:
                conf_path.parent.mkdir(parents=True, exist_ok=True)
                existing_lines = []
                if conf_path.exists():
                    with open(conf_path, "r", encoding="utf-8", errors="ignore") as f:
                        existing_lines = [
                            l for l in f.readlines()
                            if not (clean_key and (l.strip().startswith("app_Key") or l.strip().startswith("app_PreferredLanguage")))
                            and not (clean_sdf is not None and l.strip().startswith("sdf_Stop"))
                        ]
                if clean_key:
                    existing_lines.append(f'app_Key = "{clean_key}"\n')
                    existing_lines.append('app_PreferredLanguage = "eng"\n')
                if clean_sdf is not None:
                    existing_lines.append(f'sdf_Stop = "{clean_sdf}"\n')
                with open(conf_path, "w", encoding="utf-8") as f:
                    f.writelines(existing_lines)
                logger.info("Updated MakeMKV settings.conf at %s", conf_path)
            except Exception as e:
                logger.warning("Could not write MakeMKV config to %s: %s", conf_path, e)

        if not clean_key:
            return True

        binary = self._resolve_binary()
        try:
            res = subprocess.run([binary, "reg", clean_key], capture_output=True, text=True, timeout=10)
            logger.info("Executed makemkvcon reg: returncode=%d output=%s", res.returncode, res.stdout.strip())
            return res.returncode == 0
        except Exception as e:
            logger.error("Failed to execute makemkvcon reg: %s", e)
            return False

