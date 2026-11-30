import asyncio
import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from backend.api.schemas import ClusterNodeToggleRequest, ClusterTelemetryResponse, JobResponse
from backend.api.security import mask_settings
from backend.config import _count_enabled_remote_slots, _detect_local_numa_nodes_count

logger = logging.getLogger("agrm.api.system")

router = APIRouter(tags=["system"])


def _api():
    from backend.api import main as api_main
    return api_main


@router.get("/api/health")
async def health():
    """Unauthenticated liveness probe (for Docker/TrueNAS health checks)."""
    return {"status": "ok"}


@router.get("/api/logs")
async def get_recent_logs(limit: int = 150):
    """Returns the most recent buffered system telemetry logs."""
    api = _api()
    if not api.recent_system_logs:
        api._load_system_log_history()
    clamped = max(1, min(int(limit), api.MAX_SYSTEM_LOG_HISTORY))
    return list(api.recent_system_logs)[-clamped:]


@router.websocket("/ws/telemetry")
async def websocket_telemetry(ws: WebSocket):
    api = _api()
    await ws.accept()
    api.connected_clients.add(ws)

    if not api.recent_system_logs:
        api._load_system_log_history()
    drives = [d.model_dump() for d in api.drive_manager.get_drives()]
    primary_drive = api.drive_manager.get_drive(api.drive_manager.device_path)
    jobs = await api.job_store.get_recent_jobs(limit=20)

    try:
        await ws.send_json({"type": "system_logs_history", "data": list(api.recent_system_logs)})
        await ws.send_json({"type": "drives_update", "data": drives})
        if primary_drive:
            await ws.send_json({
                "type": "drive_status",
                "data": primary_drive.model_dump(),
            })
        for j in jobs:
            if j.get("status") in ("ripping", "transcoding", "processing", "awaiting_profile"):
                cached = api.active_job_progress_cache.get(j["id"])
                ws_payload = dict(cached) if cached else {
                    "job_id": j["id"],
                    "optical_device": j.get("optical_device"),
                    "stage": j.get("status"),
                    "status": j.get("status"),
                    "progress": j.get("progress", 0.0),
                    "operation": (
                        f"Awaiting transcode profile confirmation for {j.get('disc_label') or 'disc'}"
                        if j.get("status") == "awaiting_profile"
                        else (f"Ripping {j.get('disc_label') or 'disc'}" if j.get("status") == "ripping" else "Transcoding")
                    ),
                    "eta": j.get("eta_seconds", 0),
                }
                await ws.send_json({
                    "type": "job_progress",
                    "data": ws_payload,
                })
    except Exception:
        api.connected_clients.discard(ws)
        return

    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        api.connected_clients.discard(ws)


@router.get("/api/jobs", response_model=list[JobResponse])
async def get_jobs():
    api = _api()
    jobs = await api.job_store.get_recent_jobs()
    from backend.core.quality_profiles import PROFILES, resolve_quality_profile
    resp = []
    for j in jobs:
        j_copy = dict(j)
        disc_label = j.get("disc_label")
        disc_type = j.get("disc_type")
        dev_override = api.drive_manager.get_profile_override(j.get("optical_device")) if j.get("optical_device") else None
        show_hint, _, _ = api.metadata_fetcher.clean_disc_title(disc_label) if disc_label else ("", "", "")
        existing_prof = j.get("active_profile")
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
        j_copy["active_profile"] = prof.id if prof else None
        j_copy["profile_name"] = prof.name if prof else None
        j_copy["encoder_type"] = prof.encoder_type if prof else None
        if j.get("status") in ("ripping", "transcoding", "processing", "awaiting_profile"):
            cached = api.active_job_progress_cache.get(j["id"])
            if cached:
                for k in (
                    "progress", "track_eta", "disc_eta", "total_eta", "fps",
                    "tracks_progress", "tracks_eta", "tracks_duration",
                    "tracks_weight", "tracks_resolution", "tracks_size_bytes",
                    "tracks_id", "tracks_filename", "tracks_ignored",
                    "preview_thumbnails", "triage_reasoning", "suggested_profile",
                ):
                    if k in cached:
                        j_copy[k] = cached[k]
        resp.append(JobResponse(**j_copy))
    return resp


@router.post("/api/jobs/clear")
@router.delete("/api/jobs")
async def clear_recent_jobs():
    """Clears past jobs from the Recent Ingestion Jobs view."""
    api = _api()
    count = await api.job_store.clear_jobs()
    await api.emit_log("Cleared recent ingestion jobs history.", "info")
    jobs = await api.job_store.get_recent_jobs()
    await api.broadcast_ws("jobs_update", [JobResponse(**j).model_dump() for j in jobs])
    return {"status": "cleared", "cleared_count": count}


