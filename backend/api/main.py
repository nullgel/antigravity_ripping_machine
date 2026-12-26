import asyncio
import json
import logging
import re
import subprocess
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles

from backend.api.routers.drives import (
    _force_kill_processes,
    refresh_drive_already_ripped_states,
    router as drives_router,
)
from backend.api.routers.settings import router as settings_router
from backend.api.routers.staging import (
    cleanup_superseded_staged_tracks,
    get_staging_queue,
    router as staging_router,
)
from backend.api.routers.storage import (
    PURGEABLE_STORAGE_DIRS,
    format_storage_bytes,
    router as storage_router,
    scan_folder_contents,
)
from backend.api.routers.system import router as system_router
from backend.api.security import install_security
from backend.config import AGRMSettings, load_settings, save_settings
from backend.core.cluster_telemetry import ClusterTelemetryCollector
from backend.core.drive_manager import DriveManager
from backend.core.job_store import JobStore
from backend.core.ripper import MakeMKVRipper
from backend.core.tasks import spawn
from backend.core.transcoder import HandBrakeTranscoder
from backend.intelligence.file_organizer import FileOrganizer
from backend.intelligence.gemini_matcher import GeminiMatcher
from backend.intelligence.media_analyzer import MediaAnalyzer
from backend.intelligence.metadata_fetcher import MetadataFetcher
from backend.intelligence.plex_ordering import PlexOrderingService
from backend.services.pipeline import (
    _identify_and_confirm_drive_title,
    _is_drive_ejected,
    _is_movie_extra_track,
    _probe_duration_seconds,
    _resolve_ai_match_classification,
    _should_skip_label_only_history,
    _validate_or_salvage_boxset_rip,
    auto_resume_raw_folders,
    handle_disc_inserted,
    on_drive_changed,
    process_ripped_tracks,
    run_disc_pipeline,
    sync_extras_staging,
)
from backend.services.reidentifier import (
    _exclude_split_parent_tracks,
    _format_claimed_episode,
    _is_skipped_playall_or_unlinked_dup,
    _is_split_child_track,
    _is_unidentified_placeholder_track,
    _prepare_boxset_reidentify_tracks,
    _prepare_partial_disc_ai_eval,
    compute_track_changes,
    reidentify_all_staged_tracks,
    reidentify_disc_tracks,
    reidentify_single_track,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("agrm.api")

settings: AGRMSettings = load_settings()
job_store = JobStore(settings.db_path)
drive_manager = DriveManager(
    settings.optical_device,
    settings.drive_poll_interval_sec,
    getattr(settings, "drive_labels", {}),
    drive_order=getattr(settings, "drive_order", []),
)
ripper = MakeMKVRipper(settings.makemkvcon_path, sdf_stop=getattr(settings, "makemkv_sdf_stop", ""))
transcoder = HandBrakeTranscoder(
    settings.handbrake_path,
    settings.encoder_type,
    max_concurrent_transcodes=getattr(settings, "max_concurrent_transcodes", 3),
    quality=getattr(settings, "handbrake_quality", 20),
    audio_passthrough=getattr(settings, "audio_passthrough", True),
    max_cpu_transcodes=getattr(settings, "max_cpu_transcodes", getattr(settings, "max_concurrent_transcodes", 3)),
    max_gpu_transcodes=getattr(settings, "max_gpu_transcodes", getattr(settings, "max_concurrent_transcodes", 3)),
    remote_nodes=getattr(settings, "remote_transcode_nodes", None),
    local_cpu_enabled=getattr(settings, "local_cpu_enabled", True),
    local_cpu_threads=getattr(settings, "local_cpu_threads", 0),
    local_cpu_encopts=getattr(settings, "local_cpu_encopts", ""),
    local_cpu_nice=getattr(settings, "local_cpu_nice", 0),
    thermal_guard_enabled=getattr(settings, "cluster_thermal_guard_enabled", False),
    thermal_pause_c=getattr(settings, "cluster_thermal_pause_c", 85),
    thermal_resume_c=getattr(settings, "cluster_thermal_resume_c", 75),
)
cluster_telemetry = ClusterTelemetryCollector(
    ssh_key_path=transcoder.ssh_key_path,
    ssh_known_hosts_path=transcoder.ssh_known_hosts_path,
)
metadata_fetcher = MetadataFetcher(tmdb_api_key=settings.tmdb_api_key)
media_analyzer = MediaAnalyzer()
gemini_matcher = GeminiMatcher(settings.gemini_api_key, settings.gemini_model)
file_organizer = FileOrganizer(settings.media_dir, settings.plex_url, settings.plex_token)
plex_ordering_service = PlexOrderingService()

GENERIC_DISC_LABELS = {
    "DISC", "DVD", "DVDVIDEO", "DVD_VIDEO", "DVDROM", "DVD_ROM", "CDROM", "UNKNOWN",
    "NEW", "VOLUME1", "VOL1", "UNTITLED", "PLAYALL", "DEFAULTLABEL",
    "DISC1", "DISC2", "DISC3", "DISC4", "DISC5", "DISC6", "DISC7", "DISC8",
    "TITLE", "TITLES", "BLURAY", "BD", "BDROM", "BDMV",
    "LOGICALVOLUMEID", "VOLUMEID", "BLURAYDISC", "BDVIDEO",
    "MAINMOVIE", "FEATURE", "MYDISC", "MOVIE",
}


def is_generic_disc_label(label: Optional[str]) -> bool:
    if not label:
        return True
    cleaned = re.sub(r'[^A-Za-z0-9]', '', label).upper()
    return cleaned in GENERIC_DISC_LABELS or len(cleaned) <= 3


def get_cached_is_animated(
    show_name: str,
    disc_label: Optional[str] = None,
    *,
    prefer_movie: bool = False,
) -> Optional[bool]:
    """Synchronously checks offline catalog, aliases, or memory cache for animation status."""
    if not show_name and not disc_label:
        return None
    cache = getattr(metadata_fetcher, "_cache", {})
    if prefer_movie:
        for term in (show_name, disc_label):
            if not term:
                continue
            movie_key = f"is_anim_movie_{term.lower().strip()}"
            if movie_key in cache:
                return bool(cache[movie_key].get("is_animated"))

    from backend.core.quality_profiles import is_series_animated
    if show_name and is_series_animated(show_name):
        return True
    if disc_label and is_series_animated(disc_label):
        return True

    for term in (show_name, disc_label):
        if not term:
            continue
        s_norm = term.lower().strip()
        anim_key = f"is_anim_{s_norm}"
        if anim_key in cache:
            return bool(cache[anim_key].get("is_animated"))
        if s_norm in cache and isinstance(cache[s_norm], dict):
            return bool(cache[s_norm].get("is_animated"))
    return None


def resolve_drive_active_profile(disc_type: Optional[str], disc_label: Optional[str]) -> Optional[str]:
    if not disc_label:
        return None
    from backend.core.quality_profiles import resolve_quality_profile
    from backend.services.pipeline import _should_prefer_movie_lookup
    show_hint, _, _ = metadata_fetcher.clean_disc_title(disc_label)
    prefer_movie = _should_prefer_movie_lookup(disc_label, disc_type)

    cached_anim = get_cached_is_animated(show_hint, disc_label, prefer_movie=prefer_movie)

    prof = resolve_quality_profile(
        requested_profile=getattr(settings, "quality_profile", "auto"),
        disc_type=disc_type,
        series_name=show_hint,
        disc_label=disc_label,
        is_animated_hint=cached_anim,
    )
    return prof.id


def is_title_confirmed(disc_label: Optional[str], disc_type: Optional[str] = None) -> bool:
    """Determines if a disc title has been automatically confirmed via aliases, boxsets, or online lookup."""
    if disc_type and disc_type.strip().upper() in ("4K", "UHD", "4K UHD", "4K-UHD"):
        return True
    if not disc_label:
        return True
    if is_generic_disc_label(disc_label):
        return False

    if getattr(metadata_fetcher, "boxset_registry", None):
        try:
            show_hint, s, d = metadata_fetcher.clean_disc_title(disc_label)
            if metadata_fetcher.boxset_registry.match_disc(show_hint, disc_label, s, d):
                return True
        except Exception:
            pass

    show_hint, _, _ = metadata_fetcher.clean_disc_title(disc_label)
    norm_key = re.sub(r'[^A-Z0-9]', '', (show_hint or '').upper())
    if norm_key in metadata_fetcher.KNOWN_ALIASES or (show_hint and show_hint in metadata_fetcher.KNOWN_ALIASES.values()):
        return True

    from backend.core.quality_profiles import is_series_animated
    if (show_hint and is_series_animated(show_hint)) or is_series_animated(disc_label):
        return True

    from backend.services.pipeline import _should_prefer_movie_lookup
    prefer_movie = _should_prefer_movie_lookup(disc_label, disc_type)
    cache = getattr(metadata_fetcher, "_cache", {})
    for term in (show_hint, disc_label):
        if not term:
            continue
        s_norm = term.lower().strip()
        if prefer_movie and f"is_anim_movie_{s_norm}" in cache:
            return True
        if f"is_anim_{s_norm}" in cache:
            return True
        if s_norm in cache and cache[s_norm] is not None:
            return True

    return False


drive_manager.set_profile_resolver(resolve_drive_active_profile)
drive_manager.set_profile_confirmed_checker(is_title_confirmed)
drive_manager.register_drive_callback(on_drive_changed)

# Connected WebSocket clients for real-time telemetry
connected_clients: set[WebSocket] = set()


def _probe_video_size(path) -> tuple[int, int]:
    """Blocking ffprobe call (run via asyncio.to_thread). Returns (width, height), (0, 0) if unknown."""
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=5.0,
    )
    streams = json.loads(res.stdout).get("streams", [])
    if not streams:
        return 0, 0
    return int(streams[0].get("width", 0) or 0), int(streams[0].get("height", 0) or 0)


