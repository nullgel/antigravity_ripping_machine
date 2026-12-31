import asyncio
import errno
import fcntl
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("agrm.salvage_ripper")


def cluster_read_error_spots(
    error_pcts: list[float],
    duration_sec: float,
    merge_window_sec: float = 15.0,
    max_spots: int = 15,
) -> list[dict]:
    """Maps HandBrake salvage read-error progress percentages to clustered timestamp spots."""
    if not error_pcts or duration_sec <= 0:
        return []

    timestamps = sorted(
        round((max(0.0, min(100.0, float(p))) / 100.0) * float(duration_sec), 1)
        for p in error_pcts
    )
    clusters: list[list[float]] = []
    for ts in timestamps:
        if clusters and (ts - clusters[-1][-1]) <= merge_window_sec:
            clusters[-1].append(ts)
        else:
            clusters.append([ts])

    spots = []
    for cl in clusters:
        first_ts = cl[0]
        last_ts = cl[-1]
        cnt = len(cl)
        spots.append({
            "timestamp_sec": round(first_ts, 1),
            "end_sec": round(last_ts, 1),
            "seek_sec": max(0, int(first_ts) - 4),
            "duration_dropped_sec": None,
            "count": cnt,
            "source": "read_error",
            "detail": f"{cnt} disc read error{'s' if cnt != 1 else ''} during salvage",
        })

    if len(spots) > max_spots:
        spots = sorted(
            sorted(spots, key=lambda s: s["count"], reverse=True)[:max_spots],
            key=lambda s: s["timestamp_sec"],
        )
    return spots


