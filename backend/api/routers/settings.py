import asyncio
import inspect
import logging
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter

from backend.api.schemas import (
    AllowReripRequest,
    GeminiModelItem,
    QualityProfileItem,
    ResetSeriesHistoryRequest,
    RippedSeriesInfo,
    SettingsUpdateRequest,
    TmdbKeyTestRequest,
    TmdbKeyTestResponse,
    TrackResponse,
)
from backend.api.security import is_masked, mask_settings, sanitize_settings_update
from backend.config import _detect_numa_nodes_count
from backend.core.transcoder import HandBrakeTranscoder
from backend.intelligence.file_organizer import FileOrganizer
from backend.intelligence.gemini_matcher import GeminiMatcher

logger = logging.getLogger("agrm.api.settings")

router = APIRouter(tags=["settings"])


def _api():
    from backend.api import main as api_main
    return api_main


def _sanitize_remote_nodes(nodes: list[dict]) -> list[dict]:
    """Normalizes user-submitted remote worker dicts and drops empty entries."""
    cleaned: list[dict] = []
    for raw in nodes or []:
        if not isinstance(raw, dict):
            continue
        host = str(raw.get("host") or "").strip()
        if not host:
            continue
        entry: dict = {
            "host": host,
            "name": str(raw.get("name") or host).strip() or host,
            "user": str(raw.get("user") or "root").strip() or "root",
            "slots": max(1, min(4, int(raw.get("slots") or 1))),
            "work_dir": str(raw.get("work_dir") or "/tmp/agrm-worker").strip() or "/tmp/agrm-worker",
            "container": str(raw.get("container") or "agrm-handbrake-worker").strip() or "agrm-handbrake-worker",
            "enabled": bool(raw.get("enabled", True)),
            "encopts": (str(raw.get("encopts") or "").strip() or None),
            "cpu_limit": HandBrakeTranscoder._normalize_cpu_limit(raw.get("cpu_limit")),
            "x265_threads": HandBrakeTranscoder._normalize_x265_threads(raw.get("x265_threads")),
            "nice_level": HandBrakeTranscoder._normalize_nice_level(raw.get("nice_level")),
        }
        cleaned.append(entry)
    return cleaned


@router.get("/api/quality-profiles", response_model=list[QualityProfileItem])
async def get_quality_profiles():
    from backend.core.quality_profiles import list_quality_profiles
    return [QualityProfileItem(**p) for p in list_quality_profiles()]


@router.get("/api/gemini/models", response_model=list[GeminiModelItem])
async def get_gemini_models(api_key: Optional[str] = None, force_refresh: bool = False):
    api = _api()
    from backend.intelligence.gemini_matcher import fetch_available_gemini_models
    if is_masked(api_key):
        api_key = None
    effective_key = api_key or getattr(api.settings, "gemini_api_key", None)
    models = await asyncio.to_thread(fetch_available_gemini_models, effective_key, force_refresh)
    return [GeminiModelItem(**m) for m in models]


@router.post("/api/tmdb/test", response_model=TmdbKeyTestResponse)
async def test_tmdb_api_key(req: Optional[TmdbKeyTestRequest] = None):
    """Validates an unsaved pasted TMDB key or the saved TMDB key against TMDB `/3/authentication`."""
    api = _api()
    raw_key = req.api_key if req else None
    if is_masked(raw_key) or not (raw_key or "").strip():
        effective_key = getattr(api.settings, "tmdb_api_key", "")
    else:
        effective_key = raw_key
    result = await api.metadata_fetcher.validate_tmdb_api_key(effective_key)
    return TmdbKeyTestResponse(**result)


@router.get("/api/settings")
async def get_settings():
    return mask_settings(_api().settings.model_dump(mode="json"))


