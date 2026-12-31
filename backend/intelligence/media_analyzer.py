import asyncio
import logging
import os
import shutil
import statistics
from pathlib import Path
from typing import Optional

logger = logging.getLogger("agrm.media_analyzer")


def format_timestamp_mmss(seconds: float) -> str:
    """Formats seconds as M:SS or H:MM:SS for UI playback markers."""
    s = max(0, int(seconds))
    h = s // 3600
    m = (s % 3600) // 60
    rem = s % 60
    if h > 0:
        return f"{h}:{m:02d}:{rem:02d}"
    return f"{m}:{rem:02d}"


def analyze_video_pts_gaps(
    pts_values: list[float],
    min_gap_sec: float = 0.12,
    merge_window_sec: float = 15.0,
    max_spots: int = 15,
) -> list[dict]:
    """Detects dropped-frame timestamp gaps in video packet PTS values and clusters nearby drops."""
    if not pts_values or len(pts_values) < 10:
        return []

    pts = sorted(float(v) for v in pts_values)
    diffs = [pts[i] - pts[i - 1] for i in range(1, len(pts))]
    normal_diffs = [d for d in diffs if 0.01 < d < 0.10]
    nominal_dt = statistics.median(normal_diffs) if normal_diffs else (1.0 / 24.0)
    threshold = max(min_gap_sec, nominal_dt * 3.0)

    raw_gaps: list[tuple[float, float]] = []
    for i, dt in enumerate(diffs):
        if dt > threshold:
            raw_gaps.append((pts[i], max(0.0, dt - nominal_dt)))

    if not raw_gaps:
        return []

    clusters: list[list[tuple[float, float]]] = []
    for gap in raw_gaps:
        if clusters and (gap[0] - clusters[-1][-1][0]) <= merge_window_sec:
            clusters[-1].append(gap)
        else:
            clusters.append([gap])

    spots = []
    for cl in clusters:
        first_ts = cl[0][0]
        last_ts = cl[-1][0]
        total_lost = sum(g[1] for g in cl)
        cnt = len(cl)
        spots.append({
            "timestamp_sec": round(first_ts, 1),
            "end_sec": round(last_ts, 1),
            "seek_sec": max(0, int(first_ts) - 4),
            "timestamp_label": format_timestamp_mmss(first_ts),
            "duration_dropped_sec": round(total_lost, 2),
            "count": cnt,
            "source": "pts_gap",
            "detail": f"{cnt} frame drop{'s' if cnt != 1 else ''} (~{total_lost:.1f}s lost)",
        })

    if len(spots) > max_spots:
        spots = sorted(
            sorted(spots, key=lambda s: float(s.get("duration_dropped_sec") or 0.0), reverse=True)[:max_spots],
            key=lambda s: s["timestamp_sec"],
        )
    return spots


def merge_playback_anomalies(
    pts_spots: list[dict],
    read_error_spots: list[dict],
    merge_window_sec: float = 20.0,
) -> list[dict]:
    """Merges PTS-gap detections and HandBrake salvage read-error spots chronologically."""
    merged: list[dict] = []
    for s in (pts_spots or []):
        ts = float(s.get("timestamp_sec") or 0.0)
        entry = dict(s)
        entry.setdefault("timestamp_label", format_timestamp_mmss(ts))
        entry.setdefault("seek_sec", max(0, int(ts) - 4))
        merged.append(entry)

    for rs in (read_error_spots or []):
        r_ts = float(rs.get("timestamp_sec") or 0.0)
        r_end = float(rs.get("end_sec") or r_ts)
        r_cnt = int(rs.get("count") or 1)
        r_detail = str(rs.get("detail") or f"{r_cnt} disc read error{'s' if r_cnt != 1 else ''} during salvage")
        matched = None
        for m in merged:
            if m.get("source") == "pts_gap":
                m_ts = float(m.get("timestamp_sec") or 0.0)
                m_end = float(m.get("end_sec") or m_ts)
                if (m_ts - merge_window_sec) <= r_end and (m_end + merge_window_sec) >= r_ts:
                    matched = m
                    break
        if matched is not None:
            matched["source"] = "pts_gap+read_error"
            matched["read_error_count"] = int(matched.get("read_error_count") or 0) + r_cnt
            matched["detail"] = f"{matched.get('detail', '')}; {r_detail}".strip("; ")
        else:
            entry = dict(rs)
            entry.setdefault("timestamp_label", format_timestamp_mmss(r_ts))
            entry.setdefault("seek_sec", max(0, int(r_ts) - 4))
            entry.setdefault("source", "read_error")
            entry.setdefault("detail", r_detail)
            merged.append(entry)

    merged.sort(key=lambda s: float(s.get("timestamp_sec") or 0.0))
    return merged