class HandBrakeSalvageRipper:
    """Scans optical discs via HandBrakeCLI and salvages titles missing from MakeMKV extractions."""

    OPEN_POLL_INTERVAL_SECONDS: float = 15.0
    CSS_SCRAMBLED_STALL_SECONDS: float = 60.0
    OPEN_STALL_TIMEOUT_SECONDS: float = 180.0
    CSS_UNLOCK_TIMEOUT_SECONDS: float = 45.0
    CSS_UNLOCK_POST_ACCESS_SECONDS: float = 5.0
    CSS_UNLOCK_SETTLE_SECONDS: float = 0.5
    _DMESG_TS_RE = re.compile(r"^\s*\[\s*(\d+(?:\.\d+)?)\s*\]")

    def __init__(self, transcoder: Any):
        self._transcoder = transcoder
        self._last_encode_error_pcts: list[float] = []
        self._salvage_issues_by_path: dict[str, list[dict]] = {}

    def pop_salvage_issues(self, path_or_name: Any) -> list[dict]:
        """Retrieves and clears recorded salvage read-error spots for a ripped file path or name."""
        key_str = str(path_or_name)
        name = Path(key_str).name
        issues = self._salvage_issues_by_path.pop(key_str, None)
        if issues is not None:
            self._salvage_issues_by_path.pop(name, None)
            return issues
        return self._salvage_issues_by_path.pop(name, None) or []

    @staticmethod
    def _is_bluray_disc(disc_type: Optional[str]) -> bool:
        return (disc_type or "").strip().upper() in {"BD", "BLURAY", "UHD", "4K"}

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

    def _check_dmesg_scrambled(self, device: str, since_marker: int | tuple[Optional[float], int] = 0) -> bool:
        """Returns True when new kernel log entries show hardware CSS scrambled-sector rejections for device."""
        dev_name = Path(device).name
        lines = self._get_dmesg_lines()
        if isinstance(since_marker, tuple):
            since_ts, since_count = since_marker
        else:
            since_ts, since_count = None, since_marker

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

    @staticmethod
    def _needs_scsi_css_unlock(device: str) -> bool:
        """Checks if Linux blocks DVD CSS ioctls on this drive (e.g. SAS HBA with Can read DVD: 0)."""
        if not device or not device.startswith("/dev/sr"):
            return False
        fd: Optional[int] = None
        try:
            fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
            buf = bytearray(2064)
            buf[0] = 1  # DVD_STRUCT_COPYRIGHT
            fcntl.ioctl(fd, 0x5390, buf)  # DVD_READ_STRUCT
            return False
        except OSError as exc:
            return exc.errno == errno.EINVAL
        except Exception:
            return False
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass

    async def unlock_dvd_css(
        self,
        device: str,
        progress_callback: Optional[Callable[[float, str, Optional[int]], None]] = None,
    ) -> bool:
        """Performs a brief MakeMKV SCSI handshake to unlock hardware CSS authentication (ASF=1) on HBA drives."""
        makemkv_bin = shutil.which("makemkvcon")
        if not makemkv_bin:
            logger.warning("makemkvcon binary not found; skipping SCSI CSS pre-unlock for %s", device)
            return False

        if progress_callback:
            progress_callback(0.0, "Unlocking DVD CSS via SCSI...", None)

        proc = await asyncio.create_subprocess_exec(
            makemkv_bin,
            "-r",
            "--noscan",
            "info",
            f"dev:{device}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        saw_disc_access = False
        deadline = time.monotonic() + self.CSS_UNLOCK_TIMEOUT_SECONDS
        try:
            assert proc.stdout is not None
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                except asyncio.TimeoutError:
                    break
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if "MSG:3007" in line:
                    saw_disc_access = True
                    deadline = min(deadline, time.monotonic() + self.CSS_UNLOCK_POST_ACCESS_SECONDS)
                if line.startswith("CINFO:") or line.startswith("TINFO:"):
                    saw_disc_access = True
                    break
        finally:
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                except Exception:
                    pass

        if self.CSS_UNLOCK_SETTLE_SECONDS > 0:
            await asyncio.sleep(self.CSS_UNLOCK_SETTLE_SECONDS)

        unlocked = bool(saw_disc_access or proc.returncode == 0)
        if unlocked:
            logger.info("Completed MakeMKV SCSI CSS pre-unlock on %s (rc=%s).", device, proc.returncode)
        else:
            logger.warning("MakeMKV SCSI CSS pre-unlock on %s did not report disc access (rc=%s).", device, proc.returncode)
        return unlocked

    async def scan_dvd_titles_fast(
        self,
        device: str,
        min_duration_sec: int = 120,
    ) -> list[dict]:
        """Lists DVD titles quickly from unencrypted .IFO tables via lsdvd (zero CSS sector reads)."""
        lsdvd_bin = shutil.which("lsdvd")
        if not lsdvd_bin:
            return []

        cmd = [lsdvd_bin, "-Oh", "-q", device]
        logger.info("Fast-scanning DVD titles via lsdvd on %s: %s", device, " ".join(cmd))
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        except asyncio.TimeoutError:
            logger.warning("lsdvd fast scan timed out after 30s on %s", device)
            return []
        except asyncio.CancelledError:
            logger.info("lsdvd fast scan cancelled on %s", device)
            raise
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass

        if proc.returncode != 0:
            err_snip = stderr.decode("utf-8", errors="ignore").strip()
            logger.warning("lsdvd exited with code %s on %s (%s)", proc.returncode, device, err_snip[:200])
            return []

        titles: list[dict] = []
        pattern = re.compile(
            r"Title:\s*(\d+),\s*Length:\s*(\d+):(\d+):(\d+)(?:\.\d+)?\s+Chapters:\s*(\d+)"
            r"(?:.*?Audio streams:\s*(\d+))?(?:.*?Subpictures:\s*(\d+))?",
            re.IGNORECASE,
        )
        for raw_line in stdout.decode("utf-8", errors="ignore").splitlines():
            m = pattern.search(raw_line)
            if not m:
                continue
            t_idx = int(m.group(1))
            hrs = int(m.group(2))
            mins = int(m.group(3))
            secs = int(m.group(4))
            chapters = int(m.group(5))
            audio_cnt = int(m.group(6)) if m.group(6) is not None else 0
            sub_cnt = int(m.group(7)) if m.group(7) is not None else 0
            dur_sec = hrs * 3600 + mins * 60 + secs
            if dur_sec >= min_duration_sec:
                titles.append({
                    "index": t_idx,
                    "name": f"Title {t_idx}",
                    "duration_seconds": dur_sec,
                    "chapters": chapters,
                    "audio_tracks": audio_cnt,
                    "subtitle_tracks": sub_cnt,
                    "no_dvdnav": True,
                })
        return titles

    async def scan_dvd_titles(
        self,
        device: str,
        min_duration_sec: int = 120,
        force_no_dvdnav: bool = False,
        disc_type: Optional[str] = None,
    ) -> list[dict]:
        """Scans an optical disc (DVD via libdvdcss/dvdnav or Blu-ray via libbluray/libmmbd) with HandBrakeCLI --json."""
        binary = self._transcoder._resolve_binary()
        cache_dir = os.environ.get("DVDCSS_CACHE", "/staging/.dvdcss")
        is_bd = self._is_bluray_disc(disc_type)

        async def _exec_scan(use_no_dvdnav: bool) -> tuple[list[dict], str]:
            cmd = [binary, "--json"]
            if use_no_dvdnav and not is_bd:
                cmd.append("--no-dvdnav")
            cmd.extend(["-i", device, "-t", "0", "--min-duration", str(min_duration_sec)])
            logger.info(
                "Scanning %s titles with HandBrake (no_dvdnav=%s) on %s: %s",
                "Blu-ray" if is_bd else "DVD",
                bool(use_no_dvdnav and not is_bd),
                device,
                " ".join(cmd),
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**os.environ, "DVDCSS_CACHE": cache_dir},
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=600.0)
            except asyncio.TimeoutError:
                return [], "Timeout"
            except asyncio.CancelledError:
                raise
            finally:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass

            stdout_text = stdout.decode("utf-8", errors="ignore")
            stderr_text = stderr.decode("utf-8", errors="ignore")
            out_text = f"{stdout_text}\n{stderr_text}"
            titles = []
            json_source = stdout_text if "JSON Title Set:" in stdout_text else out_text
            json_idx = json_source.find("JSON Title Set:")
            if json_idx != -1:
                start_brace = json_source.find("{", json_idx)
                if start_brace != -1:
                    try:
                        data, _ = json.JSONDecoder(strict=False).raw_decode(json_source[start_brace:])
                        for t in data.get("TitleList", []):
                            dur = t.get("Duration", {})
                            dur_sec = dur.get("Hours", 0) * 3600 + dur.get("Minutes", 0) * 60 + dur.get("Seconds", 0)
                            if dur_sec >= min_duration_sec:
                                titles.append({
                                    "index": t.get("Index"),
                                    "duration_seconds": dur_sec,
                                    "name": t.get("Name", f"Title {t.get('Index')}"),
                                    "chapters": len(t.get("ChapterList") or []),
                                    "audio_tracks": len(t.get("AudioList") or []),
                                    "subtitle_tracks": len(t.get("SubtitleList") or []),
                                    "no_dvdnav": bool(use_no_dvdnav and not is_bd),
                                })
                    except Exception as e:
                        logger.warning("Failed to parse HandBrake JSON title set: %s", e)
            return titles, out_text

        if is_bd:
            titles, out_text = await _exec_scan(use_no_dvdnav=False)
        elif force_no_dvdnav:
            # Prefer raw libdvdread VTS scanning (e.g. during bad-read salvage where dvdnav VM can skip damaged PGCs)
            titles, out_text = await _exec_scan(use_no_dvdnav=True)
            if not titles:
                logger.warning("HandBrake --no-dvdnav scan found no titles on %s. Trying dvdnav scan...", device)
                await asyncio.sleep(1.5)
                fallback_titles, fallback_out = await _exec_scan(use_no_dvdnav=False)
                if fallback_titles:
                    titles = fallback_titles
                else:
                    out_text = fallback_out
        else:
            # Standard dvdnav first to authenticate CSS keys
            titles, out_text = await _exec_scan(use_no_dvdnav=False)

            # If no titles found, or RCE / dvdnav read errors detected, retry with --no-dvdnav
            has_rce_or_dvdnav_err = (
                "RCE Region Protection" in out_text
                or "dvdnav: Read Error" in out_text
                or "0 valid title(s)" in out_text
                or "No title found" in out_text
                or "not a dvd" in out_text
            )
            if not titles or has_rce_or_dvdnav_err:
                if not titles:
                    logger.warning("Standard HandBrake scan found no titles on %s. Retrying with --no-dvdnav...", device)
                else:
                    logger.info("RCE or dvdnav error detected in HandBrake scan on %s. Retrying with --no-dvdnav...", device)
                await asyncio.sleep(1.5)
                fallback_titles, fallback_out = await _exec_scan(use_no_dvdnav=True)
                if fallback_titles:
                    titles = fallback_titles
                else:
                    out_text = fallback_out

        if not titles:
            logger.warning(
                "HandBrake scan found no titles >= %ds on %s (log output snippet: %s)",
                min_duration_sec,
                device,
                out_text[-500:].replace("\n", " "),
            )
        return titles

    async def _run_title_encode(
        self,
        exec_cmd: list[str],
        out_file: Path,
        *,
        idx: int,
        total_titles: int,
        base_progress: float,
        title_start_time: float,
        completed_title_times: list[float],
        progress_callback: Optional[Callable[[float, str, Optional[int]], None]],
        cache_dir: str,
        no_dvdnav_label: bool = False,
        track_completion_time: bool = True,
        device: Optional[str] = None,
    ) -> tuple[Optional[int], bool, int]:
        """Executes a single HandBrake disc-title encode and streams progress updates."""
        from backend.core.transcoder import _stream_lines

        pct_regex = re.compile(
            r'Encoding:\s+task\s+(\d+)\s+of\s+(\d+),\s+([\d\.]+)\s+%\s+\(([\d\.]+)\s+fps.*?ETA\s+(\d{2})h(\d{2})m(\d{2})s\)',
            re.IGNORECASE,
        )
        dmesg_marker = self._get_dmesg_marker(self._get_dmesg_lines()) if device else (None, 0)
        proc = await asyncio.create_subprocess_exec(
            *exec_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, "DVDCSS_CACHE": cache_dir},
        )
        self._transcoder._active_processes[str(out_file)] = proc

        has_rce = False
        sector_read_errors = 0
        has_encoding_progress = False
        last_pct = 0.0
        error_pcts: list[float] = []
        self._last_encode_error_pcts = error_pcts
        encode_wall_start = time.monotonic()

        def _check_css_or_open_stall() -> Optional[int]:
            has_output = has_encoding_progress or (out_file.exists() and out_file.stat().st_size > 1024 * 1024)
            if has_output:
                return None
            elapsed = time.monotonic() - encode_wall_start
            if device and elapsed >= self.CSS_SCRAMBLED_STALL_SECONDS and self._check_dmesg_scrambled(device, dmesg_marker):
                logger.warning(
                    "HandBrake stalled on %s due to hardware CSS scrambled-sector rejections after %ds with no output. Terminating.",
                    device,
                    int(elapsed),
                )
                try:
                    proc.kill()
                except Exception:
                    pass
                raise RuntimeError(
                    f"Hardware CSS Error on {device}: Drive rejected reading encrypted DVD sectors "
                    "('Read of scrambled sector without authentication') during HandBrake rip. "
                    "Try a Region-1 DVD drive bay (e.g. Bay 05 /dev/sr3) or full MakeMKV rip."
                )
            if elapsed >= self.OPEN_STALL_TIMEOUT_SECONDS:
                logger.warning(
                    "HandBrake stalled on %s during open/auth phase after %ds with no output. Terminating.",
                    device or str(out_file),
                    int(elapsed),
                )
                try:
                    proc.kill()
                except Exception:
                    pass
                return -9
            return None

        pending_next: Optional[asyncio.Task] = None
        try:
            assert proc.stdout is not None
            line_iter = _stream_lines(proc.stdout).__aiter__()
            while True:
                if pending_next is None:
                    pending_next = asyncio.create_task(line_iter.__anext__())
                done, _ = await asyncio.wait({pending_next}, timeout=self.OPEN_POLL_INTERVAL_SECONDS)
                if not done:
                    stall_rc = _check_css_or_open_stall()
                    if stall_rc is not None:
                        pending_next.cancel()
                        await asyncio.gather(pending_next, return_exceptions=True)
                        await proc.wait()
                        return stall_rc, has_rce, sector_read_errors
                    continue
                next_task = pending_next
                pending_next = None
                try:
                    line = next_task.result()
                except StopAsyncIteration:
                    break

                if "Suspected RCE Region Protection" in line:
                    has_rce = True
                if "DVDReadBlocks failed" in line or "vobu read error" in line:
                    sector_read_errors += 1
                    error_pcts.append(last_pct)
                m = pct_regex.search(line)
                if m:
                    has_encoding_progress = True
                    try:
                        task_num = int(m.group(1))
                        total_tasks = int(m.group(2))
                        if task_num < total_tasks:
                            continue
                        pct = float(m.group(3))
                        last_pct = pct
                        fps = float(m.group(4))
                        h = int(m.group(5))
                        mins = int(m.group(6))
                        s = int(m.group(7))
                        eta_sec = h * 3600 + mins * 60 + s
                        raw_overall = (idx / total_titles) * 100.0 + (pct / total_titles)
                        overall_pct = min(99.0, base_progress + raw_overall * ((100.0 - base_progress) / 100.0))
                        if no_dvdnav_label:
                            op = f"HandBrake title {idx+1}/{total_titles} (--no-dvdnav, {fps:.0f} fps)"
                        else:
                            op = f"HandBrake title {idx+1}/{total_titles} ({fps:.0f} fps)"

                        title_elapsed = time.monotonic() - title_start_time
                        est_title_total = title_elapsed + eta_sec
                        rem_titles = max(0, total_titles - 1 - idx)
                        if completed_title_times:
                            avg_prev = sum(completed_title_times) / len(completed_title_times)
                            est_future = 0.5 * avg_prev + 0.5 * est_title_total
                        else:
                            est_future = est_title_total
                        disc_eta = int(eta_sec + (rem_titles * est_future))

                        if progress_callback:
                            progress_callback(overall_pct, op, disc_eta)
                    except Exception:
                        pass
                else:
                    stall_rc = _check_css_or_open_stall()
                    if stall_rc is not None:
                        await proc.wait()
                        return stall_rc, has_rce, sector_read_errors
            await proc.wait()
            has_output = has_encoding_progress or (out_file.exists() and out_file.stat().st_size > 1024 * 1024)
            if device and proc.returncode != 0 and not has_output and self._check_dmesg_scrambled(device, dmesg_marker):
                logger.warning(
                    "HandBrake exited quickly on %s (rc=%s) due to hardware CSS scrambled-sector rejections with no output.",
                    device,
                    proc.returncode,
                )
                raise RuntimeError(
                    f"Hardware CSS Error on {device}: Drive rejected reading encrypted DVD sectors "
                    "('Read of scrambled sector without authentication') during HandBrake rip. "
                    "Try a native DVD drive bay or full MakeMKV rip."
                )
            if track_completion_time:
                completed_title_times.append(time.monotonic() - title_start_time)
            return proc.returncode, has_rce, sector_read_errors
        finally:
            if pending_next is not None and not pending_next.done():
                pending_next.cancel()
                await asyncio.gather(pending_next, return_exceptions=True)
            self._transcoder._active_processes.pop(str(out_file), None)
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass

    async def rip_dvd_titles(
        self,
        device: str,
        output_dir: Path,
        preset: str = "H.265 NVENC 1080p",
        min_duration_sec: int = 120,
        progress_callback: Optional[Callable[[float, str, Optional[int]], None]] = None,
        quality: Optional[int] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False,
        target_titles: Optional[list[dict]] = None,
        base_progress: float = 0.0,
        ignore_title_errors: bool = False,
        disc_type: Optional[str] = None,
        css_pre_unlocked: bool = False,
    ) -> list[Path]:
        """Rips selected or all qualifying titles directly from DVD or Blu-ray using HandBrake."""
        output_dir.mkdir(parents=True, exist_ok=True)
        is_bd = self._is_bluray_disc(disc_type)
        if not is_bd and not css_pre_unlocked and self._needs_scsi_css_unlock(device):
            logger.info(
                "Drive %s lacks Linux cdrom DVD ioctl capability (SAS HBA). Running brief MakeMKV SCSI CSS pre-unlock...",
                device,
            )
            await self.unlock_dvd_css(device, progress_callback=progress_callback)
        titles = (
            list(target_titles)
            if target_titles is not None
            else await self._transcoder.scan_dvd_titles(device, min_duration_sec, disc_type=disc_type)
        )
        if not titles:
            logger.warning("HandBrake scan found no titles >= %ds on %s", min_duration_sec, device)
            return []

        ripped_files = []
        total_titles = len(titles)
        completed_title_times: list[float] = []
        cache_dir = os.environ.get("DVDCSS_CACHE", "/staging/.dvdcss")

        for idx, t in enumerate(titles):
            t_idx = t["index"]
            out_name = t.get("output_name") or f"title_{t_idx:02d}.mkv"
            out_file = output_dir / out_name
            binary = self._transcoder._resolve_binary()

            async with self._transcoder._acquire_transcode_slot(
                profile=profile,
                preset=preset,
                local_only=True,
                priority=True,
            ) as (slot, engine_label):
                cmd_copy = self._transcoder.build_command(
                    Path(device),
                    out_file,
                    preset=preset,
                    quality=quality,
                    series_hint=series_hint,
                    profile=profile,
                    include_commentary=include_commentary,
                    slot=slot,
                    binary_override=binary,
                )
                try:
                    in_pos = cmd_copy.index("-i") + 2
                except ValueError:
                    in_pos = 1
                cmd_copy[in_pos:in_pos] = ["-t", str(t_idx)]
                if not is_bd and t.get("no_dvdnav") and "--no-dvdnav" not in cmd_copy:
                    cmd_copy.insert(1, "--no-dvdnav")

                if slot and slot.get("cpulist") and shutil.which("taskset"):
                    exec_cmd = ["taskset", "-c", slot["cpulist"]] + cmd_copy
                    logger.info(
                        "HandBrake direct-from-disc transcode title %d/%d on %s [NUMA Socket %s, CPUs %s, pools=%s]: %s",
                        idx + 1, total_titles, device, slot.get("node_id"), slot.get("cpulist"), slot.get("pool_spec"), " ".join(cmd_copy),
                    )
                else:
                    exec_cmd = cmd_copy
                    logger.info(
                        "HandBrake direct-from-disc transcode title %d/%d on %s (%s): %s",
                        idx + 1, total_titles, device, engine_label, " ".join(cmd_copy),
                    )

                title_start_time = time.monotonic()
                self._last_encode_error_pcts = []
                returncode, has_rce, sector_read_errors = await self._run_title_encode(
                    exec_cmd,
                    out_file,
                    idx=idx,
                    total_titles=total_titles,
                    base_progress=base_progress,
                    title_start_time=title_start_time,
                    completed_title_times=completed_title_times,
                    progress_callback=progress_callback,
                    cache_dir=cache_dir,
                    no_dvdnav_label=False,
                    track_completion_time=True,
                    device=device,
                )

                # If standard dvdnav hit RCE protection or failed on DVD, retry title with --no-dvdnav
                is_already_no_dvdnav = "--no-dvdnav" in cmd_copy
                if (
                    not is_bd
                    and not is_already_no_dvdnav
                    and (has_rce or returncode != 0 or sector_read_errors > 5 or not out_file.exists() or out_file.stat().st_size <= 10 * 1024 * 1024)
                ):
                    logger.warning(
                        "DVD rip hit RCE, read errors (%d errors), or failed for title %d on %s. Retrying with --no-dvdnav...",
                        sector_read_errors, t_idx, device,
                    )
                    if out_file.exists():
                        try:
                            out_file.unlink()
                        except Exception:
                            pass
                    fallback_cmd = [binary, "--no-dvdnav"] + cmd_copy[1:]
                    if slot and slot.get("cpulist") and shutil.which("taskset"):
                        fallback_exec_cmd = ["taskset", "-c", slot["cpulist"]] + fallback_cmd
                    else:
                        fallback_exec_cmd = fallback_cmd
                    self._last_encode_error_pcts = []
                    returncode, _, sector_read_errors = await self._run_title_encode(
                        fallback_exec_cmd,
                        out_file,
                        idx=idx,
                        total_titles=total_titles,
                        base_progress=base_progress,
                        title_start_time=title_start_time,
                        completed_title_times=completed_title_times,
                        progress_callback=progress_callback,
                        cache_dir=cache_dir,
                        no_dvdnav_label=True,
                        track_completion_time=False,
                        device=device,
                    )

            # Quality verification: Check for physical read corruption and truncation
            if out_file.exists() and out_file.stat().st_size > 10 * 1024 * 1024:
                expected_dur = t.get("duration_seconds", 0)
                if sector_read_errors > 10 or returncode != 0:
                    try:
                        probe_proc = await asyncio.create_subprocess_exec(
                            "ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", str(out_file),
                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                        )
                        p_stdout, _ = await probe_proc.communicate()
                        raw_dur = p_stdout.decode().strip()
                        actual_dur = float(raw_dur) if raw_dur and raw_dur.upper() != "N/A" else 0.0
                        is_truncated = expected_dur > 0 and actual_dur > 0 and actual_dur < (expected_dur * 0.85)
                        is_unreadable_exit = actual_dur <= 0
                        if is_truncated or is_unreadable_exit:
                            out_file.unlink(missing_ok=True)
                            err_msg = (
                                f"Physical optical read error on {device}: {sector_read_errors} unreadable sectors. "
                                f"Output truncated to {int(actual_dur)}s (authored {expected_dur}s). Disc may be scratched or dirty."
                            )
                            if ignore_title_errors:
                                logger.warning("Skipping truncated salvage title %d on %s: %s", t_idx, device, err_msg)
                                continue
                            raise RuntimeError(err_msg)
                    except (ValueError, RuntimeError):
                        out_file.unlink(missing_ok=True)
                        if ignore_title_errors:
                            logger.warning("Skipping salvage title %d on %s due to verification error", t_idx, device)
                            continue
                        raise
                    except Exception as err:
                        logger.debug("Duration check failed to run ffprobe: %s", err)

                issues = cluster_read_error_spots(
                    list(self._last_encode_error_pcts),
                    float(expected_dur or 0),
                )
                if issues:
                    self._salvage_issues_by_path[str(out_file)] = issues
                    self._salvage_issues_by_path[out_file.name] = issues
                ripped_files.append(out_file)
            elif ignore_title_errors:
                out_file.unlink(missing_ok=True)
                logger.warning(
                    "HandBrake salvage produced no valid file for title %d on %s (%s). Continuing remaining titles.",
                    t_idx, device, out_file.name,
                )

        return ripped_files

    @staticmethod
    def select_salvage_titles(
        scanned_titles: list[dict],
        saved_files: list[Path],
        makemkv_titles: Optional[dict[int, int]] = None,
        saved_durations: Optional[dict[Path, int]] = None,
    ) -> list[dict]:
        """Determines which HandBrake DVD titles failed MakeMKV extraction and assigns unique salvaged_tXX filenames."""
        if not scanned_titles:
            return []

        all_durs = [t.get("duration_seconds", 0) for t in scanned_titles if t.get("duration_seconds", 0) > 0]

        def _is_play_all(dur: int) -> bool:
            if len(all_durs) < 3 or dur <= 0:
                return False
            shorter_eps = [d for d in all_durs if 480 <= d < dur * 0.65]
            if len(shorter_eps) < 2:
                return False
            sorted_eps = sorted(shorter_eps)
            median_ep = sorted_eps[len(sorted_eps) // 2]
            return median_ep > 0 and dur >= 2.5 * median_ep

        mkv_durations = makemkv_titles or {}
        file_durs = saved_durations or {}
        saved_entries: list[tuple[Optional[int], int]] = []
        used_t_indices: set[int] = set()

        for p in saved_files:
            m = re.search(r'_t(\d+)', p.stem)
            t_idx = int(m.group(1)) if m else None
            if t_idx is not None:
                used_t_indices.add(t_idx)
            dur = mkv_durations.get(t_idx, 0) if t_idx is not None else 0
            if dur <= 0:
                dur = file_durs.get(p, 0)
            saved_entries.append((t_idx, dur))

        remaining = list(scanned_titles)
        unmatched_saved: list[tuple[Optional[int], int]] = []

        indexed_saved = [(i, t_idx, mkv_dur) for i, (t_idx, mkv_dur) in enumerate(saved_entries) if t_idx is not None]
        best_delta = 1
        if indexed_saved and remaining:
            candidate_deltas = {1}
            for _, t_idx, mkv_dur in indexed_saved:
                tol = max(15, int(mkv_dur * 0.05)) if mkv_dur > 0 else 999999
                for hb in remaining:
                    if mkv_dur <= 0 or abs(hb.get("duration_seconds", 0) - mkv_dur) <= tol:
                        candidate_deltas.add(hb["index"] - t_idx)

            def _score_delta(delta: int) -> tuple[int, int, int]:
                matches = 0
                unique_matches = 0
                used_hbs: set[int] = set()
                for _, t_idx, mkv_dur in indexed_saved:
                    tol = max(15, int(mkv_dur * 0.05)) if mkv_dur > 0 else 999999
                    hb = next((h for h in remaining if h["index"] == t_idx + delta and h["index"] not in used_hbs), None)
                    if hb and (mkv_dur <= 0 or abs(hb.get("duration_seconds", 0) - mkv_dur) <= tol):
                        used_hbs.add(hb["index"])
                        matches += 1
                        same_dur_cnt = sum(1 for h in remaining if abs(h.get("duration_seconds", 0) - mkv_dur) <= tol)
                        if same_dur_cnt == 1:
                            unique_matches += 1
                return (matches, unique_matches, -abs(delta - 1))

            best_delta = max(candidate_deltas, key=_score_delta)

        for t_idx, mkv_dur in saved_entries:
            if t_idx is None:
                unmatched_saved.append((t_idx, mkv_dur))
                continue
            exact = next(
                (
                    hb for hb in remaining
                    if hb["index"] == t_idx + best_delta
                    and (mkv_dur <= 0 or abs(hb.get("duration_seconds", 0) - mkv_dur) <= max(15, int(mkv_dur * 0.05)))
                ),
                None,
            )
            if exact is not None:
                remaining.remove(exact)
            else:
                unmatched_saved.append((t_idx, mkv_dur))

        for t_idx, mkv_dur in unmatched_saved:
            if mkv_dur <= 0 or not remaining:
                continue
            tol = max(15, int(mkv_dur * 0.05))
            candidates = [hb for hb in remaining if abs(hb.get("duration_seconds", 0) - mkv_dur) <= tol]
            if candidates:
                hint_idx = (t_idx + 1) if t_idx is not None else candidates[0]["index"]
                best = min(
                    candidates,
                    key=lambda hb: (abs(hb.get("duration_seconds", 0) - mkv_dur), abs(hb["index"] - hint_idx)),
                )
                remaining.remove(best)

        targets = [dict(hb) for hb in remaining if not _is_play_all(hb.get("duration_seconds", 0))]

        missing_mkv_indices = sorted(idx for idx in mkv_durations.keys() if idx not in used_t_indices)
        next_free_idx = max(used_t_indices | set(mkv_durations.keys()), default=-1) + 1
        next_free_idx = max(next_free_idx, len(scanned_titles))

        for hb in targets:
            hb_dur = hb.get("duration_seconds", 0)
            chosen_idx: Optional[int] = None

            if missing_mkv_indices and hb_dur > 0:
                best_mkv = min(missing_mkv_indices, key=lambda idx: abs(mkv_durations[idx] - hb_dur))
                if abs(mkv_durations[best_mkv] - hb_dur) <= max(15, int(hb_dur * 0.05)):
                    chosen_idx = best_mkv
                    missing_mkv_indices.remove(best_mkv)

            if chosen_idx is None:
                cand_idx = hb["index"] - 1
                if cand_idx >= 0 and cand_idx not in used_t_indices:
                    chosen_idx = cand_idx
                else:
                    while next_free_idx in used_t_indices:
                        next_free_idx += 1
                    chosen_idx = next_free_idx
                    next_free_idx += 1

            used_t_indices.add(chosen_idx)
            hb["assigned_track_index"] = chosen_idx
            hb["output_name"] = f"salvaged_t{chosen_idx:02d}.mkv"

        return targets

    async def salvage_failed_dvd_titles(
        self,
        device: str,
        output_dir: Path,
        saved_files: Optional[list[Path]] = None,
        makemkv_titles: Optional[dict[int, int]] = None,
        min_duration_sec: int = 120,
        preset: str = "H.265 NVENC 1080p",
        quality: Optional[int] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False,
        progress_callback: Optional[Callable[[float, str, Optional[int]], None]] = None,
        base_progress: float = 0.0,
        disc_type: Optional[str] = None,
    ) -> list[Path]:
        """Scans a DVD or Blu-ray via HandBrake and rips only titles missing from a partial MakeMKV extraction."""
        saved_list = list(saved_files or [])
        is_bd = self._is_bluray_disc(disc_type)
        scanned = await self._transcoder.scan_dvd_titles(
            device,
            min_duration_sec,
            force_no_dvdnav=not is_bd,
            disc_type=disc_type,
        )
        expected_min = max(len(saved_list) + 1, len(makemkv_titles or {}))
        if not is_bd and (not scanned or (expected_min > len(scanned))):
            try:
                nav_scanned = await self._transcoder.scan_dvd_titles(
                    device, min_duration_sec, force_no_dvdnav=False, disc_type=disc_type
                )
                if len(nav_scanned) > len(scanned):
                    logger.info(
                        "HandBrake salvage on %s: dvdnav scan found %d title(s) vs %d with --no-dvdnav; using richer scan.",
                        device, len(nav_scanned), len(scanned),
                    )
                    scanned = nav_scanned
            except Exception as scan_err:
                logger.debug("Secondary dvdnav salvage scan failed on %s: %s", device, scan_err)

        if not scanned:
            logger.warning("HandBrake salvage scan found no titles >= %ds on %s", min_duration_sec, device)
            return []

        logger.info(
            "HandBrake salvage scan on %s (MakeMKV titles=%s) found %d title(s): %s",
            device,
            makemkv_titles or {},
            len(scanned),
            ", ".join(f"HB#{t['index']}:{t['duration_seconds']}s(no_dvdnav={t.get('no_dvdnav')})" for t in scanned),
        )

        saved_durations: dict[Path, int] = {}
        for p in saved_list:
            m = re.search(r'_t(\d+)', p.stem)
            t_idx = int(m.group(1)) if m else None
            if t_idx is not None and makemkv_titles and makemkv_titles.get(t_idx, 0) > 0:
                continue
            try:
                probe_proc = await asyncio.create_subprocess_exec(
                    "ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", str(p),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                p_stdout, _ = await probe_proc.communicate()
                dur_val = int(float(p_stdout.decode().strip() or 0))
                if dur_val > 0:
                    saved_durations[p] = dur_val
            except Exception:
                pass

        targets = self._transcoder.select_salvage_titles(
            scanned,
            saved_list,
            makemkv_titles=makemkv_titles,
            saved_durations=saved_durations,
        )
        if not targets:
            logger.info("No missing non-Play-All DVD titles left to salvage on %s.", device)
            return []

        logger.info(
            "HandBrake salvage on %s targeting %d missing title(s): %s",
            device,
            len(targets),
            ", ".join(f"HB#{t['index']} ({t['duration_seconds']}s -> {t['output_name']})" for t in targets),
        )
        return await self._transcoder.rip_dvd_titles(
            device=device,
            output_dir=output_dir,
            preset=preset,
            min_duration_sec=min_duration_sec,
            progress_callback=progress_callback,
            quality=quality,
            series_hint=series_hint,
            profile=profile,
            include_commentary=include_commentary,
            target_titles=targets,
            base_progress=base_progress,
            ignore_title_errors=True,
            disc_type=disc_type,
            css_pre_unlocked=True,
        )