@router.post("/api/settings")
async def update_settings(req: SettingsUpdateRequest):
    api = _api()
    if req.video_quality is not None and req.handbrake_quality is None:
        req.handbrake_quality = req.video_quality
    elif req.handbrake_quality is not None and req.video_quality is None:
        req.video_quality = req.handbrake_quality
    data, dropped = sanitize_settings_update(req.model_dump(exclude_unset=True))
    if dropped:
        logger.warning("Ignored attempt to change protected setting(s) via API: %s", ", ".join(sorted(dropped)))
    for secret in ("gemini_api_key", "tmdb_api_key", "plex_token", "makemkv_key"):
        if secret not in data:
            setattr(req, secret, None)
    prev_remote_nodes = list(getattr(api.settings, "remote_transcode_nodes", None) or [])
    prev_allowed_rerip = set(getattr(api.settings, "allowed_rerip_series", None) or [])
    if "remote_transcode_nodes" in data and isinstance(data["remote_transcode_nodes"], list):
        data["remote_transcode_nodes"] = _sanitize_remote_nodes(data["remote_transcode_nodes"])
    if "local_cpu_threads" in data:
        data["local_cpu_threads"] = max(0, int(data["local_cpu_threads"] or 0))
    if "local_cpu_encopts" in data:
        data["local_cpu_encopts"] = str(data["local_cpu_encopts"] or "").strip()
    if "local_cpu_nice" in data:
        data["local_cpu_nice"] = HandBrakeTranscoder._normalize_nice_level(data["local_cpu_nice"])
    if "cluster_thermal_pause_c" in data:
        data["cluster_thermal_pause_c"] = max(60, min(98, int(data["cluster_thermal_pause_c"] or 85)))
    if "cluster_thermal_resume_c" in data:
        pause_ref = data.get("cluster_thermal_pause_c", getattr(api.settings, "cluster_thermal_pause_c", 85))
        data["cluster_thermal_resume_c"] = max(50, min(int(pause_ref) - 2, int(data["cluster_thermal_resume_c"] or 75)))
    elif "cluster_thermal_pause_c" in data:
        cur_resume = int(getattr(api.settings, "cluster_thermal_resume_c", 75) or 75)
        if cur_resume > data["cluster_thermal_pause_c"] - 2:
            data["cluster_thermal_resume_c"] = max(50, data["cluster_thermal_pause_c"] - 2)
    for k, v in data.items():
        try:
            setattr(api.settings, k, v)
        except Exception:
            api.settings.__dict__[k] = v
    api.save_settings(api.settings)
    if req.quality_profile is not None:
        from backend.core.quality_profiles import PROFILES
        if req.quality_profile in PROFILES:
            prof = PROFILES[req.quality_profile]
            api.settings.encoder_type = prof.encoder_type
            api.settings.handbrake_preset = prof.preset
            api.transcoder.set_encoder_type(prof.encoder_type)
            await api.emit_log(f"Configured Quality Profile: {prof.name}", "info")
        elif req.quality_profile == "auto":
            await api.emit_log("Configured Quality Profile: Auto (Smart Detection)", "info")
        api.save_settings(api.settings)
    if req.handbrake_quality is not None:
        api.transcoder.set_quality(req.handbrake_quality)
    if req.max_concurrent_transcodes is not None and req.max_cpu_transcodes is None and req.max_gpu_transcodes is None:
        api.settings.max_cpu_transcodes = req.max_concurrent_transcodes
        api.settings.max_gpu_transcodes = req.max_concurrent_transcodes
        api.save_settings(api.settings)
        api.transcoder.set_concurrency(req.max_concurrent_transcodes)
    if req.remote_transcode_nodes is not None or req.local_cpu_enabled is not None:
        api.settings.numa_nodes_count = _detect_numa_nodes_count(
            api.settings.remote_transcode_nodes,
            local_cpu_enabled=getattr(api.settings, "local_cpu_enabled", True),
        )
        if req.local_cpu_enabled is not None:
            api.transcoder.set_local_cpu_enabled(bool(api.settings.local_cpu_enabled))
        if api.settings.remote_transcode_nodes != prev_remote_nodes:
            api.transcoder.set_remote_nodes(api.settings.remote_transcode_nodes)
        if req.max_cpu_transcodes is None:
            clamped_cpu = max(
                1,
                min(int(getattr(api.settings, "max_cpu_transcodes", 1) or 1), api.settings.numa_nodes_count),
            )
            api.settings.max_cpu_transcodes = clamped_cpu
            api.transcoder.set_cpu_concurrency(clamped_cpu)
        api.cluster_telemetry._cached_response = None
        api.save_settings(api.settings)

        # Apply live Docker --cpus updates for enabled remote nodes whose cpu_limit changed
        prev_limits_by_host = {
            str(n.get("host") or "").strip(): HandBrakeTranscoder._normalize_cpu_limit(n.get("cpu_limit"))
            for n in prev_remote_nodes
            if isinstance(n, dict)
        }
        for node in api.settings.remote_transcode_nodes or []:
            if not isinstance(node, dict) or not node.get("enabled", True):
                continue
            host = str(node.get("host") or "").strip()
            new_limit = HandBrakeTranscoder._normalize_cpu_limit(node.get("cpu_limit"))
            if host and (
                (host in prev_limits_by_host and prev_limits_by_host[host] != new_limit)
                or (host not in prev_limits_by_host and new_limit is not None)
            ):
                try:
                    api.transcoder.clear_thermal_cpu_cap(host)
                    ok, msg = await api.transcoder.apply_remote_cpu_limit(node)
                    await api.emit_log(msg, "info" if ok else "warning")
                except Exception as err:
                    await api.emit_log(f"Failed applying CPU limit on {host}: {err}", "warning")

    if any(f in data for f in ("local_cpu_threads", "local_cpu_encopts", "local_cpu_nice")):
        api.transcoder.set_local_cpu_performance(
            threads=getattr(api.settings, "local_cpu_threads", 0),
            encopts=getattr(api.settings, "local_cpu_encopts", ""),
            nice_level=getattr(api.settings, "local_cpu_nice", 0),
        )
        api.cluster_telemetry._cached_response = None

    if any(f in data for f in ("cluster_thermal_guard_enabled", "cluster_thermal_pause_c", "cluster_thermal_resume_c")):
        thermal_enabled = bool(getattr(api.settings, "cluster_thermal_guard_enabled", False))
        paused_nodes = api.transcoder.get_thermal_paused_nodes()
        caps_getter = getattr(api.transcoder, "get_thermal_cpu_caps", None)
        thermal_caps = caps_getter() if callable(caps_getter) else {}
        has_paused = isinstance(paused_nodes, (set, list, tuple)) and bool(paused_nodes)
        has_caps = isinstance(thermal_caps, dict) and bool(thermal_caps)
        if not thermal_enabled and (has_paused or has_caps):
            res = api.transcoder.resume_all_thermal_paused_nodes()
            if inspect.isawaitable(res):
                await res
        api.transcoder.set_thermal_guard(
            enabled=thermal_enabled,
            pause_c=int(getattr(api.settings, "cluster_thermal_pause_c", 85) or 85),
            resume_c=int(getattr(api.settings, "cluster_thermal_resume_c", 75) or 75),
        )
        api.cluster_telemetry._cached_response = None

    if any(
        f in data
        for f in (
            "remote_transcode_nodes",
            "local_cpu_enabled",
            "local_cpu_threads",
            "local_cpu_encopts",
            "local_cpu_nice",
            "cluster_thermal_guard_enabled",
            "cluster_thermal_pause_c",
            "cluster_thermal_resume_c",
        )
    ):
        await api.broadcast_ws("settings_updated", mask_settings(api.settings.model_dump(mode="json")))
    if req.max_cpu_transcodes is not None:
        if getattr(api.settings, "numa_nodes_count", 1) > 1:
            req.max_cpu_transcodes = min(req.max_cpu_transcodes, api.settings.numa_nodes_count)
            api.settings.max_cpu_transcodes = req.max_cpu_transcodes
            api.save_settings(api.settings)
        api.transcoder.set_cpu_concurrency(req.max_cpu_transcodes)
    if req.max_gpu_transcodes is not None:
        api.transcoder.set_gpu_concurrency(req.max_gpu_transcodes)
    if req.encoder_type is not None:
        api.transcoder.set_encoder_type(req.encoder_type)
        if req.encoder_type.lower() == "cpu" and "NVENC" in api.settings.handbrake_preset:
            api.settings.handbrake_preset = "H.265 MKV 1080p30"
        elif req.encoder_type.lower() == "nvenc" and "NVENC" not in api.settings.handbrake_preset:
            api.settings.handbrake_preset = "H.265 NVENC 1080p"
        api.save_settings(api.settings)
        enc_lbl = "CPU (x265 Software Archival)" if req.encoder_type.lower() == "cpu" else "GPU (NVENC Hardware Acceleration)"
        await api.emit_log(f"Configured video encoder engine: {enc_lbl}", "info")
    if req.audio_passthrough is not None:
        api.transcoder.set_audio_passthrough(req.audio_passthrough)
    if req.makemkv_key is not None or req.makemkv_sdf_stop is not None:
        sdf_val = (
            api.settings.makemkv_sdf_stop
            if req.makemkv_sdf_stop is not None
            else (getattr(api.settings, "makemkv_sdf_stop", "") or None)
        )
        api.ripper.apply_registration_key(api.settings.makemkv_key, api.settings.config_dir, sdf_stop=sdf_val)
    if req.gemini_api_key is not None or req.gemini_model is not None:
        api.gemini_matcher = GeminiMatcher(api.settings.gemini_api_key, api.settings.gemini_model)
    if req.tmdb_api_key is not None:
        api.metadata_fetcher.set_tmdb_api_key(api.settings.tmdb_api_key)
        if api.metadata_fetcher.tmdb_api_key:
            await api.emit_log(
                "Configured TMDB API key (primary TV catalog & movie runtime verification enabled).",
                "info",
            )
        else:
            await api.emit_log(
                "Cleared TMDB API key (reverted to TVMaze + Wikipedia fallback).",
                "info",
            )
    if req.allowed_rerip_series is not None:
        newly_allowed = [s for s in req.allowed_rerip_series if s not in prev_allowed_rerip]
        if newly_allowed:
            api.drive_manager.clear_completed_disc_fingerprints_for_series(
                newly_allowed,
                title_cleaner=api.metadata_fetcher.clean_disc_title,
            )
        await api.refresh_drive_already_ripped_states()
    if req.max_read_speed is not None:
        speed_lbl = f"{req.max_read_speed}x" if req.max_read_speed > 0 else "Max (Uncapped)"
        await api.emit_log(f"Configured max optical read speed: {speed_lbl}", "info")
    if req.drive_labels is not None:
        api.drive_manager.set_drive_labels(req.drive_labels)
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    if req.drive_order is not None:
        api.drive_manager.set_drive_order(req.drive_order)
        if req.drive_labels is None:
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    if req.exclude_extras is not None:
        updated_extras = await api.sync_extras_staging(req.exclude_extras)
        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
        await api.broadcast_ws("settings_updated", mask_settings(api.settings.model_dump(mode="json")))
        action_msg = "Excluded extras hidden from" if req.exclude_extras else "Extras restored to"
        await api.emit_log(f"{action_msg} Staging Review Queue in real time ({updated_extras} tracks updated).", "info")
    api.file_organizer = FileOrganizer(Path(api.settings.media_dir), api.settings.plex_url, api.settings.plex_token)
    return mask_settings(api.settings.model_dump(mode="json"))