_AUDIO_CODEC_LABELS = {
    "ac3": "AC3",
    "eac3": "EAC3",
    "dts": "DTS",
    "truehd": "TrueHD",
    "aac": "AAC",
    "flac": "FLAC",
    "opus": "Opus",
    "mp2": "MP2",
    "mp3": "MP3",
}


def _format_audio_codec_label(codec_name: str) -> str:
    low = (codec_name or "").strip().lower()
    if low in _AUDIO_CODEC_LABELS:
        return _AUDIO_CODEC_LABELS[low]
    if low.startswith("pcm_"):
        return "PCM"
    return low.upper() if low else "Audio"


def _format_channel_label(channels: int) -> str:
    if channels == 8:
        return "7.1"
    if channels == 6:
        return "5.1"
    if channels == 2:
        return "2.0"
    if channels == 1:
        return "1.0 Mono"
    return f"{channels}ch" if channels > 0 else "Unknown"


def summarize_probe_metadata(probe_data: dict) -> dict:
    """Extracts lightweight UI/preview summary fields from an `ffprobe` JSON dict."""
    if not isinstance(probe_data, dict) or not probe_data:
        return {}

    streams = probe_data.get("streams") or []
    chapters = probe_data.get("chapters") or []

    video_resolution: Optional[str] = None
    video_codec: Optional[str] = None
    audio_streams: list[dict] = []
    subtitle_streams: list[dict] = []

    for st in streams:
        if not isinstance(st, dict):
            continue
        ctype = (st.get("codec_type") or "").lower()
        tags = st.get("tags") or {}
        if not isinstance(tags, dict):
            tags = {}
        lang = str(tags.get("language") or tags.get("LANGUAGE") or "").strip().lower()
        title = str(tags.get("title") or tags.get("TITLE") or "").strip()

        if ctype == "video" and video_resolution is None:
            w = int(st.get("width") or 0)
            h = int(st.get("height") or 0)
            video_codec = st.get("codec_name") or None
            if h >= 2000 or w >= 3600:
                video_resolution = "4K"
            elif h >= 1000 or w >= 1800:
                video_resolution = "1080p"
            elif h >= 700 or w >= 1200:
                video_resolution = "720p"
            elif h >= 400:
                video_resolution = "480p"
            elif h > 0:
                video_resolution = f"{h}p"
        elif ctype == "audio":
            channels = int(st.get("channels") or 0)
            codec = str(st.get("codec_name") or "").strip().lower()
            ch_lbl = _format_channel_label(channels)
            codec_lbl = _format_audio_codec_label(codec)
            summary = "1.0 Mono" if channels == 1 else f"{ch_lbl} {codec_lbl}".strip()
            a_idx = len(audio_streams)
            disp_parts = [summary]
            if lang:
                disp_parts.append(lang.upper())
            if title:
                disp_parts.append(title)
            audio_streams.append({
                "audio_index": a_idx,
                "stream_index": st.get("index"),
                "codec": codec,
                "codec_label": codec_lbl,
                "channels": channels,
                "channel_layout": st.get("channel_layout") or "",
                "language": lang or None,
                "title": title or None,
                "summary": summary,
                "label": " — ".join(disp_parts),
            })
        elif ctype == "subtitle":
            s_idx = len(subtitle_streams)
            codec = str(st.get("codec_name") or "").strip().lower()
            subtitle_streams.append({
                "sub_index": s_idx,
                "stream_index": st.get("index"),
                "codec": codec,
                "language": lang or None,
                "title": title or None,
            })

    best_audio = None
    if audio_streams:
        best_audio = max(
            audio_streams,
            key=lambda a: (
                int(a.get("channels") or 0),
                1 if (a.get("language") or "") in ("eng", "en") else 0,
                -int(a.get("audio_index") or 0),
            ),
        )

    return {
        "chapter_count": len(chapters),
        "video_resolution": video_resolution,
        "video_codec": video_codec,
        "audio_summary": best_audio.get("summary") if best_audio else None,
        "audio_channels": best_audio.get("channels") if best_audio else None,
        "audio_track_count": len(audio_streams),
        "subtitle_count": len(subtitle_streams),
        "audio_streams": audio_streams,
        "subtitle_streams": subtitle_streams,
    }