async def broadcast_ws(event_type: str, data: dict | list):
    if not connected_clients:
        return
    message = {"type": event_type, "data": data}
    clients = list(connected_clients)

    async def _send(ws) -> bool:
        try:
            await asyncio.wait_for(ws.send_json(message), timeout=1.0)
            return True
        except Exception:
            return False

    results = await asyncio.gather(*(_send(ws) for ws in clients))
    dead = {ws for ws, ok in zip(clients, results) if not ok}
    if dead:
        connected_clients.difference_update(dead)


MAX_SYSTEM_LOG_HISTORY = 150
recent_system_logs: deque[dict] = deque(maxlen=MAX_SYSTEM_LOG_HISTORY)
_system_log_writes_since_compact = 0


def _system_log_history_path() -> Path:
    return Path(settings.config_dir) / "system_logs.jsonl"


def _load_system_log_history() -> None:
    """Loads persisted system log history from disk into the in-memory ring buffer."""
    log_path = _system_log_history_path()
    if not log_path.exists():
        return
    loaded: deque[dict] = deque(maxlen=MAX_SYSTEM_LOG_HISTORY)
    try:
        with log_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    loaded.append({
                        "text": item["text"],
                        "level": str(item.get("level") or "info"),
                        "time": str(item.get("time") or "00:00:00"),
                    })
    except Exception as e:
        logger.debug("Could not load system log history from %s: %s", log_path, e)
        return
    recent_system_logs.clear()
    recent_system_logs.extend(loaded)