@router.get("/api/series/ripped", response_model=list[RippedSeriesInfo])
async def get_ripped_series():
    """Returns all ripped/staged series with disc counts, track counts, and re-rip allowed status."""
    api = _api()
    series_list = await api.job_store.get_ripped_series(api.settings.allowed_rerip_series)
    return [RippedSeriesInfo(**s) for s in series_list]


@router.post("/api/series/allow-rerip")
async def toggle_series_rerip(req: AllowReripRequest):
    """Marks one or more series to allow re-ripping (bypassing duplicate checks)."""
    api = _api()
    current_allowed = set(api.settings.allowed_rerip_series)
    for s in req.series:
        if req.allowed:
            current_allowed.add(s)
        else:
            current_allowed.discard(s)
            norm_s = re.sub(r'[^a-z0-9]', '', s.lower())
            current_allowed = {a for a in current_allowed if re.sub(r'[^a-z0-9]', '', a.lower()) != norm_s}

    api.settings.allowed_rerip_series = sorted(list(current_allowed))
    api.save_settings(api.settings)
    cleared_fps = 0
    if req.allowed:
        cleared_fps = api.drive_manager.clear_completed_disc_fingerprints_for_series(
            req.series,
            title_cleaner=api.metadata_fetcher.clean_disc_title,
        )
    await api.refresh_drive_already_ripped_states()
    action = "enabled" if req.allowed else "disabled"
    fp_note = f" (cleared {cleared_fps} cached disc fingerprint(s))" if cleared_fps else ""
    await api.emit_log(f"Re-ripping {action} for series: {', '.join(req.series)}{fp_note}", "info")
    return {"status": "updated", "allowed_rerip_series": api.settings.allowed_rerip_series}


@router.post("/api/series/reset-history")
async def reset_series_history_endpoint(req: ResetSeriesHistoryRequest):
    """Archives past disc history for a specific series in the database."""
    api = _api()
    count = await api.job_store.reset_series_history(req.series)
    api.drive_manager.clear_completed_disc_fingerprints_for_series(
        [req.series],
        title_cleaner=api.metadata_fetcher.clean_disc_title,
    )
    await api.refresh_drive_already_ripped_states()
    await api.emit_log(f"Reset past disc history for '{req.series}' ({count} job(s) archived).", "info")
    return {"status": "reset", "series": req.series, "archived_jobs": count}