class MediaAnalyzer:
    def __init__(self, ffmpeg_bin: str = "ffmpeg", ffprobe_bin: str = "ffprobe"):
        self.ffmpeg_bin = self._resolve(ffmpeg_bin, ["/snap/bin/ffmpeg", "/usr/bin/ffmpeg"])
        self.ffprobe_bin = self._resolve(ffprobe_bin, ["/snap/bin/ffprobe", "/usr/bin/ffprobe"])
        self.tesseract_bin = self._resolve("tesseract", ["/usr/bin/tesseract"])
        self.has_tesseract = bool(shutil.which(self.tesseract_bin) or os.path.exists(self.tesseract_bin))

    def _resolve(self, name: str, fallbacks: list[str]) -> str:
        for f in [name] + fallbacks:
            if shutil.which(f) or os.path.exists(f):
                return f
        return name

    async def probe(self, video_path: Path) -> dict:
        """Runs ffprobe to inspect streams, format, and chapters."""
        cmd = [
            self.ffprobe_bin,
            "-v", "error",
            "-show_streams",
            "-show_format",
            "-show_chapters",
            "-of", "json",
            str(video_path)
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await proc.communicate()
            import json
            return json.loads(stdout.decode().strip())
        except Exception as e:
            logger.debug("ffprobe probe failed: %s", e)
            return {}

    async def get_duration(self, video_path: Path) -> int:
        """Returns video duration in seconds via ffprobe."""
        cmd = [
            self.ffprobe_bin,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path)
        ]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            stdout, _ = await proc.communicate()
            val = int(float(stdout.decode().strip() or 0))
            # For raw MPEG-2 VOB streams, container format=duration can be inaccurate (e.g. 40s on a 2GB file).
            # If duration is unexpectedly low for a large file, estimate from DVD MPEG-2 bitrates (~5.5 Mbps / ~680 KB/s)
            if video_path.suffix.lower() == ".vob" and val < 600:
                try:
                    size_b = video_path.stat().st_size
                    if size_b > 150 * 1024 * 1024:
                        est_sec = int(size_b / (680 * 1024))
                        return max(val, est_sec)
                except Exception:
                    pass
            return val
        except Exception as e:
            logger.debug("ffprobe duration failed: %s", e)
            return 0

    async def extract_title_card_frames(self, video_path: Path, output_dir: Path) -> list[Path]:
        """
        Extracts candidate frames past opening "Previously on..." recaps across the episode body.
        - For 45-60 min dramas (>= 2200s): samples at [90, 300, 720, 1320, 1920]
        - For 16-36 min episodes (960-2199s): samples at [90, 240, 540, 900, 1260]
        - For 6-15 min shorts/cartoons (< 960s): captures both Part-2 immediate title cards (8s/20s)
          and Part-1 post-theme title cards (42s/60s) plus main-body scenes at [8, 20, 42, 60, 150, 320]
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        dur = await self.get_duration(video_path)
        if dur >= 2200:
            timestamps = [90, 300, 720, 1320, 1920]
        elif dur >= 960:
            timestamps = [90, 240, 540, 900, 1260]
        else:
            timestamps = [8, 20, 42, 60, 150, 320]
        if dur > 0:
            filtered = [ts for ts in timestamps if ts < dur - 5]
            if len(filtered) >= 3:
                timestamps = filtered
            elif dur >= 120:
                timestamps = [max(1, int(dur * f)) for f in (0.08, 0.22, 0.42, 0.62, 0.78)]
            else:
                timestamps = filtered or [max(1, dur // 3)]

        extracted_images = []

        for idx, ts in enumerate(timestamps):
            out_img = output_dir / f"{video_path.stem}_frame_{idx}_{ts}s.jpg"
            cmd = [
                self.ffmpeg_bin,
                "-y",
                "-ss", str(ts),
                "-i", str(video_path),
                "-frames:v", "1",
                "-q:v", "3",
                str(out_img)
            ]
            try:
                proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                await proc.communicate()
                if out_img.exists() and out_img.stat().st_size > 5000:
                    extracted_images.append(out_img)
            except Exception as e:
                logger.warning("Frame extraction at %ds failed: %s", ts, e)

        return extracted_images

    async def extract_triage_preview_frames(
        self,
        video_path: Path,
        output_dir: Path,
        job_id: str,
        duration_sec: int = 0,
        fractions: tuple[float, ...] = (0.15, 0.45, 0.75),
        suffix: str = "",
    ) -> list[Path]:
        """Extracts 3 fast keyframes (~15%, 45%, 75% by default) from the primary track for visual profile triage."""
        output_dir.mkdir(parents=True, exist_ok=True)
        dur = duration_sec if duration_sec and duration_sec > 0 else await self.get_duration(video_path)
        if dur >= 120:
            timestamps = [max(15, int(dur * frac)) for frac in fractions]
        elif dur > 30:
            timestamps = [max(5, int(dur * frac)) for frac in fractions]
        else:
            timestamps = [15, 45, 75]

        tag = f"_{suffix}" if suffix else ""

        async def _grab(idx: int, ts: int) -> Optional[Path]:
            out_img = output_dir / f"triage_{job_id}{tag}_{idx}.jpg"
            cmd = [
                self.ffmpeg_bin,
                "-y",
                "-ss", str(ts),
                "-i", str(video_path),
                "-frames:v", "1",
                "-vf", "scale=640:-1",
                "-q:v", "4",
                str(out_img),
            ]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                await asyncio.wait_for(proc.communicate(), timeout=10.0)
                if out_img.exists() and out_img.stat().st_size > 2000:
                    return out_img
            except Exception as e:
                logger.debug("Triage preview extraction at %ds failed for %s: %s", ts, video_path.name, e)
            return None

        results = await asyncio.gather(*(_grab(idx, ts) for idx, ts in enumerate(timestamps)))
        return [p for p in results if p is not None]

    async def extract_thumbnail(
        self,
        video_path: Path,
        output_path: Path,
        timestamp: int = 120,
        extract_scrub: bool = True,
        duration_sec: Optional[int] = None
    ) -> Optional[Path]:
        """Extracts a single representative thumbnail for the UI staging queue, and optionally scrub thumbnails."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-ss", str(timestamp),
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=640:-1",
            "-q:v", "4",
            str(output_path)
        ]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            await proc.communicate()
        except Exception as e:
            logger.warning("Failed to extract thumbnail for %s: %s", video_path.name, e)

        if extract_scrub and output_path.exists():
            track_id = output_path.stem
            try:
                asyncio.create_task(self.extract_scrub_thumbnails(
                    video_path=video_path,
                    output_dir=output_path.parent,
                    track_id=track_id,
                    duration_sec=duration_sec,
                    count=20
                ))
            except Exception as e:
                logger.debug("Could not spawn scrub thumbnail extraction for %s: %s", track_id, e)

        return output_path if output_path.exists() else None

    async def extract_scrub_thumbnails(
        self,
        video_path: Path,
        output_dir: Path,
        track_id: str,
        duration_sec: Optional[int] = None,
        count: int = 20
    ) -> list[str]:
        """
        Extracts `count` (default 20) evenly-spaced preview thumbnails across video duration.
        Saves files as {track_id}_{idx}.jpg.
        Returns list of relative web paths (e.g. ['/thumbnails/{track_id}_0.jpg', ...]).
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        if not duration_sec or duration_sec <= 0:
            duration_sec = await self.get_duration(video_path)
        if not duration_sec or duration_sec <= 0:
            duration_sec = 1200

        timestamps = [int(duration_sec * (0.05 + 0.90 * i / max(1, count - 1))) for i in range(count)]

        async def _extract_frame(sec: int, idx: int) -> Optional[Path]:
            out_file = output_dir / f"{track_id}_{idx}.jpg"
            if out_file.exists() and out_file.stat().st_size > 1000:
                return out_file
            cmd = [
                self.ffmpeg_bin,
                "-y",
                "-ss", str(sec),
                "-i", str(video_path),
                "-frames:v", "1",
                "-vf", "scale=480:-1",
                "-q:v", "5",
                str(out_file)
            ]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                await proc.communicate()
                return out_file if out_file.exists() else None
            except Exception as e:
                logger.warning("Failed to extract scrub frame %d for %s: %s", idx, video_path.name, e)
                return None

        tasks = [_extract_frame(ts, i) for i, ts in enumerate(timestamps)]
        await asyncio.gather(*tasks)

        # Also ensure primary thumbnail exists if it was missing
        primary_thumb = output_dir / f"{track_id}.jpg"
        if not primary_thumb.exists():
            first_valid = output_dir / f"{track_id}_0.jpg"
            if first_valid.exists():
                import shutil
                shutil.copyfile(first_valid, primary_thumb)

        return [
            f"/thumbnails/{track_id}_{i}.jpg"
            for i in range(count)
            if (output_dir / f"{track_id}_{i}.jpg").exists()
        ]

    async def _extract_text_subtitle_window(
        self,
        video_path: Path,
        target_map: str,
        start_sec: int,
        duration_sec: int,
        max_lines: int,
    ) -> list[str]:
        """Extracts cleaned dialogue lines from a text subtitle stream within `[start_sec, start_sec + duration_sec]`."""
        import re

        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-ss", str(max(0, int(start_sec))),
            "-t", str(max(1, int(duration_sec))),
            "-i", str(video_path),
            "-map", target_map,
            "-f", "srt",
            "-",
        ]
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
            raw_srt = stdout.decode("utf-8", errors="ignore")
            lines = []
            for line in raw_srt.splitlines():
                cleaned = re.sub(r"<[^>]+>", "", line).strip()
                if not cleaned or cleaned.isdigit() or "-->" in cleaned:
                    continue
                lines.append(cleaned)
            return lines[:max_lines]
        except Exception as e:
            logger.debug("Subtitle text window extraction (%ss+%ss) failed: %s", start_sec, duration_sec, e)
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return []

    @staticmethod
    def _sort_preferred_subtitle_streams(sub_streams: list[dict]) -> list[dict]:
        """Sorts candidate subtitle streams preferring non-forced English/undetermined tracks."""
        if not sub_streams:
            return []

        def _stream_rank(s: dict) -> tuple[int, int, int]:
            tags = s.get("tags") or {}
            if not isinstance(tags, dict):
                tags = {}
            disp = s.get("disposition") or {}
            if not isinstance(disp, dict):
                disp = {}
            title_low = str(tags.get("title") or tags.get("TITLE") or "").strip().lower()
            is_non_forced = 0 if (disp.get("forced") == 1 or "forced" in title_low) else 1
            lang = str(tags.get("language") or tags.get("LANGUAGE") or "").strip().lower()
            if lang in ("eng", "en"):
                lang_pref = 2
            elif not lang or lang == "und":
                lang_pref = 1
            else:
                lang_pref = 0
            return (is_non_forced, lang_pref, -int(s.get("index") or 0))

        return sorted(sub_streams, key=_stream_rank, reverse=True)

    @classmethod
    def _pick_preferred_subtitle_stream(cls, sub_streams: list[dict]) -> Optional[dict]:
        """Selects the preferred non-forced English/undetermined stream from a candidate subtitle list."""
        ordered = cls._sort_preferred_subtitle_streams(sub_streams)
        return ordered[0] if ordered else None

    async def extract_subtitles_sample(self, video_path: Path, max_duration_sec: int = 300) -> str:
        """
        Extracts dialogue samples from text subtitles (skipping early recaps and covering
        early + mid-episode windows on full episodes) or falls back to clean-canvas OCR
        for bitmap subtitles (dvd_subtitle, hdmv_pgs_subtitle).
        """
        text_codecs = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
        probe_info: dict = {}
        dur = 0
        try:
            probe_info = await self.probe(video_path)
            raw_dur = (probe_info.get("format") or {}).get("duration")
            if raw_dur:
                dur = int(float(raw_dur))
        except Exception as e:
            logger.debug("Failed to probe subtitle streams: %s", e)

        if dur <= 0:
            dur = await self.get_duration(video_path)

        all_sub_streams = [
            s for s in (probe_info.get("streams") or [])
            if isinstance(s, dict) and s.get("codec_type") == "subtitle"
        ]
        text_streams = [
            s for s in all_sub_streams
            if str(s.get("codec_name") or "").lower() in text_codecs
        ]
        chosen_text = self._pick_preferred_subtitle_stream(text_streams)

        if chosen_text is not None or not all_sub_streams:
            target_map = f"0:{chosen_text['index']}" if chosen_text and "index" in chosen_text else "0:s:0"
            if dur >= 960 and max_duration_sec >= 240:
                mid_start = max(360, int(dur * 0.45))
                early_lines = await self._extract_text_subtitle_window(video_path, target_map, 60, 240, 75)
                mid_lines = await self._extract_text_subtitle_window(video_path, target_map, mid_start, 240, 55)
                if early_lines and mid_lines:
                    return "\n...\n".join(["\n".join(early_lines), "\n".join(mid_lines)])
                combined = early_lines or mid_lines
                if combined:
                    return "\n".join(combined)
                fallback = await self._extract_text_subtitle_window(video_path, target_map, 0, max_duration_sec, 120)
                if fallback:
                    return "\n".join(fallback)
            else:
                start_at = 60 if dur >= 960 else 0
                lines = await self._extract_text_subtitle_window(video_path, target_map, start_at, max_duration_sec, 100)
                if not lines and start_at > 0:
                    lines = await self._extract_text_subtitle_window(video_path, target_map, 0, max_duration_sec, 100)
                if lines:
                    return "\n".join(lines)

        # Fallback to clean-canvas OCR on bitmap subtitles (dvd_subtitle, pgs) if text subtitles yielded nothing
        if getattr(self, "has_tesseract", False):
            try:
                sample_cap = 6 if max_duration_sec < 240 else 14
                ocr_text = await self._extract_bitmap_subtitles_sample(
                    video_path,
                    max_samples=sample_cap,
                    probe_info=probe_info,
                    duration_sec=dur,
                )
                if ocr_text:
                    return ocr_text
            except Exception as e_ocr:
                logger.debug("Bitmap subtitle OCR fallback failed: %s", e_ocr)

        return ""

    async def _extract_bitmap_subtitles_sample(
        self,
        video_path: Path,
        max_samples: int = 14,
        probe_info: Optional[dict] = None,
        duration_sec: int = 0,
    ) -> str:
        """
        Extracts dialogue lines from bitmap subtitle streams (dvd_subtitle, PGS, DVB) by
        rendering isolated subtitle bitmaps onto a solid black synthetic canvas (`-vn -an`)
        and running Tesseract OCR across early + mid-episode windows.
        """
        import re
        import tempfile

        bitmap_codecs = {"dvd_subtitle", "hdmv_pgs_subtitle", "pgssub", "dvb_subtitle"}
        if not probe_info:
            probe_info = await self.probe(video_path)
        all_sub_streams = [
            s for s in (probe_info.get("streams") or [])
            if isinstance(s, dict) and s.get("codec_type") == "subtitle"
        ]
        bitmap_streams = [
            s for s in all_sub_streams
            if str(s.get("codec_name") or "").lower() in bitmap_codecs
        ]
        ordered_candidates = self._sort_preferred_subtitle_streams(bitmap_streams)
        if not ordered_candidates and all_sub_streams:
            ordered_candidates = [all_sub_streams[0]]

        if not duration_sec or duration_sec <= 0:
            raw_dur = ((probe_info or {}).get("format") or {}).get("duration")
            if raw_dur:
                try:
                    duration_sec = int(float(raw_dur))
                except (TypeError, ValueError):
                    duration_sec = 0

        async def _run_packet_probe(rel_idx: int, read_intervals: Optional[str]) -> list[tuple[float, float]]:
            proc_probe: Optional[asyncio.subprocess.Process] = None
            try:
                cmd_probe = [self.ffprobe_bin, "-v", "error"]
                if read_intervals:
                    cmd_probe.extend(["-read_intervals", read_intervals])
                cmd_probe.extend([
                    "-select_streams", f"s:{rel_idx}",
                    "-show_entries", "packet=pts_time,duration_time",
                    "-of", "csv=p=0",
                    str(video_path),
                ])
                proc_probe = await asyncio.create_subprocess_exec(
                    *cmd_probe, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, _ = await asyncio.wait_for(proc_probe.communicate(), timeout=12.0)
                packet_lines = [l.strip() for l in stdout.decode("utf-8", errors="ignore").splitlines() if l.strip()]
            except Exception as e:
                logger.debug("Bitmap subtitle packet probe failed or timed out: %s", e)
                if proc_probe is not None and proc_probe.returncode is None:
                    try:
                        proc_probe.kill()
                        await proc_probe.wait()
                    except Exception:
                        pass
                return []

            timed_pkts: list[tuple[float, float]] = []
            fallback_pkts: list[tuple[float, float]] = []
            for line in packet_lines:
                parts = line.split(",")
                if len(parts) < 2:
                    continue
                try:
                    pts = float(parts[0])
                except ValueError:
                    continue
                try:
                    dur = float(parts[1])
                except ValueError:
                    fallback_pkts.append((pts, 1.5))
                    continue
                if dur >= 0.8:
                    timed_pkts.append((pts, dur))
            # Prefer packets with explicit duration to skip empty Blu-ray PGS clear packets (duration=N/A)
            return timed_pkts if timed_pkts else fallback_pkts

        async def _probe_stream_packets(rel_idx: int) -> list[tuple[float, float]]:
            if duration_sec >= 600:
                mid_start = max(420, int(duration_sec * 0.45))
                primary = await _run_packet_probe(rel_idx, f"60%+300,{mid_start}%+300")
                if len(primary) >= 4:
                    return primary
                late_start = max(300, int(duration_sec * 0.72))
                secondary = await _run_packet_probe(rel_idx, f"0%+300,{late_start}%+240")
                if not secondary:
                    return primary
                dedup: dict[tuple[float, float], tuple[float, float]] = {}
                for pts, dur in primary + secondary:
                    dedup[(round(pts, 2), round(dur, 2))] = (pts, dur)
                return sorted(dedup.values(), key=lambda x: x[0])
            if duration_sec > 0:
                return await _run_packet_probe(rel_idx, "0%+360")
            return await _run_packet_probe(rel_idx, None)

        candidates_to_probe: list[Optional[dict]] = list(ordered_candidates) if ordered_candidates else [None]
        best_choice: Optional[tuple[Optional[dict], int, Optional[int], list[tuple[float, float]]]] = None
        for cand in candidates_to_probe:
            c_idx: Optional[int] = cand.get("index") if cand else None
            c_rel_idx = 0
            if cand is not None:
                for ord_idx, s in enumerate(all_sub_streams):
                    if s is cand or (c_idx is not None and s.get("index") == c_idx):
                        c_rel_idx = ord_idx
                        break
            c_packets = await _probe_stream_packets(c_rel_idx)
            if best_choice is None or len(c_packets) > len(best_choice[3]):
                best_choice = (cand, c_rel_idx, c_idx, c_packets)
            if len(c_packets) >= 10:
                break

        if best_choice is None or not best_choice[3]:
            return ""

        chosen_bmp, s_rel_idx, stream_idx, raw_packets = best_choice
        stream_spec = f"0:{stream_idx}" if stream_idx is not None else f"0:s:{s_rel_idx}"
        codec_low = str((chosen_bmp or {}).get("codec_name") or "").lower()
        try:
            raw_w = int((chosen_bmp or {}).get("width") or 0)
            raw_h = int((chosen_bmp or {}).get("height") or 0)
        except (TypeError, ValueError):
            raw_w, raw_h = 0, 0
        if raw_w > 0 and raw_h > 0:
            canvas_w, canvas_h = raw_w, raw_h
        elif "pgs" in codec_low:
            canvas_w, canvas_h = 1920, 1080
        else:
            canvas_w, canvas_h = 720, 480

        upper_cap = max(1200.0, duration_sec * 0.80) if duration_sec > 0 else 1e9
        preferred = [(pts, dur) for pts, dur in raw_packets if 60.0 <= pts <= upper_cap]
        if duration_sec >= 600 and len(preferred) >= 4:
            pool = preferred
        else:
            pool = [(pts, dur) for pts, dur in raw_packets if pts >= 10.0] or raw_packets

        spaced: list[tuple[float, float]] = []
        last_pts = -999.0
        for pts, dur in pool:
            if pts - last_pts >= 2.5:
                spaced.append((pts, dur))
                last_pts = pts

        if len(spaced) > max_samples > 0:
            idxs = [int(i * (len(spaced) - 1) / max(1, max_samples - 1)) for i in range(max_samples)]
            # Preserve sorted order while deduplicating any repeated index
            chosen = [spaced[idx] for idx in dict.fromkeys(idxs)]
        else:
            chosen = spaced

        sem = asyncio.Semaphore(4)

        async def _ocr_single(pts: float, dur: float, out_dir: str, idx: int) -> Optional[tuple[float, str]]:
            async with sem:
                tmp_img = os.path.join(out_dir, f"sub_{idx}.png")
                start = max(0.0, pts - 1.0)
                sample_t = pts + min(0.35, dur / 2.0)
                cmd_frame = [
                    self.ffmpeg_bin,
                    "-y",
                    "-vn",
                    "-an",
                    "-copyts",
                    "-ss", f"{start:.3f}",
                    "-i", str(video_path),
                    "-f", "lavfi",
                    "-i", f"color=c=black:s={canvas_w}x{canvas_h}:r=5:d=3",
                    "-filter_complex",
                    f"[1:v]setpts=PTS+{start:.3f}/TB[bg];[bg][{stream_spec}]overlay=eof_action=pass,trim=start={sample_t:.3f},negate,format=gray",
                    "-frames:v", "1",
                    tmp_img,
                ]
                pf: Optional[asyncio.subprocess.Process] = None
                po: Optional[asyncio.subprocess.Process] = None
                try:
                    pf = await asyncio.create_subprocess_exec(
                        *cmd_frame, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                    )
                    await asyncio.wait_for(pf.communicate(), timeout=6.0)
                    if not (os.path.exists(tmp_img) and os.path.getsize(tmp_img) > 100):
                        return None

                    po = await asyncio.create_subprocess_exec(
                        self.tesseract_bin, tmp_img, "stdout", "--psm", "6",
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    out, _ = await asyncio.wait_for(po.communicate(), timeout=4.0)
                    txt = re.sub(r"\s+", " ", out.decode("utf-8", errors="ignore").strip())
                    if len(txt) >= 3 and sum(ch.isalnum() for ch in txt) >= 2:
                        return (pts, txt)
                except Exception as err:
                    logger.debug("Bitmap subtitle OCR step at %.2fs failed: %s", pts, err)
                    for proc_ref in (pf, po):
                        if proc_ref is not None and proc_ref.returncode is None:
                            try:
                                proc_ref.kill()
                                await proc_ref.wait()
                            except Exception:
                                pass
                return None

        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                ocr_results = await asyncio.gather(
                    *(_ocr_single(pts, dur, tmp_dir, idx) for idx, (pts, dur) in enumerate(chosen))
                )
        except Exception as e:
            logger.debug("Bitmap subtitle OCR fallback failed: %s", e)
            return ""

        dialogue_lines: list[str] = []
        for item in sorted((r for r in ocr_results if r is not None), key=lambda x: x[0]):
            _, txt = item
            if not dialogue_lines or dialogue_lines[-1] != txt:
                dialogue_lines.append(txt)
        return "\n".join(dialogue_lines)

    async def extract_frame_at(self, video_path: Path, output_path: Path, timestamp_sec: int) -> Optional[Path]:
        """Extracts a single JPEG preview frame at timestamp_sec for visual title-card comparison."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        ts = max(0, int(timestamp_sec))
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-ss", str(ts),
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=640:-1",
            "-q:v", "4",
            str(output_path),
        ]
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if output_path.exists() and output_path.stat().st_size > 1000:
                return output_path
        except Exception as err:
            logger.debug("Single-frame extraction failed at %ds for %s: %s", ts, video_path, err)
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
        return None

    async def detect_playback_anomalies(self, video_path: Path, timeout_sec: float = 15.0) -> list[dict]:
        """Scans video packet PTS timestamps without decoding to detect dropped-frame gaps."""
        cmd = [
            self.ffprobe_bin,
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "packet=pts_time",
            "-of", "csv=p=0",
            str(video_path),
        ]
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
            if proc.returncode != 0:
                return []
            pts_values: list[float] = []
            for line in stdout.decode("utf-8", errors="ignore").splitlines():
                token = line.strip().split(",", 1)[0].strip()
                if not token or token == "N/A":
                    continue
                try:
                    pts_values.append(float(token))
                except ValueError:
                    continue
            return analyze_video_pts_gaps(pts_values)
        except Exception as err:
            logger.debug("PTS anomaly scan skipped for %s: %s", video_path, err)
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return []
