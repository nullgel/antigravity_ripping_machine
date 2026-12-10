import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Optional

logger = logging.getLogger("agrm.media_analyzer")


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
        Extracts candidate frames around typical title card & main-body timestamps.
        - For 45-60 min dramas (>= 2200s): samples at [60, 180, 300, 600, 900]
        - For 16-36 min episodes (960-2199s): skips 0-35s opening recap territory and samples at [45, 75, 120, 240, 420]
        - For 6-15 min shorts/cartoons (< 960s): captures both Part-2 immediate title cards (8s/20s)
          and Part-1 post-theme title cards (42s/60s) plus main-body scenes at [8, 20, 42, 60, 150, 320]
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        dur = await self.get_duration(video_path)
        if dur >= 2200:
            timestamps = [60, 180, 300, 600, 900]
        elif dur >= 960:
            timestamps = [45, 75, 120, 240, 420]
        else:
            timestamps = [8, 20, 42, 60, 150, 320]
        if dur > 0:
            timestamps = [ts for ts in timestamps if ts < dur - 2] or [max(1, dur // 3)]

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
    ) -> list[Path]:
        """Extracts 3 fast keyframes (~15%, 45%, 75%) from the primary track for visual profile triage."""
        output_dir.mkdir(parents=True, exist_ok=True)
        dur = duration_sec if duration_sec and duration_sec > 0 else await self.get_duration(video_path)
        if dur >= 120:
            timestamps = [max(15, int(dur * frac)) for frac in (0.15, 0.45, 0.75)]
        elif dur > 30:
            timestamps = [max(5, int(dur * frac)) for frac in (0.2, 0.5, 0.8)]
        else:
            timestamps = [15, 45, 75]

        async def _grab(idx: int, ts: int) -> Optional[Path]:
            out_img = output_dir / f"triage_{job_id}_{idx}.jpg"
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

    async def extract_subtitles_sample(self, video_path: Path, max_duration_sec: int = 300) -> str:
        """
        Extracts the first few minutes of text subtitles (SRT/ASS/subrip/mov_text) to string.
        Probes streams to find the best text subtitle stream instead of blindly assuming 0:s:0.
        """
        target_map = "0:s:0"
        try:
            probe_info = await self.probe(video_path)
            sub_streams = [
                s for s in probe_info.get("streams", [])
                if s.get("codec_type") == "subtitle"
            ]
            text_codecs = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
            for s in sub_streams:
                codec = s.get("codec_name", "").lower()
                if codec in text_codecs:
                    target_map = f"0:{s.get('index')}"
                    break
        except Exception as e:
            logger.debug("Failed to probe subtitle streams: %s", e)

        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-ss", "0",
            "-t", str(max_duration_sec),
            "-i", str(video_path),
            "-map", target_map,
            "-f", "srt",
            "-"
        ]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            stdout, _ = await proc.communicate()
            raw_srt = stdout.decode("utf-8", errors="ignore")
            # Strip timestamps, formatting tags, and index lines to produce clean text lines
            import re
            lines = []
            for line in raw_srt.splitlines():
                line = re.sub(r"<[^>]+>", "", line).strip()
                if not line or line.isdigit() or "-->" in line:
                    continue
                lines.append(line)
            if lines:
                return "\n".join(lines[:120])
        except Exception as e:
            logger.debug("Subtitle text extraction failed: %s", e)

        # Fallback to OCR on bitmap subtitles (dvd_subtitle, pgs) if text subtitles yielded nothing
        if getattr(self, "has_tesseract", False):
            try:
                ocr_text = await self._extract_bitmap_subtitles_sample(video_path)
                if ocr_text:
                    return ocr_text
            except Exception as e_ocr:
                logger.debug("Bitmap subtitle OCR fallback failed: %s", e_ocr)

        return ""

    async def _extract_bitmap_subtitles_sample(self, video_path: Path, max_samples: int = 2) -> str:
        """
        Extracts sample dialogue lines from bitmap subtitle streams (dvd_subtitle, pgs)
        by overlaying subtitle frames onto video and OCR'ing with tesseract.
        """
        import tempfile
        import re

        try:
            cmd_probe = [
                self.ffprobe_bin,
                "-v", "error",
                "-select_streams", "s:0",
                "-show_entries", "packet=pts_time,duration_time",
                "-of", "csv=p=0",
                str(video_path)
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd_probe, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=4.0)
            packet_lines = [l.strip() for l in stdout.decode("utf-8", errors="ignore").splitlines() if l.strip()]

            dialogue_lines = []
            for line in packet_lines:
                parts = line.split(",")
                if len(parts) < 2:
                    continue
                try:
                    pts = float(parts[0])
                    dur = float(parts[1])
                except ValueError:
                    continue

                if pts < 2.0 or dur < 0.8:
                    continue
                if pts > 45.0 or len(dialogue_lines) >= max_samples:
                    break

                sample_time = pts + min(1.0, dur / 2.0)
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
                    tmp_img = tmp.name

                try:
                    cmd_frame = [
                        self.ffmpeg_bin,
                        "-y",
                        "-i", str(video_path),
                        "-ss", f"{sample_time:.3f}",
                        "-filter_complex", "[0:v][0:s:0]overlay",
                        "-frames:v", "1",
                        "-update", "1",
                        tmp_img
                    ]
                    pf = await asyncio.create_subprocess_exec(
                        *cmd_frame, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                    )
                    await asyncio.wait_for(pf.communicate(), timeout=4.0)

                    if os.path.exists(tmp_img) and os.path.getsize(tmp_img) > 1000:
                        po = await asyncio.create_subprocess_exec(
                            self.tesseract_bin, tmp_img, "stdout",
                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                        )
                        out, _ = await asyncio.wait_for(po.communicate(), timeout=3.0)
                        txt = re.sub(r"\s+", " ", out.decode("utf-8", errors="ignore").strip())
                        if len(txt) > 4:
                            dialogue_lines.append(txt)
                finally:
                    if os.path.exists(tmp_img):
                        try:
                            os.unlink(tmp_img)
                        except OSError:
                            pass

            if dialogue_lines:
                return "\n".join(dialogue_lines)
        except Exception as e:
            logger.debug("Bitmap subtitle OCR fallback failed or timed out: %s", e)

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

        return ""