def _record_system_log(text: str, level: str = "info", log_time: Optional[str] = None) -> dict:
    """Appends a telemetry log entry to the in-memory buffer and compacted JSONL file."""
    global _system_log_writes_since_compact
    entry = {
        "text": text,
        "level": level,
        "time": log_time or datetime.now().strftime("%H:%M:%S"),
    }
    recent_system_logs.append(entry)
    log_path = _system_log_history_path()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _system_log_writes_since_compact += 1
        if _system_log_writes_since_compact >= 50:
            tmp_path = log_path.with_suffix(".jsonl.tmp")
            with tmp_path.open("w", encoding="utf-8") as f:
                for item in list(recent_system_logs):
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
            tmp_path.replace(log_path)
            _system_log_writes_since_compact = 0
        else:
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:
        logger.debug("Could not persist system log to %s: %s", log_path, e)
    return entry


async def emit_log(text: str, level: str = "info"):
    if level == "error":
        logger.error(text)
    elif level == "warning":
        logger.warning(text)
    else:
        logger.info(text)

    entry = _record_system_log(text, level)
    await broadcast_ws("system_log", entry)


metadata_fetcher.set_log_callback(emit_log)


active_pipeline_drives: set[str] = set()
active_job_progress_cache: dict[str, dict] = {}
active_transcode_controllers: dict[str, dict] = {}
pending_profile_confirmations: dict[str, dict] = {}
cleaning_status: dict[str, dict] = {}
active_reidentify_progress: dict = {
    "is_active": False,
    "mode": None,
    "current": 0,
    "total": 0,
    "percentage": 0.0,
    "current_disc_label": None,
    "is_complete": False,
    "timestamp": None,
}


