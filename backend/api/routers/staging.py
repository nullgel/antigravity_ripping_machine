import asyncio
from collections import Counter
import hashlib
import inspect
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from backend.api.schemas import (
    ApprovalRequest,
    BulkApproveRequest,
    BulkAssignRequest,
    ChapterInfo,
    ConfirmTranscodeProfileRequest,
    DiscardTrackRequest,
    IgnoreTranscodeTrackRequest,
    PlexShowOrderingUpdateRequest,
    ReidentifyRequest,
    RevertAiMatchRequest,
    SeriesTrackerShowRequest,
    SplitSegment,
    SplitTrackRequest,
    SplitTrackResponse,
    TrackChaptersResponse,
    TrackFramesCheckedRequest,
    TrackResponse,
    TrackUpdateRequest,
)
from backend.intelligence.media_analyzer import summarize_probe_metadata
from backend.intelligence.plex_ordering import normalize_show_title
from backend.services.pipeline import cleanup_track_staging_files
from backend.services.reidentifier import revert_tracks_to_ai_match

logger = logging.getLogger("agrm.api.staging")

router = APIRouter(tags=["staging"])

_STREAM_META_CACHE: dict[tuple[str, int, int], dict] = {}
_STREAM_META_CACHE_MAX = 500
_STREAM_PROBE_SEMAPHORE = asyncio.Semaphore(4)
_PREVIEW_CACHE_DIR = Path("/tmp/agrm_previews")
_PREVIEW_MAX_AGE_SECONDS = 1800
_PREVIEW_MAX_FILES = 40


def _api():
    from backend.api import main as api_main
    return api_main


def _resolve_track_video_path(api, track: dict) -> Optional[Path]:
    """Resolves the staged MKV/MP4 path on disk for `track`."""
    for key in ("transcode_path", "raw_path"):
        p_str = track.get(key)
        if p_str:
            cand = Path(p_str)
            if cand.exists():
                return cand
    staging_dir = getattr(getattr(api, "settings", None), "staging_dir", None)
    if staging_dir:
        tid = track.get("id")
        raw_fn = track.get("raw_filename") or ""
        for cand in (
            Path(staging_dir) / "transcoded" / f"{tid}.mkv",
            Path(staging_dir) / "transcoded" / raw_fn if raw_fn else None,
        ):
            if cand is not None and cand.exists():
                return cand
    return None


