"""
backend/core/chapter_splitter.py

Handles embedded chapter extraction, intelligent preliminary split estimation,
and lossless stream cutting of multi-episode marathon tracks into individual episodes.
"""

import asyncio
import json
import logging
import math
import os
import shutil
from pathlib import Path
from typing import Optional, Any

logger = logging.getLogger("agrm.chapter_splitter")


def seconds_to_timestamp(sec: float) -> str:
    """Converts seconds (e.g. 1462.328) into HH:MM:SS.mmm format."""
    sec = max(0.0, sec)
    hours = int(sec // 3600)
    minutes = int((sec % 3600) // 60)
    seconds = sec % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:06.3f}"


def timestamp_to_seconds(ts: str) -> float:
    """Parses HH:MM:SS or HH:MM:SS.mmm or SS into float seconds."""
    if not ts:
        return 0.0
    parts = ts.strip().split(":")
    try:
        if len(parts) == 3:
            return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
        elif len(parts) == 2:
            return float(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 1:
            return float(parts[0])
    except ValueError:
        pass
    return 0.0


def format_duration_display(sec: float) -> str:
    """Formats duration for UI display (e.g. 24m 22s or 96:50)."""
    sec = max(0.0, sec)
    total_min = int(sec // 60)
    rem_sec = int(round(sec % 60))
    if total_min >= 60:
        hrs = total_min // 60
        mins = total_min % 60
        return f"{hrs}h {mins:02d}m"
    return f"{total_min}m {rem_sec:02d}s"


async def extract_chapters(media_path: Path) -> list[dict]:
    """
    Extracts embedded chapter markers from an MKV or MP4 file using ffprobe.
    Returns list of dicts with index, title, start_seconds, end_seconds, start_time, end_time, duration_seconds.
    """
    if not media_path.exists():
        logger.warning("Media path does not exist for chapter extraction: %s", media_path)
        return []

    ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
    cmd = [
        ffprobe_bin,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_chapters",
        str(media_path)
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            logger.warning("ffprobe failed on %s: %s", media_path, stderr.decode(errors="ignore"))
            return []

        data = json.loads(stdout.decode(errors="ignore"))
        raw_chapters = data.get("chapters", [])
        format_dur = float(data.get("format", {}).get("duration") or 0.0)
        parsed = []
        for ch in raw_chapters:
            start_sec = float(ch.get("start_time") or 0.0)
            end_sec = float(ch.get("end_time") or 0.0)
            if format_dur > 0:
                if start_sec >= format_dur - 1.0:
                    continue
                end_sec = min(end_sec, format_dur)
            dur = max(0.0, end_sec - start_sec)
            if format_dur > 0 and dur < 0.5:
                continue
            idx = len(parsed) + 1
            title = ch.get("tags", {}).get("title") or f"Chapter {idx}"
            parsed.append({
                "index": idx,
                "title": title,
                "start_seconds": round(start_sec, 3),
                "end_seconds": round(end_sec, 3),
                "start_time": seconds_to_timestamp(start_sec),
                "end_time": seconds_to_timestamp(end_sec),
                "duration_seconds": round(dur, 3),
                "duration_display": format_duration_display(dur)
            })
        return parsed
    except Exception as e:
        logger.error("Error extracting chapters from %s: %s", media_path, e)
        return []


def generate_preliminary_splits(
    track: dict,
    chapters: list[dict],
    disc_label: Optional[str] = None,
    boxset_registry: Optional[Any] = None
) -> tuple[list[dict], bool]:
    """
    Formulates the initial preliminary guess for splitting a multi-episode track.
    1. First checks the box set profile database for exact known chapter splits.
    2. Falls back to smart runtime/chapter count clustering (e.g. ~22 min or ~45 min episodes).

    Returns: (preliminary_splits, is_boxset_matched)
    """
    total_chapters = len(chapters)
    if total_chapters == 0:
        return [], False

    track_dur = float(track.get("duration_seconds") or 0.0)
    if track_dur > 0 and chapters[-1]["end_seconds"] > track_dur + 30.0:
        filtered = []
        for ch in chapters:
            start_sec = float(ch.get("start_seconds") or 0.0)
            if start_sec >= track_dur - 1.0:
                continue
            end_sec = min(float(ch.get("end_seconds") or 0.0), track_dur)
            dur = max(0.0, end_sec - start_sec)
            if dur < 0.5:
                continue
            idx = len(filtered) + 1
            filtered.append({
                **ch,
                "index": idx,
                "end_seconds": round(end_sec, 3),
                "end_time": seconds_to_timestamp(end_sec),
                "duration_seconds": round(dur, 3),
                "duration_display": format_duration_display(dur),
            })
        chapters = filtered
        total_chapters = len(chapters)
        if total_chapters == 0:
            return [], False

    total_duration = chapters[-1]["end_seconds"] if chapters else track_dur
    base_season = int(track.get("canonical_season") or 1)
    base_episode = int(track.get("canonical_episode") or 1)
    base_title = track.get("canonical_title") or f"Episode {base_episode}"

    # 1. Box Set Profile Lookup
    if boxset_registry:
        lookup_label = disc_label or track.get("disc_label") or ""
        ep_hint = track.get("canonical_episode")
        s_hint = track.get("canonical_season")
        fp_hint = track.get("disc_fingerprint")
        splits = boxset_registry.get_chapter_splits(
            lookup_label,
            lookup_label,
            season=s_hint,
            disc_fingerprint=fp_hint,
            episode=ep_hint,
        )
        if not splits and track.get("canonical_show"):
            splits = boxset_registry.get_chapter_splits(
                track["canonical_show"],
                lookup_label,
                season=base_season,
                disc_fingerprint=fp_hint,
                episode=ep_hint,
            )

        if splits:
            preliminary = []
            for s_idx, sp in enumerate(splits):
                ch_range = sp.get("chapters", [1, total_chapters])
                start_ch = max(1, min(ch_range[0], total_chapters))
                end_ch = max(start_ch, min(ch_range[1], total_chapters))

                start_sec = chapters[start_ch - 1]["start_seconds"]
                end_sec = chapters[end_ch - 1]["end_seconds"]
                dur = round(end_sec - start_sec, 3)

                preliminary.append({
                    "start_chapter": start_ch,
                    "end_chapter": end_ch,
                    "start_time": seconds_to_timestamp(start_sec),
                    "end_time": seconds_to_timestamp(end_sec),
                    "duration_seconds": dur,
                    "duration_display": format_duration_display(dur),
                    "canonical_season": sp.get("season", base_season),
                    "canonical_episode": sp.get("episode", base_episode + s_idx),
                    "canonical_title": sp.get("title", f"Episode {base_episode + s_idx}"),
                    "second_episode": sp.get("second_episode"),
                    "second_title": sp.get("second_title"),
                })
            return preliminary, True

    # 1.5 One-chapter-per-episode detection (e.g., 15–65 min chapters)
    meaningful_indices = [
        i for i, ch in enumerate(chapters)
        if float(ch.get("duration_seconds") or 0.0) >= 30.0
    ]
    if len(meaningful_indices) >= 2 and all(
        900.0 <= float(chapters[i].get("duration_seconds") or 0.0) <= 3900.0
        for i in meaningful_indices
    ):
        preliminary = []
        for ep_idx, ch_pos in enumerate(meaningful_indices):
            start_ch = ch_pos + 1
            end_ch = meaningful_indices[ep_idx + 1] if ep_idx + 1 < len(meaningful_indices) else total_chapters
            start_sec = chapters[start_ch - 1]["start_seconds"]
            end_sec = chapters[end_ch - 1]["end_seconds"]
            dur = round(end_sec - start_sec, 3)
            ep_num = base_episode + ep_idx
            ep_title = base_title if ep_idx == 0 else f"Episode {ep_num}"
            preliminary.append({
                "start_chapter": start_ch,
                "end_chapter": end_ch,
                "start_time": seconds_to_timestamp(start_sec),
                "end_time": seconds_to_timestamp(end_sec),
                "duration_seconds": dur,
                "duration_display": format_duration_display(dur),
                "canonical_season": base_season,
                "canonical_episode": ep_num,
                "canonical_title": ep_title,
                "second_episode": None,
                "second_title": None,
            })
        return preliminary, False

    # 2. Smart Heuristic Estimation
    # Decide target runtime per episode: ~22-24 mins (animation/sitcom) vs ~45-50 mins (drama)
    # If duration >= 30 mins (1800 sec), estimate number of episodes
    if total_duration >= 1800.0:
        # Check if length suggests 45-minute episodes or 22-minute episodes
        est_22 = round(total_duration / 1380.0)
        est_45 = round(total_duration / 2700.0)

        # Prefer 22 min chunks if divisible by chapters or if animation/standard half-hour
        if est_22 > 1 and (total_chapters % est_22 == 0 or est_22 <= total_chapters):
            num_episodes = max(2, min(est_22, total_chapters))
        elif est_45 > 1:
            num_episodes = max(2, min(est_45, total_chapters))
        else:
            num_episodes = max(2, min(est_22, total_chapters))
    elif total_duration >= 600.0 and total_chapters >= 2:
        # Could be two 11-minute segments
        num_episodes = 2
    else:
        num_episodes = 1

    # Distribute chapters into episode ranges. For half-hour (~10-30 min) 2-part blocks,
    # pick the chapter boundary closest to the runtime midpoint so intro+Part1 and Part2+credits balance.
    if num_episodes == 2 and 600.0 <= total_duration < 1800.0 and total_chapters >= 2:
        midpoint = total_duration / 2.0
        split_end_ch = min(
            range(1, total_chapters),
            key=lambda c: abs(chapters[c - 1]["end_seconds"] - midpoint),
        )
        chapter_ranges = [(1, split_end_ch), (split_end_ch + 1, total_chapters)]
    else:
        chapter_ranges = []
        chunk_size = total_chapters // num_episodes
        remainder = total_chapters % num_episodes
        cur_start_idx = 1
        for ep_idx in range(num_episodes):
            extra = 1 if ep_idx < remainder else 0
            seg_len = chunk_size + extra
            cur_end_idx = min(total_chapters, cur_start_idx + seg_len - 1)
            chapter_ranges.append((cur_start_idx, cur_end_idx))
            cur_start_idx = cur_end_idx + 1

    preliminary = []
    for ep_idx, (cur_start_idx, cur_end_idx) in enumerate(chapter_ranges):
        start_sec = chapters[cur_start_idx - 1]["start_seconds"]
        end_sec = chapters[cur_end_idx - 1]["end_seconds"]
        dur = round(end_sec - start_sec, 3)
        if ep_idx == 0:
            ep_num = base_episode
            ep_title = base_title
        elif num_episodes == 2 and ep_idx == 1:
            ep_num = int(track.get("second_episode") or (base_episode + 1))
            ep_title = track.get("second_title") or f"Episode {ep_num}"
        else:
            ep_num = base_episode + ep_idx
            ep_title = f"Episode {ep_num}"

        preliminary.append({
            "start_chapter": cur_start_idx,
            "end_chapter": cur_end_idx,
            "start_time": seconds_to_timestamp(start_sec),
            "end_time": seconds_to_timestamp(end_sec),
            "duration_seconds": dur,
            "duration_display": format_duration_display(dur),
            "canonical_season": base_season,
            "canonical_episode": ep_num,
            "canonical_title": ep_title,
            "second_episode": None,
            "second_title": None,
        })

    return preliminary, False


def _escape_ffmetadata(value: str) -> str:
    """Escapes special characters for FFmpeg ffmetadata values."""
    return (
        value.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", "\\\n")
    )


def _build_segment_ffmetadata(
    source_chapters: list[dict],
    start_sec: float,
    end_sec: float,
) -> Optional[str]:
    """
    Builds shifted FFMETADATA1 chapter text for a split segment, or returns None
    when fewer than 2 source chapters overlap the segment (so chapters are stripped).
    """
    overlapping = []
    for ch in source_chapters:
        ov_start = max(float(ch["start_seconds"]), start_sec)
        ov_end = min(float(ch["end_seconds"]), end_sec)
        if ov_end - ov_start >= 1.0:
            overlapping.append((ov_start, ov_end, ch.get("title") or f"Chapter {len(overlapping) + 1}"))

    if len(overlapping) < 2:
        return None

    lines = [";FFMETADATA1"]
    for idx, (ov_start, ov_end, title) in enumerate(overlapping, start=1):
        rel_start_ms = max(0, int(round((ov_start - start_sec) * 1000)))
        rel_end_ms = max(rel_start_ms + 1, int(round((ov_end - start_sec) * 1000)))
        lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={rel_start_ms}",
            f"END={rel_end_ms}",
            f"title={_escape_ffmetadata(str(title))}",
        ])
    return "\n".join(lines) + "\n"


async def execute_split(
    master_path: Path,
    segments: list[dict],
    output_dir: Path,
    thumb_dir: Path,
    job_id: str,
    track: dict
) -> list[dict]:
    """
    Executes lossless stream cuts using ffmpeg (-c copy) on specified chapter boundaries.
    Generates primary thumbnails and 20 scrub preview frames for each resulting episode track.
    Returns list of track dicts formatted for insertion into SQLite tracks table.
    """
    if not master_path.exists():
        raise FileNotFoundError(f"Source media file not found: {master_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    thumb_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    show_name = track.get("canonical_show") or "TV Series"
    source_chapters = await extract_chapters(master_path)

    used_ids: set[str] = {track["id"]} if track.get("id") else set()
    used_paths: set[Path] = {master_path.resolve()}
    created_tracks = []

    for idx, seg in enumerate(segments):
        season_num = int(seg.get("canonical_season") or 1)
        ep_num = int(seg.get("canonical_episode") or (idx + 1))
        sec_ep = seg.get("second_episode")
        sec_ep_int = int(sec_ep) if sec_ep else None

        suffix = f"s{season_num:02d}e{ep_num:02d}"
        if sec_ep_int:
            suffix += f"e{sec_ep_int:02d}"

        base_id = f"{job_id}_{suffix}"
        new_track_id = base_id
        if new_track_id in used_ids:
            v = 2
            while f"{base_id}_v{v}" in used_ids:
                v += 1
            new_track_id = f"{base_id}_v{v}"
        used_ids.add(new_track_id)

        base_stem = f"{job_id}_t{idx + 1:02d}_{suffix}"
        out_filename = f"{base_stem}.mkv"
        out_file = output_dir / out_filename
        if out_file.resolve() in used_paths:
            v = 2
            while (output_dir / f"{base_stem}_v{v}.mkv").resolve() in used_paths:
                v += 1
            out_filename = f"{base_stem}_v{v}.mkv"
            out_file = output_dir / out_filename
        used_paths.add(out_file.resolve())

        thumb_file = thumb_dir / f"{new_track_id}.jpg"

        start_time = seg["start_time"]
        end_time = seg["end_time"]
        start_sec = timestamp_to_seconds(start_time)
        end_sec = timestamp_to_seconds(end_time)
        dur = seg.get("duration_seconds") or (end_sec - start_sec)

        logger.info(
            "[%s] Losslessly splitting Part %d/%d: S%02dE%02d '%s' [%s -> %s] to %s",
            job_id, idx + 1, len(segments), season_num, ep_num, seg.get("canonical_title"),
            start_time, end_time, out_filename
        )

        # Lossless stream copy cut, stripping or shifting chapters to match the cut segment
        meta_text = _build_segment_ffmetadata(source_chapters, start_sec, end_sec)
        meta_path: Optional[Path] = None
        try:
            if meta_text is not None:
                meta_path = output_dir / f".{new_track_id}.ffmeta"
                meta_path.write_text(meta_text, encoding="utf-8")
                cmd = [
                    ffmpeg_bin, "-y",
                    "-ss", start_time,
                    "-to", end_time,
                    "-i", str(master_path),
                    "-i", str(meta_path),
                    "-map", "0",
                    "-map_chapters", "1",
                    "-c", "copy",
                    str(out_file),
                ]
            else:
                cmd = [
                    ffmpeg_bin, "-y",
                    "-ss", start_time,
                    "-to", end_time,
                    "-i", str(master_path),
                    "-map", "0",
                    "-map_chapters", "-1",
                    "-c", "copy",
                    str(out_file),
                ]

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            _, stderr = await proc.communicate()
            if proc.returncode != 0:
                err_msg = stderr.decode(errors="ignore")
                logger.error("FFmpeg split failed: %s", err_msg)
                raise RuntimeError(f"FFmpeg split failed for {out_filename}: {err_msg}")
        finally:
            if meta_path is not None and meta_path.exists():
                meta_path.unlink()

        # Primary thumbnail (~35% into segment, capped at 3 min, to avoid shared opening themes/title cards)
        thumb_offset = min(180.0, max(1.0, dur * 0.35))
        t_cmd = [
            ffmpeg_bin, "-y",
            "-ss", str(thumb_offset),
            "-i", str(out_file),
            "-vframes", "1",
            "-q:v", "2",
            str(thumb_file)
        ]
        t_proc = await asyncio.create_subprocess_exec(
            *t_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await t_proc.communicate()

        # 20 scrub preview frames for interactive timeline scrubber
        for s_idx in range(20):
            ts = int(dur * (0.05 + 0.90 * s_idx / 19))
            scrub_file = thumb_dir / f"{new_track_id}_{s_idx}.jpg"
            s_cmd = [
                ffmpeg_bin, "-y",
                "-ss", str(ts),
                "-i", str(out_file),
                "-frames:v", "1",
                "-vf", "scale=480:-1",
                "-q:v", "5",
                str(scrub_file)
            ]
            s_proc = await asyncio.create_subprocess_exec(
                *s_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            await s_proc.communicate()

        created_tracks.append({
            "id": new_track_id,
            "job_id": job_id,
            "track_index": idx,
            "duration_seconds": int(round(dur)),
            "raw_filename": out_filename,
            "raw_path": str(out_file),
            "transcode_path": str(out_file),
            "status": "staged",
            "canonical_show": show_name,
            "canonical_season": season_num,
            "canonical_episode": ep_num,
            "canonical_title": seg.get("canonical_title") or f"Episode {ep_num}",
            "second_episode": sec_ep_int,
            "second_title": seg.get("second_title"),
            "media_type": track.get("media_type", "tv"),
            "year": track.get("year"),
            "confidence": 1.0,
            "reasoning": f"Split from marathon track by chapter markers ({seg.get('start_chapter', 1)}-{seg.get('end_chapter', 1)})",
            "thumbnail_path": str(thumb_file) if thumb_file.exists() else None,
        })

    return created_tracks