def compute_track_transcode_weight(
    duration_seconds: float,
    width: int = 0,
    height: int = 0,
    disc_type: str = "DVD",
) -> float:
    """Computes relative encode work weight from duration scaled by video pixel area."""
    dur = max(1.0, float(duration_seconds or 0))
    w = int(width or 0)
    h = int(height or 0)
    if w <= 0 or h <= 0:
        dt = (disc_type or "").upper()
        if "4K" in dt or "UHD" in dt:
            w, h = 3840, 2160
        elif "BD" in dt or "BLURAY" in dt or "BLU-RAY" in dt:
            w, h = 1920, 1080
        else:
            w, h = 720, 480
    pixel_scale = max(0.05, (w * h) / (1920.0 * 1080.0))
    return round(dur * pixel_scale, 3)


def compute_weighted_overall_progress(
    track_progresses: dict[int, float],
    track_weights: list[float],
    skipped_indices: Optional[set[int]] = None,
) -> float:
    """Computes resolution-weighted overall disc progress, excluding skipped Play-All/duplicate tracks."""
    if not track_weights:
        return 100.0
    skipped = skipped_indices or set()
    active_indices = [i for i in range(len(track_weights)) if i not in skipped]
    if not active_indices:
        active_indices = list(range(len(track_weights)))

    weighted_sum = 0.0
    total_weight = 0.0
    for i in active_indices:
        w = max(0.01, float(track_weights[i] or 0.0))
        pct = max(0.0, min(100.0, float(track_progresses.get(i, 0.0))))
        weighted_sum += pct * w
        total_weight += w
    if total_weight <= 0:
        return 100.0
    return weighted_sum / total_weight