@router.get("/api/system/gpu")
async def get_gpu_status():
    """Queries nvidia-smi for real-time GPU load, temperature, encoder usage, and VRAM."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "nvidia-smi",
            "--query-gpu=name,temperature.gpu,utilization.gpu,utilization.encoder,memory.used,memory.total",
            "--format=csv,noheader,nounits",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.5)
        if proc.returncode == 0 and stdout:
            parts = [p.strip() for p in stdout.decode("utf-8").strip().split(",")]
            if len(parts) >= 6:
                return {
                    "status": "ok",
                    "gpu": parts[0],
                    "temp": int(parts[1]),
                    "utilization": int(parts[2]),
                    "encoder_utilization": int(parts[3]),
                    "memory_used": int(parts[4]),
                    "memory_total": int(parts[5]),
                }
    except Exception as e:
        logger.debug("nvidia-smi query failed: %s", e)

    return {
        "status": "unavailable",
        "gpu": "NVIDIA GPU",
        "temp": 0,
        "utilization": 0,
        "encoder_utilization": 0,
        "memory_used": 0,
        "memory_total": 0,
    }


@router.get("/api/system/cpu")
async def get_cpu_status():
    """Returns CPU utilization, temperature, model, cores, and memory usage."""
    cpu_file = Path("/app/frontend/dist/cpu_status.json")
    if cpu_file.exists():
        try:
            return json.loads(cpu_file.read_text())
        except Exception:
            pass

    try:
        from scripts.system_monitor import get_cpu_model_and_cores, get_cpu_temp, get_memory
        model, cores = get_cpu_model_and_cores()
        temp = get_cpu_temp()
        mem_used, mem_total = get_memory()
        return {
            "status": "ok",
            "model": model,
            "cores": cores,
            "utilization": 0,
            "temp": temp,
            "memory_used_gb": mem_used,
            "memory_total_gb": mem_total,
        }
    except Exception:
        pass

    return {
        "status": "unavailable",
        "model": "CPU",
        "cores": 1,
        "utilization": 0,
        "temp": 0,
        "memory_used_gb": 0,
        "memory_total_gb": 0,
    }


def _enabled_cpu_capacity(local_cpu_enabled: bool, remote_nodes: list[dict]) -> int:
    local_slots = _detect_local_numa_nodes_count() if local_cpu_enabled else 0
    return local_slots + _count_enabled_remote_slots(remote_nodes)


@router.get("/api/cluster/telemetry", response_model=ClusterTelemetryResponse)
async def get_cluster_telemetry(force: bool = False):
    """Returns live CPU usage, temperature, RAM, and load metrics across controller and worker nodes."""
    api = _api()
    return await api.cluster_telemetry.get_cluster_status(
        remote_nodes=getattr(api.settings, "remote_transcode_nodes", None),
        transcoder=api.transcoder,
        force_refresh=force,
        local_cpu_enabled=getattr(api.settings, "local_cpu_enabled", True),
    )


@router.post("/api/cluster/nodes/toggle")
async def toggle_cluster_node(req: ClusterNodeToggleRequest):
    """Enables or pauses CPU x265 transcoding on the controller or a remote worker node."""
    api = _api()
    cur_local_enabled = bool(getattr(api.settings, "local_cpu_enabled", True))
    cur_remote_nodes = [
        dict(n)
        for n in (getattr(api.settings, "remote_transcode_nodes", None) or [])
        if isinstance(n, dict)
    ]
    old_capacity = max(1, _enabled_cpu_capacity(cur_local_enabled, cur_remote_nodes))

    new_local_enabled = cur_local_enabled
    new_remote_nodes = [dict(n) for n in cur_remote_nodes]
    target_label: str | None = None

    if req.node_id == "controller":
        new_local_enabled = bool(req.enabled)
        target_label = "Primary Controller"
    else:
        for node in new_remote_nodes:
            host = str(node.get("host") or "").strip()
            name = str(node.get("name") or "").strip()
            if req.node_id in (host, name):
                node["enabled"] = bool(req.enabled)
                target_label = name or host
                break

    if target_label is None:
        raise HTTPException(status_code=404, detail=f"Cluster node '{req.node_id}' not found.")

    new_capacity = _enabled_cpu_capacity(new_local_enabled, new_remote_nodes)
    if new_capacity < 1:
        raise HTTPException(
            status_code=400,
            detail="At least one CPU processor must remain enabled in the cluster.",
        )

    delta_slots = new_capacity - old_capacity
    current_max = int(getattr(api.settings, "max_cpu_transcodes", old_capacity) or old_capacity)
    next_max_cpu = max(1, min(new_capacity, current_max + delta_slots))

    api.settings.local_cpu_enabled = new_local_enabled
    api.settings.remote_transcode_nodes = new_remote_nodes
    api.settings.numa_nodes_count = new_capacity
    api.settings.max_cpu_transcodes = next_max_cpu
    api.save_settings(api.settings)

    api.transcoder.set_local_cpu_enabled(new_local_enabled)
    api.transcoder.set_remote_nodes(new_remote_nodes)
    api.transcoder.set_cpu_concurrency(next_max_cpu)

    api.cluster_telemetry._cached_response = None
    api.cluster_telemetry._cached_at = 0.0

    masked_settings = mask_settings(api.settings.model_dump(mode="json"))
    await api.broadcast_ws("settings_updated", masked_settings)
    await api.emit_log(
        f"Cluster processor '{target_label}' {'enabled' if req.enabled else 'paused'} "
        f"for CPU x265 transcoding (active slots: {next_max_cpu}/{new_capacity}).",
        "info",
    )
    cluster_status = await api.cluster_telemetry.get_cluster_status(
        remote_nodes=new_remote_nodes,
        transcoder=api.transcoder,
        force_refresh=True,
        local_cpu_enabled=new_local_enabled,
    )
    return {
        "status": "ok",
        "node_id": req.node_id,
        "enabled": bool(req.enabled),
        "settings": masked_settings,
        "cluster": cluster_status,
    }