async def _get_cached_stream_meta(api, video_path: Optional[Path]) -> dict:
    """Probes and caches lightweight stream/chapter metadata keyed by `(path, mtime_ns, size)`."""
    if video_path is None:
        return {}
    try:
        st = video_path.stat()
        cache_key = (str(video_path), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return {}

    cached = _STREAM_META_CACHE.get(cache_key)
    if cached is not None:
        return cached

    analyzer = getattr(api, "media_analyzer", None)
    if analyzer is None or not hasattr(analyzer, "probe"):
        return {}

    try:
        async with _STREAM_PROBE_SEMAPHORE:
            probe_data = await analyzer.probe(video_path)
    except Exception as exc:
        logger.debug("Stream probe failed for %s: %s", video_path, exc)
        return {}

    summary = summarize_probe_metadata(probe_data if isinstance(probe_data, dict) else {})
    if summary:
        if len(_STREAM_META_CACHE) >= _STREAM_META_CACHE_MAX:
            _STREAM_META_CACHE.pop(next(iter(_STREAM_META_CACHE)))
        _STREAM_META_CACHE[cache_key] = summary
    return summary


def _prune_preview_cache(cache_dir: Path) -> None:
    """Keeps `/tmp/agrm_previews` bounded by age and file count."""
    try:
        if not cache_dir.is_dir():
            return
        now = time.time()
        entries: list[tuple[float, Path]] = []
        for p in cache_dir.iterdir():
            if not p.is_file() or p.suffix.lower() != ".mp4":
                continue
            try:
                mtime = p.stat().st_mtime
                if (now - mtime) > _PREVIEW_MAX_AGE_SECONDS:
                    p.unlink(missing_ok=True)
                else:
                    entries.append((mtime, p))
            except OSError:
                pass
        if len(entries) > _PREVIEW_MAX_FILES:
            entries.sort(key=lambda item: item[0])
            for _mtime, old_p in entries[: len(entries) - _PREVIEW_MAX_FILES]:
                old_p.unlink(missing_ok=True)
    except Exception:
        pass


@router.get("/api/transcoding", response_model=list[TrackResponse])
async def get_transcode_queue():
    """Returns tracks that are currently in the transcoding queue (ripped or transcoding)."""
    api = _api()
    tracks = await api.job_store.get_transcoding_tracks()
    from backend.core.quality_profiles import PROFILES, resolve_quality_profile
    resp = []
    for t in tracks:
        t_copy = dict(t)
        disc_label = t.get("disc_label")
        disc_type = t.get("disc_type")
        dev_override = api.drive_manager.get_profile_override(t.get("optical_device")) if t.get("optical_device") else None
        show_hint, _, _ = api.metadata_fetcher.clean_disc_title(disc_label) if disc_label else ("", "", "")
        existing_prof = t.get("active_profile")
        if existing_prof and existing_prof in PROFILES:
            prof = PROFILES[existing_prof]
        elif disc_label:
            cached_anim = api.get_cached_is_animated(show_hint, disc_label)
            prof = resolve_quality_profile(
                requested_profile=dev_override or getattr(api.settings, "quality_profile", "auto"),
                disc_type=disc_type,
                series_name=show_hint,
                disc_label=disc_label,
                is_animated_hint=cached_anim,
            )
        else:
            prof = None
        t_copy["active_profile"] = prof.id if prof else None
        t_copy["profile_name"] = prof.name if prof else None
        t_copy["encoder_type"] = prof.encoder_type if prof else None
        resp.append(TrackResponse(**t_copy))
    return resp


@router.post("/api/transcoding/ignore")
async def ignore_transcode_track(req: IgnoreTranscodeTrackRequest):
    """Manually ignores a track in the transcoding queue, cancelling any live encode and cleaning staging files."""
    api = _api()

    controller = None
    if req.job_id and req.job_id in api.active_transcode_controllers:
        controller = api.active_transcode_controllers.get(req.job_id)
    if controller is None:
        for cand in list(api.active_transcode_controllers.values()):
            if req.track_id in cand.get("track_ids", ()):
                controller = cand
                break

    if controller is not None:
        try:
            return await controller["ignore_track"](req.track_id, reason=req.reason)
        except ValueError as err:
            raise HTTPException(status_code=409, detail=str(err))
        except KeyError:
            pass

    track = await api.job_store.get_track(req.track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    if track.get("status") == "exported":
        raise HTTPException(status_code=409, detail="Track has already been exported to library")
    if track.get("status") == "ignored":
        return {"status": "already_ignored", "track_id": req.track_id, "job_id": track.get("job_id")}

    raw_path = track.get("raw_path")
    if raw_path:
        await api.transcoder.cancel(Path(raw_path))

    preserved_title = track.get("canonical_title") or "Manually Ignored (Skipped)"
    await api.job_store.update_track(
        req.track_id,
        status="ignored",
        canonical_title=preserved_title,
        reasoning=req.reason or "Manually ignored from Transcoding Queue",
        ai_match_snapshot=None,
    )
    cleanup_track_staging_files(
        staging_dir=api.settings.staging_dir,
        track_id=req.track_id,
        job_id=track.get("job_id"),
        raw_filename=track.get("raw_filename"),
        extra_paths=[
            track.get("raw_path"),
            track.get("transcode_path"),
            track.get("thumbnail_path"),
        ],
    )

    label = track.get("raw_filename") or req.track_id
    await api.emit_log(
        f"⏭️ Manually ignored track {req.track_id} ('{label}') from Transcoding Queue.",
        "warning",
    )
    await api.broadcast_ws(
        "transcode_queue_update",
        [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
    )
    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    return {
        "status": "ignored",
        "track_id": req.track_id,
        "job_id": track.get("job_id"),
    }


@router.post("/api/transcoding/confirm-profile")
async def confirm_transcode_profile(req: ConfirmTranscodeProfileRequest):
    """Confirms a quality profile for a paused `awaiting_profile` job and starts transcoding."""
    api = _api()
    from backend.core.quality_profiles import PROFILES
    from backend.core.tasks import spawn
    from backend.services.pipeline import process_ripped_tracks

    if req.profile_id not in PROFILES:
        raise HTTPException(status_code=400, detail=f"Unknown quality profile '{req.profile_id}'")

    chosen_prof = PROFILES[req.profile_id]
    pending = getattr(api, "pending_profile_confirmations", {}).get(req.job_id)
    if pending is not None:
        pending["profile_id"] = req.profile_id
        pending["event"].set()
        await api.emit_log(
            f"Confirmed Quality Profile '{chosen_prof.name}' for '{pending.get('disc_label') or req.job_id}'. Starting transcode...",
            "ai",
        )
        return {
            "status": "confirmed",
            "job_id": req.job_id,
            "profile_id": req.profile_id,
            "profile_name": chosen_prof.name,
        }

    job = await api.job_store.get_job(req.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") != "awaiting_profile":
        raise HTTPException(
            status_code=409,
            detail=f"Job is in '{job.get('status')}' state and not awaiting profile confirmation",
        )

    raw_base = api.settings.staging_dir / "raw"
    raw_dir = None
    if raw_base.exists():
        matches = sorted(p for p in raw_base.iterdir() if p.is_dir() and p.name.startswith(f"{req.job_id}_"))
        if matches:
            raw_dir = matches[0]
    if raw_dir is None:
        raise HTTPException(status_code=404, detail="Raw staging folder for paused job no longer exists")

    await api.job_store.update_job(req.job_id, status="transcoding", active_profile=req.profile_id)
    saved_fp = api.drive_manager.get_fingerprint_for_job(req.job_id)
    spawn(
        process_ripped_tracks(
            req.job_id,
            job.get("disc_label") or raw_dir.name.split("_", 1)[-1],
            job.get("disc_type") or "BD",
            raw_dir,
            job.get("optical_device") or "SSD Staging",
            disc_fingerprint=saved_fp,
            forced_profile_id=req.profile_id,
        ),
        name=f"process_tracks:{req.job_id}",
    )
    await api.emit_log(
        f"Confirmed Quality Profile '{chosen_prof.name}' for '{job.get('disc_label') or req.job_id}'. Resuming transcode...",
        "ai",
    )
    return {
        "status": "confirmed",
        "job_id": req.job_id,
        "profile_id": req.profile_id,
        "profile_name": chosen_prof.name,
    }


_PLAYBACK_ANOMALY_CACHE: dict[tuple[str, int, int], list[dict]] = {}
_PLAYBACK_ANOMALY_CACHE_MAX = 256


def _format_anomalies_summary(anomalies: list[dict]) -> Optional[str]:
    if not anomalies:
        return None
    first = anomalies[0]
    label = first.get("timestamp_label") or "0:00"
    detail = first.get("detail") or ""
    text = f"{label} ({detail})" if detail else label
    if len(anomalies) > 1:
        text += f" +{len(anomalies) - 1} more"
    return text


async def _get_track_playback_anomalies(
    api,
    track: dict,
    video_path: Optional[Path],
    force_scan: bool = False,
) -> tuple[bool, list[dict]]:
    """Returns (anomalies_scanned, merged_anomalies) using cache for staging list speed."""
    from backend.intelligence.media_analyzer import MediaAnalyzer, merge_playback_anomalies

    raw_issues = track.get("salvage_issues_json")
    read_error_spots: list[dict] = []
    if raw_issues:
        try:
            parsed = json.loads(raw_issues) if isinstance(raw_issues, str) else raw_issues
            if isinstance(parsed, list):
                read_error_spots = [x for x in parsed if isinstance(x, dict)]
        except Exception:
            read_error_spots = []

    stat_key = None
    path_exists = False
    if video_path is not None:
        try:
            st = video_path.stat()
            path_exists = True
            stat_key = (str(video_path), st.st_mtime_ns, st.st_size)
        except OSError:
            path_exists = False

    is_salvaged = bool(track.get("is_salvaged"))
    has_cached = stat_key is not None and stat_key in _PLAYBACK_ANOMALY_CACHE
    should_scan = bool(path_exists and (is_salvaged or force_scan or has_cached))

    pts_spots: list[dict] = []
    if should_scan and video_path is not None:
        if has_cached and stat_key is not None:
            pts_spots = _PLAYBACK_ANOMALY_CACHE[stat_key]
        else:
            analyzer = getattr(api, "media_analyzer", None)
            detect_fn = getattr(analyzer, "detect_playback_anomalies", None)
            if detect_fn is None:
                detect_fn = MediaAnalyzer().detect_playback_anomalies
            pts_spots = await detect_fn(video_path)
            if stat_key is not None:
                if len(_PLAYBACK_ANOMALY_CACHE) >= _PLAYBACK_ANOMALY_CACHE_MAX:
                    _PLAYBACK_ANOMALY_CACHE.pop(next(iter(_PLAYBACK_ANOMALY_CACHE)), None)
                _PLAYBACK_ANOMALY_CACHE[stat_key] = pts_spots

    merged = merge_playback_anomalies(pts_spots, read_error_spots)
    return should_scan, merged


@router.get("/api/staging", response_model=list[TrackResponse])
async def get_staging_queue():
    api = _api()
    tracks = await api.job_store.get_staged_tracks()
    thumbs_dir = api.settings.staging_dir / "thumbnails"

    async def _enrich_track(t: dict) -> TrackResponse:
        t_copy = dict(t)
        tid = t.get("id")
        scrub_thumbs = [
            f"/thumbnails/{tid}_{i}.jpg"
            for i in range(20)
            if (thumbs_dir / f"{tid}_{i}.jpg").exists()
        ]
        t_copy["thumbnails"] = scrub_thumbs if scrub_thumbs else None
        video_path = _resolve_track_video_path(api, t_copy)
        meta = await _get_cached_stream_meta(api, video_path)
        for field in (
            "chapter_count",
            "audio_summary",
            "audio_channels",
            "audio_track_count",
            "subtitle_count",
            "video_resolution",
        ):
            if field in meta and meta[field] is not None:
                t_copy[field] = meta[field]
        scanned, anomalies = await _get_track_playback_anomalies(api, t_copy, video_path, force_scan=False)
        t_copy["anomalies_scanned"] = scanned
        t_copy["playback_anomalies_count"] = len(anomalies)
        t_copy["first_anomaly_seek_sec"] = anomalies[0].get("seek_sec") if anomalies else None
        t_copy["playback_anomalies_summary"] = _format_anomalies_summary(anomalies)
        return TrackResponse(**t_copy)

    return list(await asyncio.gather(*(_enrich_track(t) for t in tracks)))


@router.post("/api/staging/{track_id}/frames-checked")
async def set_track_frames_checked(track_id: str, req: TrackFramesCheckedRequest):
    """Marks or clears a track's manual frame-check verification status."""
    api = _api()
    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    checked = bool(req.checked)
    await api.job_store.update_track(track_id, frames_checked=1 if checked else 0)
    enriched = await get_staging_queue()
    await api.broadcast_ws("staging_update", [t.model_dump() for t in enriched])
    return {"status": "ok", "track_id": track_id, "frames_checked": checked}


@router.get("/api/staging/{track_id}/media-info")
async def get_track_media_info(track_id: str, scan_anomalies: bool = False):
    """Returns detailed video, audio, subtitle streams and chapters for preview inspection."""
    api = _api()
    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    video_path = _resolve_track_video_path(api, track)
    if not video_path or not video_path.exists():
        raise HTTPException(status_code=404, detail=f"Source media file not found on disk for track {track_id}")

    from backend.core.chapter_splitter import extract_chapters

    meta = await _get_cached_stream_meta(api, video_path)
    chapters = await extract_chapters(video_path)
    file_size_bytes = None
    try:
        file_size_bytes = video_path.stat().st_size
    except OSError:
        pass

    is_salvaged = bool(track.get("is_salvaged"))
    should_scan, merged_anomalies = await _get_track_playback_anomalies(
        api, track, video_path, force_scan=scan_anomalies
    )

    return {
        "track_id": track_id,
        "job_id": track.get("job_id"),
        "raw_filename": track.get("raw_filename"),
        "canonical_show": track.get("canonical_show"),
        "canonical_title": track.get("canonical_title"),
        "duration_seconds": int(track.get("duration_seconds") or 0),
        "file_size_bytes": file_size_bytes,
        "source_file": track.get("source_file"),
        "video_resolution": meta.get("video_resolution"),
        "video_codec": meta.get("video_codec"),
        "chapter_count": len(chapters) if chapters else meta.get("chapter_count", 0),
        "chapters": chapters,
        "audio_streams": meta.get("audio_streams") or [],
        "subtitle_streams": meta.get("subtitle_streams") or [],
        "audio_summary": meta.get("audio_summary"),
        "audio_channels": meta.get("audio_channels"),
        "subtitle_count": meta.get("subtitle_count") or 0,
        "is_salvaged": is_salvaged,
        "frames_checked": bool(track.get("frames_checked")),
        "anomalies_scanned": should_scan,
        "playback_anomalies": merged_anomalies,
    }


@router.get("/api/staging/{track_id}/preview")
async def get_track_preview_clip(
    track_id: str,
    start: float = 0.0,
    duration: int = 25,
    audio_index: int = 0,
):
    """Transcodes/caches a fast browser-compatible 480p H.264+AAC MP4 preview snippet."""
    api = _api()
    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    video_path = _resolve_track_video_path(api, track)
    if not video_path or not video_path.exists():
        raise HTTPException(status_code=404, detail=f"Source media file not found on disk for track {track_id}")

    eff_dur = max(5, min(int(duration), 45))
    eff_audio = max(0, int(audio_index))
    eff_start = max(0.0, float(start))
    track_dur = int(track.get("duration_seconds") or 0)
    if track_dur > 5:
        eff_start = min(eff_start, float(max(0, track_dur - 5)))

    try:
        st = video_path.stat()
        mtime_ns, fsize = int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        mtime_ns, fsize = 0, 0

    _PREVIEW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _prune_preview_cache(_PREVIEW_CACHE_DIR)

    key_raw = f"{track_id}|{mtime_ns}|{fsize}|{int(eff_start)}|{eff_dur}|{eff_audio}"
    digest = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:20]
    cache_file = _PREVIEW_CACHE_DIR / f"{track_id}_{digest}.mp4"

    if not cache_file.exists() or cache_file.stat().st_size == 0:
        tmp_mp4 = _PREVIEW_CACHE_DIR / f"{track_id}_{digest}.{os.getpid()}.tmp.mp4"
        ffmpeg_bin = getattr(getattr(api, "media_analyzer", None), "ffmpeg_bin", None) or "ffmpeg"
        cmd = [
            ffmpeg_bin,
            "-y",
            "-ss", f"{eff_start:.2f}",
            "-i", str(video_path),
            "-t", str(eff_dur),
            "-map", "0:v:0",
            "-map", f"0:a:{eff_audio}?",
            "-vf", "scale=-2:480",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "26",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-ac", "2",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(tmp_mp4),
        ]
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=35.0)
            if proc.returncode != 0 or not tmp_mp4.exists() or tmp_mp4.stat().st_size == 0:
                err_tail = (stderr or b"").decode("utf-8", errors="ignore")[-400:].strip()
                tmp_mp4.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to generate preview clip: {err_tail or f'ffmpeg exit {proc.returncode}'}",
                )
            os.replace(tmp_mp4, cache_file)
        except asyncio.TimeoutError:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            tmp_mp4.unlink(missing_ok=True)
            raise HTTPException(status_code=504, detail="Preview clip generation timed out")
        except HTTPException:
            raise
        except Exception as exc:
            tmp_mp4.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Preview generation error: {exc}")

    return FileResponse(
        path=str(cache_file),
        media_type="video/mp4",
        filename=f"preview_{track_id}.mp4",
    )


@router.get("/api/staging/{track_id}/thumbnails")
async def get_track_thumbnails(track_id: str):
    """
    Returns the list of 20 scrub preview thumbnails for a track.
    If they do not already exist on disk, extracts them on demand from the staged/transcoded video.
    """
    api = _api()
    thumbs_dir = api.settings.staging_dir / "thumbnails"
    scrub_thumbs = [
        f"/thumbnails/{track_id}_{i}.jpg"
        for i in range(20)
        if (thumbs_dir / f"{track_id}_{i}.jpg").exists()
    ]
    if len(scrub_thumbs) >= 16:
        return {"track_id": track_id, "thumbnails": scrub_thumbs}

    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    video_path = None
    for k in ["transcode_path", "raw_path"]:
        p_str = track.get(k)
        if p_str and Path(p_str).exists():
            video_path = Path(p_str)
            break

    if not video_path:
        for cand in [
            api.settings.staging_dir / "transcoded" / f"{track_id}.mkv",
            api.settings.staging_dir / "transcoded" / f"{track.get('raw_filename', '')}",
        ]:
            if cand.exists():
                video_path = cand
                break

    if not video_path or not video_path.exists():
        return {"track_id": track_id, "thumbnails": scrub_thumbs}

    dur = track.get("duration_seconds")
    new_thumbs = await api.media_analyzer.extract_scrub_thumbnails(
        video_path=video_path,
        output_dir=thumbs_dir,
        track_id=track_id,
        duration_sec=dur,
        count=20,
    )
    return {"track_id": track_id, "thumbnails": new_thumbs}


@router.get("/api/tracks/{track_id}/chapters", response_model=TrackChaptersResponse)
@router.get("/api/staging/{track_id}/chapters", response_model=TrackChaptersResponse)
async def get_track_chapters(track_id: str):
    """
    Returns embedded chapter markers and smart preliminary split suggestions for a staged/transcoded track.
    """
    api = _api()
    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    job = await api.job_store.get_job(track["job_id"])
    disc_label = job.get("disc_label") if job else None

    video_path = None
    for k in ["transcode_path", "raw_path"]:
        p_str = track.get(k)
        if p_str and Path(p_str).exists():
            video_path = Path(p_str)
            break

    if not video_path:
        for cand in [
            api.settings.staging_dir / "transcoded" / f"{track_id}.mkv",
            api.settings.staging_dir / "transcoded" / f"{track.get('raw_filename', '')}",
        ]:
            if cand.exists():
                video_path = cand
                break

    if not video_path or not video_path.exists():
        raise HTTPException(status_code=404, detail=f"Source media file not found on disk for track {track_id}")

    from backend.core.chapter_splitter import (
        extract_chapters,
        format_duration_display,
        generate_preliminary_splits,
    )

    chapters = await extract_chapters(video_path)
    boxset_reg = getattr(api.metadata_fetcher, "boxset_registry", None)
    splits, is_boxset = generate_preliminary_splits(
        track=track,
        chapters=chapters,
        disc_label=disc_label,
        boxset_registry=boxset_reg,
    )

    dur_sec = track.get("duration_seconds") or (chapters[-1]["end_seconds"] if chapters else 0)

    return TrackChaptersResponse(
        track_id=track_id,
        job_id=track["job_id"],
        disc_label=disc_label,
        canonical_show=track.get("canonical_show"),
        canonical_season=track.get("canonical_season"),
        canonical_episode=track.get("canonical_episode"),
        canonical_title=track.get("canonical_title"),
        duration_seconds=int(dur_sec),
        duration_display=format_duration_display(dur_sec),
        total_chapters=len(chapters),
        chapters=[ChapterInfo(**c) for c in chapters],
        preliminary_splits=[SplitSegment(**s) for s in splits],
        is_boxset_matched=is_boxset,
    )


@router.post("/api/tracks/{track_id}/split", response_model=SplitTrackResponse)
@router.post("/api/staging/{track_id}/split", response_model=SplitTrackResponse)
async def split_track_endpoint(track_id: str, req: SplitTrackRequest):
    """
    Losslessly splits a staged marathon track on chapter markers into discrete episodes.
    Generates preview thumbnails, registers new tracks in staging, and archives original track.
    """
    api = _api()
    if not req.segments:
        raise HTTPException(status_code=400, detail="Must provide at least one split segment.")

    track = await api.job_store.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    video_path = None
    for k in ["transcode_path", "raw_path"]:
        p_str = track.get(k)
        if p_str and Path(p_str).exists():
            video_path = Path(p_str)
            break

    if not video_path:
        for cand in [
            api.settings.staging_dir / "transcoded" / f"{track_id}.mkv",
            api.settings.staging_dir / "transcoded" / f"{track.get('raw_filename', '')}",
        ]:
            if cand.exists():
                video_path = cand
                break

    if not video_path or not video_path.exists():
        raise HTTPException(status_code=404, detail=f"Source media file not found on disk for track {track_id}")

    from backend.core.chapter_splitter import execute_split

    output_dir = video_path.parent
    thumb_dir = api.settings.staging_dir / "thumbnails"

    try:
        created_tracks = await execute_split(
            master_path=video_path,
            segments=[s.model_dump() for s in req.segments],
            output_dir=output_dir,
            thumb_dir=thumb_dir,
            job_id=track["job_id"],
            track=track,
        )
    except Exception as e:
        logger.error("Failed to execute chapter split for track %s: %s", track_id, e)
        raise HTTPException(status_code=500, detail=f"Chapter split execution failed: {str(e)}")

    await api.job_store.split_track(track_id, created_tracks)
    await api.emit_log(
        f"Successfully split '{track.get('canonical_title') or track_id}' into {len(created_tracks)} episodes.",
        "ai",
    )
    await api.broadcast_ws("staging_update", await api.job_store.get_staged_tracks())
    await api.broadcast_ws("tracks_updated", {"job_id": track["job_id"]})

    return SplitTrackResponse(
        status="ok",
        original_track_id=track_id,
        split_count=len(created_tracks),
        created_tracks=created_tracks,
    )


@router.get("/api/shows/episodes")
async def get_show_episodes(show: str, season: Optional[int] = None):
    """Returns canonical episode list for a show and season from TVMaze."""
    episodes = await _api().metadata_fetcher.get_canonical_episodes(show, season)
    return episodes


from backend.intelligence.disc_release_lookup import (
    apply_manual_override as _apply_disc_release_override,
    compute_effective_unreleased_seasons as _compute_effective_unreleased_seasons,
    is_disc_release_record_fresh as _is_disc_release_record_fresh,
    load_disc_release_record as _load_disc_release_record,
    lookup_disc_release_availability as _lookup_disc_release_availability,
    merge_auto_lookup_result as _merge_auto_lookup_result,
    save_disc_release_record as _save_disc_release_record,
)
from backend.intelligence.library_scanner import (
    norm_series_key as _norm_series_key,
    scan_library_episodes_for_show as _scan_library_episodes_for_show,
)

_IGNORED_SERIES_KEYS = {"unknown", "unknownshow", "disc", "dvd", "bluray"}
_disc_release_inflight: set[str] = set()


class DiscReleaseOverrideRequest(BaseModel):
    show_title: str
    season: Optional[int] = None
    on_disc: Optional[bool] = None
    reset: bool = False


class DiscReleaseRefreshRequest(BaseModel):
    show_title: str
    year: Optional[int] = None
    seasons: Optional[list[int]] = None


def _has_gemini_client(gemini_matcher) -> bool:
    if not gemini_matcher:
        return False
    return (
        getattr(gemini_matcher, "client", None) is not None
        or (hasattr(gemini_matcher, "legacy_model") and gemini_matcher.legacy_model is not None)
    )


def _trigger_disc_release_lookup_bg(
    api,
    canonical_title: str,
    year: Optional[int],
    season_numbers: list[int],
) -> bool:
    """Starts a one-shot background Wikipedia+Gemini disc-release lookup if not already running."""
    norm_key = _norm_series_key(canonical_title)
    if not norm_key or not season_numbers:
        return False
    if not _has_gemini_client(getattr(api, "gemini_matcher", None)):
        return False
    if norm_key in _disc_release_inflight:
        return True

    _disc_release_inflight.add(norm_key)

    async def _runner() -> None:
        try:
            auto_result = await _lookup_disc_release_availability(
                api.metadata_fetcher,
                api.gemini_matcher,
                canonical_title,
                year,
                season_numbers,
            )
            if auto_result:
                existing = await _load_disc_release_record(api.job_store, canonical_title)
                merged = _merge_auto_lookup_result(existing, canonical_title, auto_result)
                await _save_disc_release_record(api.job_store, canonical_title, merged)
        except Exception as err:
            logger.warning("Background disc-release lookup failed for '%s': %s", canonical_title, err)
        finally:
            _disc_release_inflight.discard(norm_key)

    try:
        asyncio.create_task(_runner())
        return True
    except RuntimeError:
        _disc_release_inflight.discard(norm_key)
        return False


def _build_series_progress_summary(
    canonical_title: str,
    show_info: dict,
    group_tracks: list[dict],
    library_eps: set[tuple[int, int]],
    disc_release_record: Optional[dict] = None,
    disc_release_checking: bool = False,
) -> dict:
    """Computes season-by-season staged/library/missing/duplicate episode breakdown."""
    staged_counts: Counter[tuple[int, int]] = Counter()
    disc_labels_by_ep: dict[tuple[int, int], set[str]] = {}
    track_ids_by_ep: dict[tuple[int, int], list[str]] = {}
    dropped_by_ep: set[tuple[int, int]] = set()
    anomaly_summary_by_ep: dict[tuple[int, int], str] = {}
    distinct_discs = {
        t.get("job_id") or t.get("disc_label") or t.get("id")
        for t in group_tracks
    }

    for t in group_tracks:
        s_num = t.get("canonical_season") or 1
        ep_nums = list(dict.fromkeys(
            e for e in (t.get("canonical_episode"), t.get("second_episode")) if e is not None
        ))
        label = (t.get("disc_label") or "").strip()
        tid = t.get("id")
        has_drops = bool(t.get("has_dropped_frames"))
        anom_sum = t.get("anomaly_summary")
        for e_num in ep_nums:
            key = (s_num, e_num)
            staged_counts[key] += 1
            if label:
                disc_labels_by_ep.setdefault(key, set()).add(label)
            if tid:
                ids_list = track_ids_by_ep.setdefault(key, [])
                if tid not in ids_list:
                    ids_list.append(str(tid))
            if has_drops:
                dropped_by_ep.add(key)
                if anom_sum and key not in anomaly_summary_by_ep:
                    anomaly_summary_by_ep[key] = str(anom_sum)

    by_season: dict[int, list[dict]] = {}
    for ep in show_info.get("episodes", []):
        s_num = ep.get("season")
        e_num = ep.get("episode")
        if s_num is None or e_num is None or s_num < 1:
            continue
        by_season.setdefault(s_num, []).append(ep)

    raw_seasons: list[dict] = []
    covered_seasons: set[int] = set()

    for s_num in sorted(by_season):
        s_eps = sorted(by_season[s_num], key=lambda item: item["episode"])
        ep_entries = []
        s_covered = s_staged = s_lib = s_lib_only = s_missing = s_dup = s_dropped = 0

        for ep in s_eps:
            e_num = ep["episode"]
            copies = staged_counts.get((s_num, e_num), 0)
            in_lib = (s_num, e_num) in library_eps
            has_drops = copies >= 1 and (s_num, e_num) in dropped_by_ep

            if has_drops:
                s_dropped += 1

            if copies >= 2:
                status = "duplicate"
                s_dup += 1
            elif copies == 1 and has_drops:
                status = "dropped_frames"
            elif copies == 1 and in_lib:
                status = "staged_and_library"
            elif copies == 1:
                status = "staged"
            elif in_lib:
                status = "library"
            else:
                status = "missing"
                s_missing += 1

            if copies >= 1:
                s_staged += 1
            if in_lib:
                s_lib += 1
                if copies == 0:
                    s_lib_only += 1
            if copies >= 1 or in_lib:
                s_covered += 1

            ep_entries.append({
                "season": s_num,
                "episode": e_num,
                "title": ep.get("title") or f"Episode {e_num}",
                "status": status,
                "staged_copies": copies,
                "in_library": in_lib,
                "disc_labels": sorted(disc_labels_by_ep.get((s_num, e_num), set())),
                "has_dropped_frames": has_drops,
                "anomaly_summary": anomaly_summary_by_ep.get((s_num, e_num)) if has_drops else None,
                "staged_track_ids": track_ids_by_ep.get((s_num, e_num), []),
            })

        if s_covered > 0:
            covered_seasons.add(s_num)

        raw_seasons.append({
            "season": s_num,
            "total_episodes": len(s_eps),
            "covered_episodes": s_covered,
            "staged_episodes": s_staged,
            "library_episodes": s_lib,
            "library_only_episodes": s_lib_only,
            "missing_episodes": s_missing,
            "duplicate_episodes": s_dup,
            "dropped_frame_episodes": s_dropped,
            "episodes": ep_entries,
        })

    all_season_nums = [s["season"] for s in raw_seasons]
    excluded_seasons = _compute_effective_unreleased_seasons(
        disc_release_record,
        all_season_nums,
        covered_seasons,
    )
    manual_excluded = set((disc_release_record or {}).get("manual_excluded_seasons") or [])
    manual_included = set((disc_release_record or {}).get("manual_included_seasons") or [])

    seasons_out = []
    on_disc_seasons = 0
    total_eps = 0
    covered_eps = 0
    staged_eps = 0
    library_eps_count = 0
    library_only_eps = 0
    missing_eps = 0
    dup_eps = 0
    dropped_eps = 0
    unreleased_seasons = 0
    unreleased_eps = 0

    for s_obj in raw_seasons:
        s_num = s_obj["season"]
        on_disc = s_num not in excluded_seasons
        if s_num in manual_excluded:
            disc_status_source = "manual_excluded"
        elif s_num in manual_included:
            disc_status_source = "manual_included"
        elif not on_disc:
            disc_status_source = "auto_unreleased"
        else:
            disc_status_source = "released"

        s_obj["on_disc"] = on_disc
        s_obj["disc_status_source"] = disc_status_source
        seasons_out.append(s_obj)

        if on_disc:
            on_disc_seasons += 1
            total_eps += s_obj["total_episodes"]
            covered_eps += s_obj["covered_episodes"]
            staged_eps += s_obj["staged_episodes"]
            library_eps_count += s_obj["library_episodes"]
            library_only_eps += s_obj["library_only_episodes"]
            missing_eps += s_obj["missing_episodes"]
            dup_eps += s_obj["duplicate_episodes"]
            dropped_eps += s_obj["dropped_frame_episodes"]
        else:
            unreleased_seasons += 1
            unreleased_eps += s_obj["total_episodes"]

    checked_at = (disc_release_record or {}).get("auto_checked_at")
    if disc_release_checking:
        dr_status = "checking"
    elif checked_at:
        dr_status = "checked"
    else:
        dr_status = "unchecked"

    return {
        "show_title": canonical_title,
        "year": show_info.get("year"),
        "disc_count": len(distinct_discs),
        "total_seasons": on_disc_seasons,
        "total_broadcast_seasons": len(seasons_out),
        "unreleased_seasons": unreleased_seasons,
        "unreleased_episodes": unreleased_eps,
        "total_episodes": total_eps,
        "covered_episodes": covered_eps,
        "staged_episodes": staged_eps,
        "library_episodes": library_eps_count,
        "library_only_episodes": library_only_eps,
        "missing_episodes": missing_eps,
        "duplicate_episodes": dup_eps,
        "dropped_frame_episodes": dropped_eps,
        "disc_release": {
            "status": dr_status,
            "source": (disc_release_record or {}).get("auto_source") or None,
            "confidence": (disc_release_record or {}).get("auto_confidence"),
            "notes": (disc_release_record or {}).get("auto_notes") or None,
            "checked_at": checked_at,
            "has_manual_overrides": bool(manual_excluded or manual_included),
        },
        "seasons": seasons_out,
    }


_PINNED_TRACKER_STATE_KEY = "series_progress_pinned_shows"


async def _load_pinned_tracker_shows(job_store) -> list[dict]:
    """Loads persisted pinned TV shows for the Series Progress tracker."""
    if job_store is None or not hasattr(job_store, "get_system_state"):
        return []
    raw = await job_store.get_system_state(_PINNED_TRACKER_STATE_KEY)
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        result = []
        seen = set()
        for item in parsed:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            key = _norm_series_key(item.get("key") or title)
            if not title or len(key) < 3 or key in _IGNORED_SERIES_KEYS or key in seen:
                continue
            seen.add(key)
            year_val = item.get("year")
            try:
                year_int = int(year_val) if year_val is not None and str(year_val).strip() else None
            except (TypeError, ValueError):
                year_int = None
            result.append({"key": key, "title": title, "year": year_int})
        return result
    except Exception:
        return []


async def _save_pinned_tracker_shows(job_store, items: list[dict]) -> None:
    """Persists the pinned TV shows list for the Series Progress tracker."""
    if job_store is None or not hasattr(job_store, "set_system_state"):
        return
    await job_store.set_system_state(_PINNED_TRACKER_STATE_KEY, json.dumps(items))


async def _ensure_pinned_tracker_shows(
    job_store,
    shows: list[tuple[str, Optional[int]]],
) -> list[dict]:
    """Idempotently adds non-empty, non-ignored TV shows to the pinned tracker list."""
    items = await _load_pinned_tracker_shows(job_store)
    by_key = {item["key"]: item for item in items}
    changed = False
    for raw_title, raw_year in shows:
        title = str(raw_title or "").strip()
        key = _norm_series_key(title)
        if not title or len(key) < 3 or key in _IGNORED_SERIES_KEYS:
            continue
        try:
            year_int = int(raw_year) if raw_year is not None and str(raw_year).strip() else None
        except (TypeError, ValueError):
            year_int = None
        if key not in by_key:
            entry = {"key": key, "title": title, "year": year_int}
            items.append(entry)
            by_key[key] = entry
            changed = True
        elif by_key[key].get("year") is None and year_int is not None:
            by_key[key]["year"] = year_int
            changed = True
    if changed:
        await _save_pinned_tracker_shows(job_store, items)
    return items


def _scan_library_tv_show_folders(media_dir: Path) -> list[dict]:
    """Scans Plex TV directories on disk and returns show titles with optional premiere year."""
    results: list[dict] = []
    seen: set[str] = set()
    for subdir in ("Television", "TV Shows"):
        tv_dir = media_dir / subdir
        if not tv_dir.is_dir():
            continue
        try:
            for entry in sorted(tv_dir.iterdir()):
                if not entry.is_dir():
                    continue
                raw_name = entry.name.strip()
                m = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", raw_name)
                if m:
                    clean_title = m.group(1).strip()
                    year_val: Optional[int] = int(m.group(2))
                else:
                    clean_title = raw_name
                    year_val = None
                key = _norm_series_key(clean_title)
                if not clean_title or len(key) < 3 or key in seen:
                    continue
                seen.add(key)
                results.append({"title": clean_title, "year": year_val})
        except OSError as exc:
            logger.debug("Error scanning %s for TV shows: %s", tv_dir, exc)
    return results


@router.get("/api/staging/series-progress")
async def get_staging_series_progress():
    """Compares staged + exported TV episodes (and pinned shows) against canonical catalogs."""
    api = _api()
    staged_tracks = await api.job_store.get_staged_tracks()

    qualifying_tv_tracks: list[tuple[str, dict]] = []
    for t in staged_tracks:
        if (t.get("media_type") or "tv").lower() == "movie":
            continue
        if (t.get("job_status") or "").lower() == "transcoding" and not t.get("ai_matched"):
            continue
        show_name = (t.get("canonical_show") or "").strip()
        key = _norm_series_key(show_name)
        if len(key) < 3 or key in _IGNORED_SERIES_KEYS:
            continue
        qualifying_tv_tracks.append((key, dict(t)))

    async def _attach_anomaly_flag(entry: tuple[str, dict]) -> tuple[str, dict]:
        key, t_copy = entry
        video_path = _resolve_track_video_path(api, t_copy)
        _scanned, anomalies = await _get_track_playback_anomalies(api, t_copy, video_path, force_scan=False)
        has_drops = bool(anomalies) and not bool(t_copy.get("frames_checked"))
        t_copy["has_dropped_frames"] = has_drops
        t_copy["anomaly_summary"] = _format_anomalies_summary(anomalies) if has_drops else None
        return key, t_copy

    enriched_tv = await asyncio.gather(*(_attach_anomaly_flag(item) for item in qualifying_tv_tracks))
    tv_groups: dict[str, list[dict]] = {}
    for key, t_copy in enriched_tv:
        tv_groups.setdefault(key, []).append(t_copy)

    pinned_shows = await _load_pinned_tracker_shows(api.job_store)

    if not tv_groups and not pinned_shows:
        return []

    exported_by_key: dict[str, set[tuple[int, int]]] = {}
    async with api.job_store.get_connection() as db:
        async with db.execute(
            """
            SELECT canonical_show, canonical_season, canonical_episode, second_episode
            FROM tracks
            WHERE status = 'exported'
              AND COALESCE(LOWER(media_type), 'tv') != 'movie'
              AND canonical_episode IS NOT NULL
            """
        ) as cursor:
            rows = await cursor.fetchall()
            for row in rows:
                s_key = _norm_series_key(row["canonical_show"] or "")
                if not s_key:
                    continue
                season = row["canonical_season"] or 1
                ep_set = exported_by_key.setdefault(s_key, set())
                ep_set.add((season, row["canonical_episode"]))
                if row["second_episode"] is not None:
                    ep_set.add((season, row["second_episode"]))

    worklist: list[tuple[str, str, list[dict]]] = []
    for group_key, group_tracks in tv_groups.items():
        name_counts = Counter(
            (t.get("canonical_show") or "").strip()
            for t in group_tracks
            if (t.get("canonical_show") or "").strip()
        )
        query_name = name_counts.most_common(1)[0][0]
        worklist.append((group_key, query_name, group_tracks))

    for pinned in pinned_shows:
        if pinned["key"] not in tv_groups:
            worklist.append((pinned["key"], pinned["title"], []))

    summaries_by_key: dict[str, dict] = {}
    auto_pin_targets: list[tuple[str, Optional[int]]] = []
    for group_key, query_name, group_tracks in worklist:
        show_info = await api.metadata_fetcher.search_show(query_name)
        if not show_info or not show_info.get("episodes"):
            continue

        canonical_title = show_info.get("title") or query_name
        canon_key = _norm_series_key(canonical_title)
        if canon_key in summaries_by_key:
            # Avoid duplicates if a pinned alias resolves to an already-processed staged show
            continue
        match_keys = {group_key, canon_key}

        library_eps: set[tuple[int, int]] = set()
        for mk in match_keys:
            library_eps |= exported_by_key.get(mk, set())
        library_eps |= _scan_library_episodes_for_show(api.settings.media_dir, match_keys)

        season_numbers = sorted({
            int(ep["season"])
            for ep in show_info.get("episodes", [])
            if ep.get("season") is not None and int(ep["season"]) >= 1
        })
        disc_release_record = await _load_disc_release_record(api.job_store, canonical_title)
        checking = False
        if not _is_disc_release_record_fresh(disc_release_record):
            checking = _trigger_disc_release_lookup_bg(
                api,
                canonical_title,
                show_info.get("year"),
                season_numbers,
            )

        summary = _build_series_progress_summary(
            canonical_title=canonical_title,
            show_info=show_info,
            group_tracks=group_tracks,
            library_eps=library_eps,
            disc_release_record=disc_release_record,
            disc_release_checking=checking,
        )
        if summary["total_episodes"] > 0 or summary["unreleased_episodes"] > 0:
            summary["can_dismiss"] = summary["staged_episodes"] == 0
            summary["is_pinned"] = True
            summaries_by_key[canon_key] = summary
            if group_tracks:
                auto_pin_targets.append((canonical_title, show_info.get("year")))

    if auto_pin_targets:
        await _ensure_pinned_tracker_shows(api.job_store, auto_pin_targets)

    summaries = list(summaries_by_key.values())

    plex_svc = getattr(api, "plex_ordering_service", None)
    plex_url = getattr(getattr(api, "file_organizer", None), "plex_url", "") or ""
    plex_token = getattr(getattr(api, "file_organizer", None), "plex_token", "") or ""
    if summaries and plex_svc is not None and plex_url and plex_token:
        status_map = await plex_svc.check_shows_ordering(
            plex_url,
            plex_token,
            [(s["show_title"], s.get("year")) for s in summaries],
        )
        for s in summaries:
            s["plex_ordering"] = status_map.get(normalize_show_title(s["show_title"]))

    summaries.sort(
        key=lambda item: (
            0 if (item.get("staged_episodes") or 0) > 0 else 1,
            -item["disc_count"],
            -(item.get("staged_episodes") or 0),
            item["show_title"].lower(),
        )
    )
    return summaries


@router.get("/api/staging/series-progress/library-shows")
async def get_series_progress_library_shows():
    """Lists TV shows available from Plex, library folders, and exported DB history for pinning."""
    api = _api()
    combined: dict[str, dict] = {}

    plex_svc = getattr(api, "plex_ordering_service", None)
    plex_url = getattr(getattr(api, "file_organizer", None), "plex_url", "") or ""
    plex_token = getattr(getattr(api, "file_organizer", None), "plex_token", "") or ""
    if plex_svc is not None and hasattr(plex_svc, "list_tv_shows") and plex_url and plex_token:
        for item in await plex_svc.list_tv_shows(plex_url, plex_token):
            title = str(item.get("title") or "").strip()
            key = _norm_series_key(title)
            if not title or len(key) < 3 or key in combined:
                continue
            combined[key] = {
                "title": title,
                "year": item.get("year"),
                "section_title": item.get("section_title") or "TV Shows",
            }

    for item in _scan_library_tv_show_folders(api.settings.media_dir):
        key = _norm_series_key(item["title"])
        if key not in combined:
            combined[key] = {
                "title": item["title"],
                "year": item.get("year"),
                "section_title": "Library",
            }
        elif combined[key].get("year") is None and item.get("year") is not None:
            combined[key]["year"] = item["year"]

    async with api.job_store.get_connection() as db:
        async with db.execute(
            """
            SELECT canonical_show, MAX(year) AS year
            FROM tracks
            WHERE status = 'exported'
              AND COALESCE(LOWER(media_type), 'tv') != 'movie'
              AND canonical_show IS NOT NULL
              AND TRIM(canonical_show) != ''
            GROUP BY canonical_show
            """
        ) as cursor:
            rows = await cursor.fetchall()
            for row in rows:
                title = str(row["canonical_show"] or "").strip()
                key = _norm_series_key(title)
                if not title or len(key) < 3 or key in _IGNORED_SERIES_KEYS:
                    continue
                if key not in combined:
                    combined[key] = {
                        "title": title,
                        "year": row["year"],
                        "section_title": "Exported",
                    }
                elif combined[key].get("year") is None and row["year"] is not None:
                    combined[key]["year"] = row["year"]

    pinned_shows = await _load_pinned_tracker_shows(api.job_store)
    tracked_keys = {p["key"] for p in pinned_shows}
    for t in await api.job_store.get_staged_tracks():
        if (t.get("media_type") or "tv").lower() == "movie":
            continue
        sk = _norm_series_key(t.get("canonical_show") or "")
        if len(sk) >= 3 and sk not in _IGNORED_SERIES_KEYS:
            tracked_keys.add(sk)

    out = [
        {
            "title": entry["title"],
            "year": entry["year"],
            "section_title": entry["section_title"],
            "already_tracked": key in tracked_keys,
        }
        for key, entry in combined.items()
    ]
    out.sort(key=lambda item: item["title"].lower())
    return out


@router.post("/api/staging/series-progress/track")
async def track_series_progress(req: SeriesTrackerShowRequest):
    """Manually pins a TV show to the Series Progress tracker."""
    api = _api()
    show_title = (req.show_title or "").strip()
    if not show_title:
        raise HTTPException(status_code=400, detail="show_title is required.")
    show_info = await api.metadata_fetcher.search_show(show_title)
    if not show_info or not show_info.get("episodes"):
        raise HTTPException(status_code=404, detail=f"No episode catalog found for '{show_title}'.")

    canonical_title = show_info.get("title") or show_title
    year_val = show_info.get("year") or req.year
    await _ensure_pinned_tracker_shows(api.job_store, [(canonical_title, year_val)])
    return {"status": "tracked", "show_title": canonical_title, "year": year_val}


@router.post("/api/staging/series-progress/dismiss")
async def dismiss_series_progress(req: SeriesTrackerShowRequest):
    """Removes a pinned TV show from the Series Progress tracker once it has zero staged tracks."""
    api = _api()
    show_title = (req.show_title or "").strip()
    target_key = _norm_series_key(show_title)
    if not show_title or len(target_key) < 3:
        raise HTTPException(status_code=400, detail="show_title is required.")

    staged_tracks = await api.job_store.get_staged_tracks()
    has_staged = any(
        (t.get("media_type") or "tv").lower() != "movie"
        and _norm_series_key(t.get("canonical_show") or "") == target_key
        for t in staged_tracks
    )
    if has_staged:
        raise HTTPException(
            status_code=409,
            detail="Cannot dismiss a show while it still has staged tracks.",
        )

    pinned = await _load_pinned_tracker_shows(api.job_store)
    remaining = [item for item in pinned if item["key"] != target_key]
    await _save_pinned_tracker_shows(api.job_store, remaining)
    return {"status": "dismissed", "show_title": show_title}


@router.post("/api/staging/series-progress/disc-release/override")
async def override_disc_release(req: DiscReleaseOverrideRequest):
    """Sets or resets a manual per-season physical disc release override for a show."""
    api = _api()
    show_title = (req.show_title or "").strip()
    if not show_title:
        raise HTTPException(status_code=400, detail="show_title is required")
    existing = await _load_disc_release_record(api.job_store, show_title)
    try:
        updated = _apply_disc_release_override(
            existing,
            show_title=show_title,
            season=req.season,
            on_disc=req.on_disc,
            reset=req.reset,
        )
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    saved = await _save_disc_release_record(api.job_store, show_title, updated)
    return {"status": "ok", "record": saved}


@router.post("/api/staging/series-progress/disc-release/refresh")
async def refresh_disc_release(req: DiscReleaseRefreshRequest):
    """Forces a fresh Wikipedia + Gemini physical disc release lookup for a show."""
    api = _api()
    show_title = (req.show_title or "").strip()
    if not show_title:
        raise HTTPException(status_code=400, detail="show_title is required")

    year = req.year
    seasons = sorted({int(s) for s in (req.seasons or []) if s is not None and int(s) >= 1})
    if not seasons:
        show_info = await api.metadata_fetcher.search_show(show_title)
        if show_info:
            if year is None:
                year = show_info.get("year")
            seasons = sorted({
                int(ep["season"])
                for ep in show_info.get("episodes", [])
                if ep.get("season") is not None and int(ep["season"]) >= 1
            })

    if not seasons:
        raise HTTPException(status_code=404, detail=f"Could not determine seasons for '{show_title}'")

    existing = await _load_disc_release_record(api.job_store, show_title)
    auto_result = await _lookup_disc_release_availability(
        api.metadata_fetcher,
        api.gemini_matcher,
        show_title,
        year,
        seasons,
    )
    if not auto_result:
        return {"status": "unavailable", "record": existing}

    merged = _merge_auto_lookup_result(existing, show_title, auto_result)
    saved = await _save_disc_release_record(api.job_store, show_title, merged)
    return {"status": "ok", "record": saved}


@router.get("/api/library/health")
async def audit_library_health():
    """Scans all exported media in the television library and identifies any truncated or degraded episodes."""
    api = _api()
    media_root = api.settings.media_dir / "Television"
    if not media_root.exists():
        return {"scanned_count": 0, "issues": []}

    issues = []
    mkv_files = sorted(list(media_root.glob("*/*/*.mkv")))
    for f in mkv_files:
        try:
            dur = await api.media_analyzer.get_duration(f)
            if 0 < dur < 2400 and not any(tag in f.name.lower() for tag in ["extra", "feature", "short", "pilot"]):
                mins, secs = int(dur // 60), int(dur % 60)
                m_ep = re.search(r'S(\d{2})E(\d{2})', f.name)
                issues.append({
                    "file": f.name,
                    "path": str(f),
                    "duration_str": f"{mins}m {secs}s",
                    "duration_seconds": dur,
                    "issue": "Truncated duration (likely optical read sector loss)",
                    "season": int(m_ep.group(1)) if m_ep else None,
                    "episode": int(m_ep.group(2)) if m_ep else None,
                })
        except Exception:
            pass
    return {"scanned_count": len(mkv_files), "issues": issues}


@router.post("/api/library/rerip")
async def request_disc_rerip(disc_label: str):
    """Deletes known corrupted tracks for a disc and resets database to trigger a clean re-rip."""
    api = _api()
    async with api.job_store.get_connection() as db:
        async with db.execute("SELECT export_path FROM tracks WHERE job_id IN (SELECT id FROM jobs WHERE disc_label = ?)", (disc_label,)) as cur:
            rows = await cur.fetchall()
            for r in rows:
                p = r["export_path"]
                if p and os.path.exists(p):
                    try:
                        os.unlink(p)
                    except Exception as e:
                        logger.warning("Failed to remove file %s: %s", p, e)
        await db.execute("DELETE FROM tracks WHERE job_id IN (SELECT id FROM jobs WHERE disc_label = ?)", (disc_label,))
        await db.execute("DELETE FROM jobs WHERE disc_label = ?", (disc_label,))
        await db.commit()

    if api.settings.plex_refresh_on_export:
        await api.file_organizer.trigger_plex_refresh()
    return {"status": "cleaned", "disc_label": disc_label}


@router.post("/api/staging/update")
async def update_staged_track(req: TrackUpdateRequest):
    api = _api()
    update_data = {}
    if req.media_type is not None:
        update_data["media_type"] = req.media_type
    if req.show_title is not None:
        update_data["canonical_show"] = req.show_title
    if req.season is not None:
        update_data["canonical_season"] = req.season
    if req.episode is not None:
        update_data["canonical_episode"] = req.episode
    if req.episode_title is not None:
        update_data["canonical_title"] = req.episode_title
    if req.year is not None:
        update_data["year"] = req.year
    if req.second_episode is not None:
        update_data["second_episode"] = req.second_episode
    if req.second_title is not None:
        update_data["second_title"] = req.second_title

    if update_data:
        await api.job_store.update_track(req.track_id, **update_data)

    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    return {"status": "updated", "track_id": req.track_id}


async def cleanup_superseded_staged_tracks(exported_track_ids: list[str]) -> set[str]:
    """
    Finds older or duplicate staged tracks matching exported tracks and marks them 'superseded',
    cleaning up their staged files to prevent ghost duplicates or disk clutter.
    Returns the set of job_ids that had tracks superseded.
    """
    api = _api()
    superseded_job_ids: set[str] = set()
    if not exported_track_ids:
        return superseded_job_ids
    async with api.job_store.get_connection() as db:
        for tid in exported_track_ids:
            async with db.execute("""
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.id = ?
            """, (tid,)) as cur:
                row = await cur.fetchone()
                if not row:
                    continue
                track = dict(row)

            show = track.get("canonical_show")
            season = track.get("canonical_season")
            episode = track.get("canonical_episode")
            disc_type_val = track.get("disc_type") or ""

            if episode is not None and show:
                dup_query = """
                    SELECT t.id, t.job_id, t.transcode_path, t.raw_path, t.thumbnail_path
                    FROM tracks t
                    JOIN jobs j ON t.job_id = j.id
                    WHERE t.id != ? AND t.canonical_show = ? AND t.canonical_season = ? AND t.canonical_episode = ?
                      AND COALESCE(j.disc_type, '') = ?
                      AND t.status IN ('identified', 'staged')
                """
                params = (tid, show, season, episode, disc_type_val)
            else:
                dup_query = """
                    SELECT t.id, t.job_id, t.transcode_path, t.raw_path, t.thumbnail_path
                    FROM tracks t
                    JOIN jobs j ON t.job_id = j.id
                    WHERE t.id != ? AND j.disc_label = ? AND COALESCE(j.disc_type, '') = ?
                      AND t.track_index = ? AND t.status IN ('identified', 'staged')
                """
                params = (tid, track.get("disc_label", ""), disc_type_val, track.get("track_index", -1))

            async with db.execute(dup_query, params) as cur:
                dup_rows = await cur.fetchall()

            for dup in dup_rows:
                dup_dict = dict(dup)
                dup_id = dup_dict["id"]
                if dup_dict.get("job_id"):
                    superseded_job_ids.add(str(dup_dict["job_id"]))
                for p_key in ["transcode_path", "raw_path", "thumbnail_path"]:
                    p_val = dup_dict.get(p_key)
                    if p_val:
                        p = Path(p_val)
                        if p.exists() and "staging" in str(p):
                            try:
                                p.unlink(missing_ok=True)
                            except Exception as e:
                                logger.warning("Failed to unlink superseded file %s: %s", p, e)
                await db.execute("UPDATE tracks SET status = 'superseded' WHERE id = ?", (dup_id,))
                await api.emit_log(f"Superseded duplicate staged track {dup_id} and reclaimed staging files.", "info")
        await db.commit()
    return superseded_job_ids


def _resolve_track_export_meta(track: dict, req: Optional[ApprovalRequest] = None) -> dict:
    media_type = ((req.media_type if req else None) or track.get("media_type") or "tv").lower()
    year = req.year if (req and req.year is not None) else track.get("year")
    show = (req.show_title if req else None) or track.get("canonical_show") or "Unknown Title"
    season = (req.season if req else None) or track.get("canonical_season") or 1
    episode = req.episode if (req and req.episode is not None) else track.get("canonical_episode")
    title = (req.episode_title if req else None) or track.get("canonical_title") or (
        f"Episode {episode}" if episode else ("Movie" if media_type == "movie" else "Special Feature")
    )
    second_episode = (
        req.second_episode if (req and req.second_episode is not None) else track.get("second_episode")
    )
    second_title = (req.second_title if req else None) or track.get("second_title")
    return {
        "media_type": media_type,
        "year": year,
        "show": show,
        "season": season,
        "episode": episode,
        "title": title,
        "second_episode": second_episode,
        "second_title": second_title,
    }


def _format_conflict_entry(api, track: dict, dest: Path, src_file: Path, *, title: str) -> dict:
    try:
        rel_dest = dest.relative_to(api.file_organizer.media_dir).as_posix()
    except ValueError:
        rel_dest = str(dest)

    existing_size_bytes = None
    try:
        existing_size_bytes = dest.stat().st_size
    except OSError:
        pass

    new_size_bytes = None
    try:
        new_size_bytes = src_file.stat().st_size
    except OSError:
        pass

    return {
        "track_id": track["id"],
        "disc_label": track.get("disc_label"),
        "track_index": track.get("track_index"),
        "title": title,
        "destination": rel_dest,
        "filename": dest.name,
        "existing_size_bytes": existing_size_bytes,
        "new_size_bytes": new_size_bytes,
    }


async def _check_plex_ordering_mismatches(
    api,
    tv_shows: list[tuple[str, Optional[int]]],
) -> list[dict]:
    """Checks Plex showOrdering consistency for the given TV shows, returning mismatched entries."""
    if not tv_shows:
        return []
    plex_svc = getattr(api, "plex_ordering_service", None)
    plex_url = getattr(getattr(api, "file_organizer", None), "plex_url", "") or ""
    plex_token = getattr(getattr(api, "file_organizer", None), "plex_token", "") or ""
    if plex_svc is None or not plex_url or not plex_token:
        return []
    status_map = await plex_svc.check_shows_ordering(plex_url, plex_token, tv_shows)
    return [
        entry
        for entry in status_map.values()
        if entry.get("checked") and not entry.get("consistent")
    ]


@router.post("/api/staging/approve")
async def approve_staged_track(req: ApprovalRequest):
    api = _api()
    async with api.job_store.get_connection() as db:
        async with db.execute("""
            SELECT t.*, j.disc_label, j.disc_type, j.active_profile
            FROM tracks t
            LEFT JOIN jobs j ON t.job_id = j.id
            WHERE t.id = ?
        """, (req.track_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Track not found")
            track = dict(row)

    meta = _resolve_track_export_meta(track, req)
    media_type = meta["media_type"]
    year = meta["year"]
    show = meta["show"]
    season = meta["season"]
    episode = meta["episode"]
    title = meta["title"]
    second_episode = meta["second_episode"]
    second_title = meta["second_title"]

    src_file = Path(track.get("transcode_path") or track["raw_path"])
    if not src_file.exists():
        raise HTTPException(status_code=400, detail=f"Source file {src_file} missing.")

    if media_type != "movie" and not req.ignore_plex_ordering_mismatch:
        mismatches = await _check_plex_ordering_mismatches(api, [(show, year)])
        if mismatches:
            first = mismatches[0]
            return JSONResponse(
                status_code=409,
                content={
                    "status": "plex_ordering_mismatch",
                    "detail": (
                        f"Plex episode ordering for '{first.get('plex_title') or show}' is "
                        f"{first.get('effective_label')}, expected {first.get('expected_label')}."
                    ),
                    "mismatches": mismatches,
                },
            )

    dest = api.file_organizer.build_destination_path(
        show_title=show,
        season=season,
        episode=episode,
        episode_title=title,
        year=year,
        second_episode=second_episode,
        second_title=second_title,
        media_type=media_type,
        disc_type=track.get("disc_type") or track.get("active_profile"),
    )
    if dest.exists() and not req.overwrite_existing:
        conflict = _format_conflict_entry(api, track, dest, src_file, title=title)
        return JSONResponse(
            status_code=409,
            content={
                "status": "overwrite_confirmation_required",
                "detail": f"File already exists in Plex: {conflict['destination']}",
                "total_tracks": 1,
                "non_conflicting_count": 0,
                "conflicts": [conflict],
            },
        )

    exported = await asyncio.to_thread(api.file_organizer.move_to_library, src_file, dest)

    await api.job_store.update_track(
        req.track_id,
        canonical_show=show,
        canonical_season=season,
        canonical_episode=episode,
        canonical_title=title,
        second_episode=second_episode,
        second_title=second_title,
        media_type=media_type,
        year=year,
        export_path=str(exported),
        status="exported",
    )
    superseded_jobs = await cleanup_superseded_staged_tracks([req.track_id])
    from backend.api.routers.storage import cleanup_completed_job_staging_files
    await cleanup_completed_job_staging_files({track.get("job_id"), *(superseded_jobs or set())})
    if (media_type or "tv").lower() != "movie" and show:
        await _ensure_pinned_tracker_shows(api.job_store, [(show, year)])
    if api.settings.plex_refresh_on_export:
        await api.file_organizer.trigger_plex_refresh()

    await api.emit_log(f"Exported track {req.track_id} to Plex: {dest.name}", "ai")
    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    return {"status": "exported", "destination": str(exported)}


@router.post("/api/staging/discard")
async def discard_staged_track(req: DiscardTrackRequest):
    """Discards a corrupted or unwanted track from the staging queue, deleting staged files."""
    api = _api()
    async with api.job_store.get_connection() as db:
        async with db.execute("SELECT * FROM tracks WHERE id = ?", (req.track_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Track not found")
            track = dict(row)

        for key in ["transcode_path", "raw_path", "thumbnail_path"]:
            p_str = track.get(key)
            if p_str:
                p = Path(p_str)
                if p.exists() and "staging" in str(p):
                    try:
                        p.unlink(missing_ok=True)
                    except Exception as e:
                        logger.warning("Failed to unlink %s: %s", p, e)

        thumbs_dir = api.settings.staging_dir / "thumbnails"
        for scrub_p in thumbs_dir.glob(f"{req.track_id}_*.jpg"):
            try:
                scrub_p.unlink(missing_ok=True)
            except Exception:
                pass

        if track.get("job_id") and track.get("raw_filename"):
            raw_stem = Path(track["raw_filename"]).stem
            for partial in (api.settings.staging_dir / "transcoded").glob(f"{track['job_id']}_{raw_stem}*.mkv"):
                try:
                    partial.unlink(missing_ok=True)
                except Exception as e:
                    logger.warning("Failed to unlink partial transcode %s: %s", partial, e)

        await db.execute("DELETE FROM tracks WHERE id = ?", (req.track_id,))
        await db.commit()

    from backend.api.routers.storage import cleanup_completed_job_staging_files
    await cleanup_completed_job_staging_files([track.get("job_id")])

    title = track.get("canonical_title") or track.get("raw_filename") or req.track_id
    await api.emit_log(f"Discarded staged track {req.track_id} ('{title}') from staging.", "warning")
    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    return {"status": "discarded", "track_id": req.track_id}


@router.post("/api/staging/approve_all")
async def approve_all_staged(req: Optional[BulkApproveRequest] = None):
    """
    Bulk exports all staged tracks (or filtered by disc_label / track_ids) directly to Plex.
    """
    api = _api()
    async with api.job_store.get_connection() as db:
        if req and req.track_ids:
            placeholders = ",".join("?" * len(req.track_ids))
            query = f"""
                SELECT t.*, j.disc_label, j.disc_type, j.active_profile
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.id IN ({placeholders}) AND t.status IN ('identified', 'staged')
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, tuple(req.track_ids))
        elif req and req.job_id:
            query = """
                SELECT t.*, j.disc_label, j.disc_type, j.active_profile
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE j.id = ? AND t.status IN ('identified', 'staged')
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, (req.job_id,))
        elif req and req.disc_label:
            query = """
                SELECT t.*, j.disc_label, j.disc_type, j.active_profile
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE j.disc_label = ? AND t.status IN ('identified', 'staged')
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, (req.disc_label,))
        else:
            query = """
                SELECT t.*, j.disc_label, j.disc_type, j.active_profile
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.status IN ('identified', 'staged')
                ORDER BY t.created_at DESC, t.track_index ASC
            """
            cursor = await db.execute(query)
        rows = await cursor.fetchall()

    tracks = [dict(r) for r in rows]
    if not tracks:
        return {"status": "none_to_export", "exported_count": 0}

    unique_tracks = []
    seen_keys = set()
    for t in tracks:
        show = t.get("canonical_show") or t.get("disc_label") or "Unknown"
        season = t.get("canonical_season") or 1
        ep = t.get("canonical_episode")
        disc_fmt = (t.get("disc_type") or "").upper()
        if ep is not None:
            key = f"{disc_fmt}_{show}_s{season}_e{ep}"
        else:
            key = f"{disc_fmt}_{t.get('disc_label')}_{t.get('track_index')}_{t.get('raw_filename')}"
        if key not in seen_keys:
            seen_keys.add(key)
            unique_tracks.append(t)
    tracks = unique_tracks

    prepared = []
    conflicts = []
    for track in tracks:
        meta = _resolve_track_export_meta(track)
        src_file = Path(track.get("transcode_path") or track["raw_path"])
        src_exists = src_file.exists()
        dest = None
        exists_in_plex = False
        if src_exists:
            dest = api.file_organizer.build_destination_path(
                show_title=meta["show"],
                season=meta["season"],
                episode=meta["episode"],
                episode_title=meta["title"],
                year=meta["year"],
                second_episode=meta["second_episode"],
                second_title=meta["second_title"],
                media_type=meta["media_type"],
                disc_type=track.get("disc_type") or track.get("active_profile"),
            )
            exists_in_plex = dest.exists()
            if exists_in_plex:
                conflicts.append(_format_conflict_entry(api, track, dest, src_file, title=meta["title"]))

        prepared.append({
            "track": track,
            "meta": meta,
            "src_file": src_file,
            "src_exists": src_exists,
            "dest": dest,
            "exists_in_plex": exists_in_plex,
        })

    non_conflicting_count = sum(
        1 for item in prepared if item["src_exists"] and not item["exists_in_plex"]
    )
    if not (req and req.ignore_plex_ordering_mismatch):
        tv_shows = [
            (item["meta"]["show"], item["meta"]["year"])
            for item in prepared
            if item["src_exists"] and (item["meta"]["media_type"] or "tv").lower() != "movie"
        ]
        mismatches = await _check_plex_ordering_mismatches(api, tv_shows)
        if mismatches:
            names = ", ".join(m.get("plex_title") or m.get("show_title") or "Unknown" for m in mismatches)
            return JSONResponse(
                status_code=409,
                content={
                    "status": "plex_ordering_mismatch",
                    "detail": f"Plex episode ordering mismatch detected for: {names}.",
                    "mismatches": mismatches,
                },
            )

    overwrite_all = bool(req and req.overwrite_existing)
    has_selective = bool(req and (req.overwrite_track_ids is not None or req.skip_existing))
    allowed_overwrite_ids = set(req.overwrite_track_ids or []) if req else set()

    if conflicts and not overwrite_all and not has_selective:
        return JSONResponse(
            status_code=409,
            content={
                "status": "overwrite_confirmation_required",
                "detail": f"{len(conflicts)} destination file(s) already exist in Plex.",
                "total_tracks": len(tracks),
                "non_conflicting_count": non_conflicting_count,
                "conflicts": conflicts,
            },
        )

    export_items = []
    skipped_existing_count = 0
    for item in prepared:
        if item["exists_in_plex"] and not overwrite_all and item["track"]["id"] not in allowed_overwrite_ids:
            skipped_existing_count += 1
            continue
        export_items.append(item)

    if not export_items:
        await api.emit_log(
            f"Bulk export skipped {skipped_existing_count} track(s) already in Plex.",
            "info",
        )
        return {
            "status": "skipped_existing",
            "exported_count": 0,
            "skipped_existing_count": skipped_existing_count,
            "errors": [],
        }

    total = len(export_items)
    await api.emit_log(f"Starting bulk export for {total} staged tracks...", "info")
    exported_count = 0
    exported_track_ids = []
    errors = []
    disc_target = req.disc_label if (req and req.disc_label) else None
    job_id_target = req.job_id if (req and req.job_id) else None

    await api.broadcast_ws("bulk_export_progress", {
        "current": 0,
        "total": total,
        "percentage": 0.0,
        "current_file": "Starting export...",
        "is_complete": False,
        "disc_label": disc_target,
        "job_id": job_id_target,
    })

    for item in export_items:
        track = item["track"]
        track_id = track["id"]
        title = item["meta"]["title"]
        src_file = item["src_file"]
        if not item["src_exists"]:
            errors.append(f"Track {track_id} ('{title}'): source file missing ({src_file.name})")
            continue

        try:
            dest = item["dest"]
            await api.broadcast_ws("bulk_export_progress", {
                "current": exported_count,
                "total": total,
                "percentage": round((exported_count / total) * 100, 1),
                "current_file": dest.name,
                "is_complete": False,
                "disc_label": disc_target,
                "job_id": job_id_target,
            })

            exported = await asyncio.to_thread(api.file_organizer.move_to_library, src_file, dest)
            await api.job_store.update_track(track_id, export_path=str(exported), status="exported")
            exported_count += 1
            exported_track_ids.append(track_id)
            await api.emit_log(f"Exported: {dest.name}", "ai")

            await api.broadcast_ws("bulk_export_progress", {
                "current": exported_count,
                "total": total,
                "percentage": round((exported_count / total) * 100, 1),
                "current_file": dest.name,
                "is_complete": exported_count == total,
                "disc_label": disc_target,
                "job_id": job_id_target,
                "exported_track_id": track_id,
            })
        except Exception as e:
            errors.append(f"Track {track_id}: {e}")

    if exported_track_ids:
        superseded_jobs = await cleanup_superseded_staged_tracks(exported_track_ids)
        exported_job_ids = {
            item["track"].get("job_id")
            for item in export_items
            if item["track"]["id"] in exported_track_ids
            and item["track"].get("job_id")
        }
        from backend.api.routers.storage import cleanup_completed_job_staging_files
        await cleanup_completed_job_staging_files(exported_job_ids | (superseded_jobs or set()))
        exported_tv_shows = [
            (item["meta"]["show"], item["meta"]["year"])
            for item in export_items
            if item["track"]["id"] in exported_track_ids
            and (item["meta"]["media_type"] or "tv").lower() != "movie"
            and item["meta"]["show"]
        ]
        if exported_tv_shows:
            await _ensure_pinned_tracker_shows(api.job_store, exported_tv_shows)

    if api.settings.plex_refresh_on_export and exported_count > 0:
        await api.file_organizer.trigger_plex_refresh()

    await api.broadcast_ws("bulk_export_progress", {
        "current": total,
        "total": total,
        "percentage": 100.0,
        "current_file": "Export complete",
        "is_complete": True,
        "disc_label": disc_target,
        "job_id": job_id_target,
    })

    if skipped_existing_count > 0:
        await api.emit_log(
            f"Bulk export left {skipped_existing_count} existing track(s) in staging untouched.",
            "info",
        )
    if errors:
        await api.emit_log(
            f"Bulk export skipped {len(errors)} track(s) due to missing staging files: {'; '.join(errors[:3])}",
            "warning",
        )
    await api.emit_log(f"Bulk export finished: {exported_count} tracks exported to Plex.", "ai")
    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])

    return {
        "status": "completed",
        "exported_count": exported_count,
        "skipped_existing_count": skipped_existing_count,
        "errors": errors,
    }


@router.post("/api/staging/bulk_assign")
async def bulk_assign_staging_tracks(req: BulkAssignRequest):
    """
    Sequentially assigns episode numbers to tracks on a disc or list of track IDs, or marks tracks as a Movie.
    """
    api = _api()
    async with api.job_store.get_connection() as db:
        if req.track_ids:
            placeholders = ",".join("?" * len(req.track_ids))
            query = f"""
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.id IN ({placeholders})
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, tuple(req.track_ids))
        elif req.job_id:
            query = """
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE j.id = ? AND t.status IN ('identified', 'staged')
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, (req.job_id,))
        elif req.disc_label:
            query = """
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE j.disc_label = ? AND t.status IN ('identified', 'staged')
                ORDER BY t.track_index ASC
            """
            cursor = await db.execute(query, (req.disc_label,))
        else:
            raise HTTPException(status_code=400, detail="Must provide disc_label, job_id, or track_ids")
        rows = await cursor.fetchall()

    tracks = [dict(r) for r in rows]
    if not tracks:
        raise HTTPException(status_code=404, detail="No matching tracks found to assign")

    first_disc_label = tracks[0].get("disc_label") or ""
    clean_show, clean_season, _ = api.metadata_fetcher.clean_disc_title(first_disc_label)
    show = req.show_title or tracks[0].get("canonical_show") or clean_show

    if req.media_type == "movie":
        movie_title = show
        movie_year = req.year or tracks[0].get("year")
        max_dur = max(t["duration_seconds"] for t in tracks)
        updated_count = 0
        for t in tracks:
            dur = t["duration_seconds"]
            tid = t["id"]
            if dur == max_dur and dur >= 2400:
                await api.job_store.update_track(
                    tid,
                    canonical_show=movie_title,
                    canonical_season=1,
                    canonical_episode=None,
                    canonical_title=movie_title,
                    second_episode=None,
                    second_title=None,
                    media_type="movie",
                    year=movie_year,
                    confidence=1.0,
                    status="staged",
                    ai_matched=0,
                    reasoning=f"Manual Movie Assignment: Feature Film ({dur//60}m)",
                )
            else:
                status_val = "ignored" if api.settings.exclude_extras else "staged"
                await api.job_store.update_track(
                    tid,
                    canonical_show=movie_title,
                    canonical_season=1,
                    canonical_episode=None,
                    canonical_title=f"Special Feature {t['track_index']+1}",
                    second_episode=None,
                    second_title=None,
                    media_type="movie",
                    year=movie_year,
                    confidence=1.0,
                    status=status_val,
                    ai_matched=0,
                    reasoning=f"Manual Movie Assignment: Bonus Extra ({dur//60}m)",
                )
            updated_count += 1

        year_str = f" ({movie_year})" if movie_year else ""
        await api.emit_log(f"Marked {updated_count} tracks for '{movie_title}{year_str}' as Movie.", "ai")
        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
        return {"status": "assigned", "updated_count": updated_count}

    season = req.season if req.season is not None else (tracks[0].get("canonical_season") or clean_season or 1)

    canonical_eps = await api.metadata_fetcher.get_canonical_episodes(show, season)
    ep_dict = {e["episode"]: e["title"] for e in canonical_eps}

    curr_ep = req.start_episode
    full_durations = [t["duration_seconds"] for t in tracks if t["duration_seconds"] >= 1200]
    if full_durations:
        typical_dur = sorted(full_durations)[len(full_durations) // 2]
    else:
        sub_durations = [t["duration_seconds"] for t in tracks if t["duration_seconds"] >= 600]
        typical_dur = sorted(sub_durations)[len(sub_durations) // 2] if sub_durations else 2700

    max_season_ep = max((e.get("episode") or 0) for e in canonical_eps) if canonical_eps else len(canonical_eps)
    if max_season_ep == 0:
        max_season_ep = len(canonical_eps) or 999

    updated_count = 0
    for t in tracks:
        dur = t["duration_seconds"]
        tid = t["id"]

        is_extra_dur = (
            dur < 720
            or (typical_dur >= 1200 and dur < typical_dur * 0.35)
            or (typical_dur >= 2000 and dur < 1800)
            or (curr_ep > max_season_ep)
        )

        if is_extra_dur:
            status_val = "ignored" if api.settings.exclude_extras else "staged"
            await api.job_store.update_track(
                tid,
                canonical_show=show,
                canonical_season=season,
                canonical_episode=None,
                canonical_title=f"Special Feature {t['track_index']+1}",
                second_episode=None,
                second_title=None,
                media_type="tv",
                confidence=1.0,
                status=status_val,
                ai_matched=0,
                reasoning=f"Manual bulk assignment: Bonus track ({dur//60}m)",
            )
            updated_count += 1
            continue

        if dur >= typical_dur * 1.6 and dur >= 2400 and curr_ep < max_season_ep:
            t1 = ep_dict.get(curr_ep, f"Episode {curr_ep}")
            t2 = ep_dict.get(curr_ep + 1, f"Episode {curr_ep + 1}")
            await api.job_store.update_track(
                tid,
                canonical_show=show,
                canonical_season=season,
                canonical_episode=curr_ep,
                canonical_title=t1,
                second_episode=curr_ep + 1,
                second_title=t2,
                media_type="tv",
                confidence=1.0,
                status="staged",
                ai_matched=0,
                reasoning=f"Manual bulk assignment: Double-length S{season:02d}E{curr_ep:02d}-E{curr_ep+1:02d} ({dur//60}m)",
            )
            curr_ep += 2
            updated_count += 1
            continue

        ep_title = ep_dict.get(curr_ep, f"Episode {curr_ep}")
        await api.job_store.update_track(
            tid,
            canonical_show=show,
            canonical_season=season,
            canonical_episode=curr_ep,
            canonical_title=ep_title,
            second_episode=None,
            second_title=None,
            media_type="tv",
            confidence=1.0,
            status="staged",
            ai_matched=0,
            reasoning=f"Manual bulk assignment: S{season:02d}E{curr_ep:02d} ({dur//60}m)",
        )
        curr_ep += 1
        updated_count += 1

    await api.emit_log(f"Bulk assigned {updated_count} tracks for '{show}' S{season} starting at Ep {req.start_episode}.", "ai")
    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    return {"status": "assigned", "updated_count": updated_count}


@router.get("/api/staging/reidentify/progress")
async def get_reidentify_progress():
    return _api().active_reidentify_progress


@router.post("/api/staging/reidentify")
async def reidentify_staged(req: Optional[ReidentifyRequest] = None):
    api = _api()
    track_id = req.track_id if req and req.track_id else None
    disc_label = req.disc_label if req and req.disc_label else None
    job_id = req.job_id if req and req.job_id else None
    use_ai = req.use_ai if req and req.use_ai else False
    only_unmatched = req.only_unmatched if req else None
    season_override = req.season_override if req and req.season_override is not None else None

    if track_id:
        sig = inspect.signature(api.reidentify_single_track)
        if season_override is not None and "season_override" in sig.parameters:
            return await api.reidentify_single_track(track_id, use_ai=use_ai, season_override=season_override)
        return await api.reidentify_single_track(track_id, use_ai=use_ai)
    elif job_id or disc_label:
        sig = inspect.signature(api.reidentify_disc_tracks)
        if season_override is not None and "season_override" in sig.parameters:
            return await api.reidentify_disc_tracks(
                disc_label=disc_label, job_id=job_id, use_ai=use_ai, only_unmatched=only_unmatched, season_override=season_override
            )
        return await api.reidentify_disc_tracks(
            disc_label=disc_label, job_id=job_id, use_ai=use_ai, only_unmatched=only_unmatched
        )
    else:
        return await api.reidentify_all_staged_tracks(use_ai=use_ai, only_unmatched=only_unmatched)


@router.post("/api/staging/revert-ai-match")
async def revert_ai_match_endpoint(req: Optional[RevertAiMatchRequest] = None):
    return await revert_tracks_to_ai_match(
        track_id=req.track_id if req else None,
        job_id=req.job_id if req else None,
        disc_label=req.disc_label if req else None,
    )


@router.post("/api/plex/show-ordering")
async def update_plex_show_ordering(req: PlexShowOrderingUpdateRequest):
    api = _api()
    plex_svc = getattr(api, "plex_ordering_service", None)
    plex_url = getattr(getattr(api, "file_organizer", None), "plex_url", "") or ""
    plex_token = getattr(getattr(api, "file_organizer", None), "plex_token", "") or ""
    if plex_svc is None or not plex_url or not plex_token:
        raise HTTPException(status_code=400, detail="Plex URL and token must be configured.")

    try:
        result = await plex_svc.set_show_ordering(
            plex_url,
            plex_token,
            rating_key=req.rating_key,
            ordering=req.ordering,
            refresh_metadata=req.refresh_metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.warning("Failed to update Plex showOrdering for %s: %s", req.rating_key, exc)
        raise HTTPException(status_code=502, detail=str(exc))

    await api.emit_log(
        f"Updated Plex episode ordering for show #{req.rating_key} to {result.get('effective_label')}.",
        "ai",
    )
    return result