async def _cluster_thermal_monitor_loop():
    """Monitors cluster node temperatures when thermal auto-guard is enabled during active encodes."""
    while True:
        try:
            thermal_enabled = bool(getattr(settings, "cluster_thermal_guard_enabled", False))
            has_activity = (
                bool(transcoder.get_active_node_jobs())
                or bool(transcoder.get_thermal_paused_nodes())
                or bool(transcoder.get_thermal_cpu_caps())
            )
            await asyncio.sleep(6.0 if (thermal_enabled and has_activity) else 10.0)
            if not getattr(settings, "cluster_thermal_guard_enabled", False):
                continue
            has_activity = (
                bool(transcoder.get_active_node_jobs())
                or bool(transcoder.get_thermal_paused_nodes())
                or bool(transcoder.get_thermal_cpu_caps())
            )
            if not has_activity:
                continue
            prev_paused = transcoder.get_thermal_paused_nodes()
            prev_caps = transcoder.get_thermal_cpu_caps()
            status_payload = await cluster_telemetry.get_cluster_status(
                remote_nodes=getattr(settings, "remote_transcode_nodes", None),
                transcoder=transcoder,
                force_refresh=True,
                local_cpu_enabled=getattr(settings, "local_cpu_enabled", True),
            )
            curr_paused = transcoder.get_thermal_paused_nodes()
            curr_caps = transcoder.get_thermal_cpu_caps()
            nodes_by_id = {n.get("id"): n for n in status_payload.get("nodes", []) if isinstance(n, dict)}
            for node_id in sorted(curr_paused - prev_paused):
                info = nodes_by_id.get(node_id, {})
                label = info.get("hostname") or info.get("name") or node_id
                await emit_log(
                    f"Thermal guard EMERGENCY paused encode on '{label}' ({info.get('temp')}°C).",
                    "warning",
                )
            for node_id in sorted(prev_paused - curr_paused):
                info = nodes_by_id.get(node_id, {})
                label = info.get("hostname") or info.get("name") or node_id
                await emit_log(
                    f"Thermal guard resumed encode on '{label}' ({info.get('temp')}°C <= {transcoder.thermal_resume_c}°C).",
                    "info",
                )
            for node_id in sorted(set(prev_caps) | set(curr_caps)):
                old_cap = prev_caps.get(node_id)
                new_cap = curr_caps.get(node_id)
                if old_cap == new_cap:
                    continue
                info = nodes_by_id.get(node_id, {})
                label = info.get("hostname") or info.get("name") or node_id
                temp = info.get("temp")
                if new_cap is None:
                    await emit_log(
                        f"Thermal guard restored '{label}' to configured CPU limit ({temp}°C <= {transcoder.thermal_resume_c}°C).",
                        "info",
                    )
                elif old_cap is None or new_cap < old_cap:
                    await emit_log(
                        f"Thermal guard throttled '{label}' to {new_cap:g} CPUs ({temp}°C >= {transcoder.thermal_pause_c}°C).",
                        "warning",
                    )
                else:
                    await emit_log(
                        f"Thermal guard raised '{label}' to {new_cap:g} CPUs ({temp}°C <= {transcoder.thermal_resume_c}°C).",
                        "info",
                    )
        except asyncio.CancelledError:
            raise
        except Exception as err:
            logger.debug("Cluster thermal monitor iteration error: %s", err)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await job_store.init_db()
    _load_system_log_history()
    await job_store.cleanup_stale_jobs()
    ripper.apply_registration_key(
        settings.makemkv_key,
        settings.config_dir,
        sdf_stop=getattr(settings, "makemkv_sdf_stop", "") or None,
    )
    poll_task = asyncio.create_task(drive_manager.poll_loop())
    thermal_task = asyncio.create_task(_cluster_thermal_monitor_loop())
    spawn(auto_resume_raw_folders(), name="auto_resume_raw_folders")
    yield
    drive_manager.stop()
    poll_task.cancel()
    thermal_task.cancel()
    try:
        await transcoder.resume_all_thermal_paused_nodes()
    except Exception:
        pass
    await metadata_fetcher.close()


app = FastAPI(title="Antigravity Ripping Machine", version="1.1.0", lifespan=lifespan)

install_security(app, lambda: settings)

app.include_router(system_router)
app.include_router(drives_router)
app.include_router(staging_router)
app.include_router(settings_router)
app.include_router(storage_router)

# Mount staging thumbnails if path exists
if settings.staging_dir.exists():
    thumbs_dir = settings.staging_dir / "thumbnails"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/thumbnails", StaticFiles(directory=str(thumbs_dir)), name="thumbnails")

# Mount frontend compiled assets if available
frontend_candidates = [
    Path("/app/frontend/dist"),
    Path(__file__).resolve().parent.parent.parent / "frontend" / "dist",
]
for dist in frontend_candidates:
    if dist.exists():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")
        break
