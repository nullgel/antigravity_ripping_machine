import asyncio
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
    TrackResponse,
)
from backend.api.security import is_masked, mask_settings, sanitize_settings_update
from backend.config import _detect_numa_nodes_count
from backend.intelligence.file_organizer import FileOrganizer
from backend.intelligence.gemini_matcher import GeminiMatcher

logger = logging.getLogger("agrm.api.settings")

router = APIRouter(tags=["settings"])


def _api():
    from backend.api import main as api_main
    return api_main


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
    for secret in ("gemini_api_key", "plex_token", "makemkv_key"):
        if secret not in data:
            setattr(req, secret, None)
    prev_remote_nodes = list(getattr(api.settings, "remote_transcode_nodes", None) or [])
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
    if req.makemkv_key is not None:
        api.ripper.apply_registration_key(api.settings.makemkv_key, api.settings.config_dir)
    if req.gemini_api_key is not None or req.gemini_model is not None:
        api.gemini_matcher = GeminiMatcher(api.settings.gemini_api_key, api.settings.gemini_model)
    if req.allowed_rerip_series is not None:
        await api.refresh_drive_already_ripped_states()
    if req.max_read_speed is not None:
        speed_lbl = f"{req.max_read_speed}x" if req.max_read_speed > 0 else "Max (Uncapped)"
        await api.emit_log(f"Configured max optical read speed: {speed_lbl}", "info")
    if req.drive_labels is not None:
        api.drive_manager.set_drive_labels(req.drive_labels)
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
    await api.refresh_drive_already_ripped_states()
    action = "enabled" if req.allowed else "disabled"
    await api.emit_log(f"Re-ripping {action} for series: {', '.join(req.series)}", "info")
    return {"status": "updated", "allowed_rerip_series": api.settings.allowed_rerip_series}


@router.post("/api/series/reset-history")
async def reset_series_history_endpoint(req: ResetSeriesHistoryRequest):
    """Archives past disc history for a specific series in the database."""
    api = _api()
    count = await api.job_store.reset_series_history(req.series)
    await api.refresh_drive_already_ripped_states()
    await api.emit_log(f"Reset past disc history for '{req.series}' ({count} job(s) archived).", "info")
    return {"status": "reset", "series": req.series, "archived_jobs": count}
