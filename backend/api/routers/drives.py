import asyncio
import logging
import re
import shutil
import subprocess
import time
import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException

from backend.api.schemas import (
    DriveActionRequest,
    DriveInfo,
    DriveLabelUpdateRequest,
    DriveOrderUpdateRequest,
    DriveProfileOverrideRequest,
    DriveStatsResponse,
    DriveStatusResponse,
    TrackResponse,
)
from backend.core.drive_manager import DriveState
from backend.core.lens_cleaner import clean_optical_drive_lens
from backend.core.tasks import spawn
from backend.services.title_history import annotate_titles_with_rip_history

logger = logging.getLogger("agrm.api.drives")

router = APIRouter(tags=["drives"])

_INFLIGHT_TITLE_SCANS: dict[str, asyncio.Task] = {}


async def _cancel_inflight_title_scan(device_path: str) -> None:
    task = _INFLIGHT_TITLE_SCANS.pop(device_path, None)
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


def _api():
    from backend.api import main as api_main
    return api_main


@router.get("/api/drives", response_model=list[DriveInfo])
async def get_all_drives():
    api = _api()
    for d in api.drive_manager.get_drives():
        if d.active_job_id:
            job = await api.job_store.get_job(d.active_job_id)
            if job:
                changed = False
                if not d.disc_label and job.get("disc_label"):
                    d.disc_label = job["disc_label"]
                    changed = True
                if job.get("disc_type") and job.get("disc_type") != d.disc_type:
                    d.disc_type = job["disc_type"]
                    changed = True
                if not d.active_profile and job.get("active_profile"):
                    d.active_profile = job["active_profile"]
                elif (changed or not d.active_profile) and api.drive_manager._profile_resolver and d.disc_label and not d.profile_override:
                    try:
                        d.active_profile = api.drive_manager._profile_resolver(d.disc_type, d.disc_label)
                    except Exception:
                        pass
        elif d.state in ("empty", "tray_open"):
            d.disc_type = None
            d.disc_label = None
            d.active_profile = None
    return api.drive_manager.get_drives()


async def refresh_drive_already_ripped_states():
    """Re-evaluates already_ripped state for all detected discs against current allowed_rerip_series."""
    api = _api()
    drives = api.drive_manager.get_drives()
    changed = False
    for d in drives:
        if d.state == DriveState.DISC_DETECTED.value and d.disc_label:
            fp_match = api.drive_manager.get_completed_disc_match(d.device_path, d.disc_label)
            if fp_match:
                if not d.already_ripped or d.already_ripped_info != fp_match:
                    d.already_ripped = True
                    d.already_ripped_info = fp_match
                    changed = True
                continue
            show_hint, _, _ = api.metadata_fetcher.clean_disc_title(d.disc_label)
            is_allowed = False
            if api.settings.allowed_rerip_series and show_hint:
                norm_show = re.sub(r'[^a-z0-9]', '', show_hint.lower())
                for allowed in api.settings.allowed_rerip_series:
                    norm_allowed = re.sub(r'[^a-z0-9]', '', (allowed or '').lower())
                    if norm_allowed and (norm_allowed == norm_show or norm_allowed in norm_show or norm_show in norm_allowed):
                        is_allowed = True
                        break
            if is_allowed:
                if d.already_ripped:
                    d.already_ripped = False
                    d.already_ripped_info = None
                    changed = True
                    if api.settings.auto_rip_on_insert and d.state != DriveState.BUSY.value and d.device_path not in api.active_pipeline_drives:
                        api.drive_manager.set_drive_busy(d.device_path, True)
                        spawn(
                            api.run_disc_pipeline(d.disc_label, d.disc_type or "DVD", d.device_path),
                            name=f"pipeline:{d.device_path}",
                        )
            else:
                hist = None
                if not api._should_skip_label_only_history(d.device_path, d.disc_label):
                    hist = await api.job_store.get_disc_history(d.disc_label, api.settings.allowed_rerip_series)
                if hist and hist.get("track_count", 0) > 0:
                    if not d.already_ripped:
                        d.already_ripped = True
                        d.already_ripped_info = hist
                        changed = True
                else:
                    if d.already_ripped:
                        d.already_ripped = False
                        d.already_ripped_info = None
                        changed = True
    if changed:
        await api.broadcast_ws("drives_update", [dr.model_dump() for dr in drives])


@router.post("/api/drives/refresh", response_model=list[DriveInfo])
async def refresh_all_drives():
    api = _api()
    drives = api.drive_manager.scan_drives()
    for d in drives:
        if d.state != DriveState.BUSY.value:
            st, lbl, dt = api.drive_manager.get_hardware_status(d.device_path)
            d.state = st.value
            d.disc_label = lbl
            d.disc_type = dt
            if st in (DriveState.EMPTY, DriveState.TRAY_OPEN):
                d.already_ripped = False
                d.already_ripped_info = None
            elif st == DriveState.DISC_DETECTED and lbl:
                fp_match = api.drive_manager.get_completed_disc_match(d.device_path, lbl)
                if fp_match:
                    d.already_ripped = True
                    d.already_ripped_info = fp_match
                    continue
                show_hint, _, _ = api.metadata_fetcher.clean_disc_title(lbl)
                is_allowed = False
                if api.settings.allowed_rerip_series and show_hint:
                    norm_show = re.sub(r'[^a-z0-9]', '', show_hint.lower())
                    for allowed in api.settings.allowed_rerip_series:
                        norm_allowed = re.sub(r'[^a-z0-9]', '', (allowed or '').lower())
                        if norm_allowed and (norm_allowed == norm_show or norm_allowed in norm_show or norm_show in norm_allowed):
                            is_allowed = True
                            break
                if is_allowed:
                    d.already_ripped = False
                    d.already_ripped_info = None
                else:
                    hist = None
                    if not api._should_skip_label_only_history(d.device_path, lbl):
                        hist = await api.job_store.get_disc_history(lbl, api.settings.allowed_rerip_series)
                    if hist and hist.get("track_count", 0) > 0:
                        d.already_ripped = True
                        d.already_ripped_info = hist
                    else:
                        d.already_ripped = False
                        d.already_ripped_info = None
    await api.broadcast_ws("drives_update", [d.model_dump() for d in drives])
    return drives


@router.get("/api/drive/status", response_model=DriveStatusResponse)
async def get_drive_status(device_path: Optional[str] = None):
    api = _api()
    dev = device_path or api.drive_manager.device_path
    drive = api.drive_manager.get_drive(dev)
    if drive:
        return DriveStatusResponse(
            state=drive.state,
            disc_label=drive.disc_label,
            disc_type=drive.disc_type,
            device_path=drive.device_path,
            sg_device=drive.sg_device,
            model=drive.model,
            serial_number=drive.serial_number,
            is_locked=drive.is_locked,
            can_close_tray=drive.can_close_tray,
            already_ripped=drive.already_ripped,
            already_ripped_info=drive.already_ripped_info,
            tower_slot=drive.tower_slot,
            tray_label=drive.tray_label,
            tray_color=drive.tray_color,
            last_error=drive.last_error,
            retry_selected_titles=drive.retry_selected_titles,
            retry_title_backend=drive.retry_title_backend,
        )

    state, label, dtype = api.drive_manager.get_hardware_status(dev)
    return DriveStatusResponse(
        state=state.value,
        disc_label=label,
        disc_type=dtype,
        device_path=dev,
        is_locked=state == DriveState.BUSY,
    )


@router.get("/api/drive/stats", response_model=DriveStatsResponse)
@router.get("/api/drives/{device_path:path}/stats", response_model=DriveStatsResponse)
async def get_drive_stats(device_path: Optional[str] = None):
    api = _api()
    dev = device_path or api.drive_manager.device_path
    if not dev.startswith("/dev/"):
        dev = f"/dev/{dev}"
    drive = api.drive_manager.get_drive(dev)
    serial = drive.serial_number if drive else None
    stats = await api.job_store.get_drive_stats(dev, serial)
    if drive:
        stats["model"] = drive.model or stats.get("model") or "Optical Drive"
        stats["serial_number"] = drive.serial_number or stats.get("serial_number")
        stats["firmware_revision"] = drive.firmware_revision or stats.get("firmware_revision")
        stats["vendor"] = drive.vendor or stats.get("vendor")
        stats["tower_slot"] = drive.tower_slot
        stats["tray_label"] = drive.tray_label
        stats["state"] = drive.state
        stats["current_disc_label"] = drive.disc_label
        stats["current_read_speed_mult"] = drive.read_speed_multiplier
        stats["current_read_speed_mb"] = drive.read_speed_mb
    return DriveStatsResponse(**stats)


@router.post("/api/drive/eject")
async def eject_drive(req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    api.drive_manager.clear_drive_error(dev)
    api.drive_manager.clear_retry_selection(dev)
    await _cancel_inflight_title_scan(dev)
    if dev in api.active_pipeline_drives or api.ripper.has_active_process(dev):
        await api.ripper.cancel(dev)
    else:
        api.ripper.clear_cancelled(dev)
    success = api.drive_manager.unlock_and_eject(dev)
    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    return {"success": success, "device_path": dev}


@router.post("/api/drive/close")
async def close_drive(req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    api.ripper.clear_cancelled(dev)
    success = api.drive_manager.close_tray(dev)
    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    return {"success": success, "device_path": dev}


@router.get("/api/drive/cleaning-status")
async def get_cleaning_status():
    return _api().cleaning_status


@router.post("/api/drive/clean")
async def start_lens_cleaning(background_tasks: BackgroundTasks, req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    drive = api.drive_manager.get_drive(dev)
    if not drive:
        raise HTTPException(status_code=404, detail=f"Optical drive {dev} not found.")

    if dev in api.active_pipeline_drives:
        raise HTTPException(status_code=400, detail=f"Drive {dev} is currently ripping media.")

    if api.cleaning_status.get(dev, {}).get("status") == "running":
        raise HTTPException(status_code=400, detail=f"Drive {dev} is already running a cleaning cycle.")

    loop = asyncio.get_running_loop()

    def on_progress(pct: int, phase: int, message: str):
        api.cleaning_status[dev] = {
            "device_path": dev,
            "status": "running" if pct < 100 else "completed",
            "progress": pct,
            "phase": phase,
            "message": message,
            "error": None,
            "updated_at": time.time(),
        }
        asyncio.run_coroutine_threadsafe(
            api.broadcast_ws("cleaning_progress", api.cleaning_status[dev]),
            loop,
        )

    async def clean_worker():
        try:
            api.drive_manager.set_drive_busy(dev, True)
            await api.emit_log(f"[{dev}] Starting optical lens cleaning routine...", "info")
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
            await clean_optical_drive_lens(dev, passes=3, progress_callback=on_progress, eject_on_finish=True)
            await api.emit_log(f"[{dev}] Lens cleaning complete. Optical tray ejected.", "ai")
        except Exception as e:
            logger.error("[%s] Lens cleaning failed: %s", dev, e)
            api.cleaning_status[dev] = {
                "device_path": dev,
                "status": "failed",
                "progress": 0,
                "phase": 0,
                "message": f"Cleaning failed: {e}",
                "error": str(e),
                "updated_at": time.time(),
            }
            await api.emit_log(f"[{dev}] Lens cleaning failed: {e}", "error")
            await api.broadcast_ws("cleaning_progress", api.cleaning_status[dev])
        finally:
            api.drive_manager.set_drive_busy(dev, False)
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])

    background_tasks.add_task(clean_worker)
    api.cleaning_status[dev] = {
        "device_path": dev,
        "status": "running",
        "progress": 0,
        "phase": 1,
        "message": "Initializing cleaning cycle...",
        "error": None,
        "updated_at": time.time(),
    }
    return api.cleaning_status[dev]


@router.post("/api/drive/retry")
async def retry_drive_rip(background_tasks: BackgroundTasks, req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    drive = api.drive_manager.get_drive(dev)
    if not drive:
        raise HTTPException(status_code=404, detail=f"Optical drive {dev} not found.")

    api.drive_manager.clear_drive_error(dev)
    await _cancel_inflight_title_scan(dev)
    await api.emit_log(f"[{dev}] Retrying rip for optical drive (requested by user)...", "info")

    st, lbl, dt = api.drive_manager.get_hardware_status(dev)
    if st == DriveState.TRAY_OPEN or drive.state == DriveState.TRAY_OPEN.value:
        await api.emit_log(f"[{dev}] Retracting tray...", "info")
        api.drive_manager.close_tray(dev)
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
        for _ in range(8):
            await asyncio.sleep(2.0)
            st, lbl, dt = api.drive_manager.get_hardware_status(dev)
            if st == DriveState.DISC_DETECTED:
                break

    if st != DriveState.DISC_DETECTED:
        raise HTTPException(status_code=400, detail=f"No disc detected in drive {dev} after closing tray.")

    label = lbl or drive.disc_label or "Disc"
    dtype = dt or drive.disc_type or "DVD"
    drive.disc_label = label
    drive.disc_type = dtype

    if req and req.selected_titles:
        selected_titles = [int(t) for t in req.selected_titles]
        title_backend = req.title_backend
    else:
        selected_titles, title_backend = api.drive_manager.get_retry_selection(dev, label)

    if selected_titles:
        await api.emit_log(
            f"[{dev}] Preserving selective rip title list for '{label}': {selected_titles} (backend={title_backend or 'auto'}).",
            "info",
        )

    api.drive_manager.set_already_ripped(dev, False, None)
    api.drive_manager.set_drive_busy(dev, True)
    background_tasks.add_task(
        api.run_disc_pipeline,
        label,
        dtype,
        dev,
        selected_titles=selected_titles,
        title_backend=title_backend,
    )
    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    return {
        "status": "retrying",
        "device_path": dev,
        "disc_label": label,
        "selected_titles": selected_titles,
    }


@router.post("/api/drive/ignore")
async def ignore_drive_disc(req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    drive = api.drive_manager.get_drive(dev)
    if drive:
        api.drive_manager.set_already_ripped(dev, False, None)
        api.drive_manager.clear_retry_selection(dev)
        await api.emit_log(f"[{dev}] Disc '{drive.disc_label}' notification dismissed by user.", "info")
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
        await api.broadcast_ws("drive_status", drive.model_dump())
    return {"status": "ignored", "device_path": dev}


@router.post("/api/drive/quality-profile")
async def set_drive_quality_profile(req: DriveProfileOverrideRequest):
    """Sets a manual quality profile override for a specific optical drive bay."""
    api = _api()
    drive = api.drive_manager.get_drive(req.device_path)
    if not drive:
        raise HTTPException(status_code=404, detail=f"Drive {req.device_path} not found")

    api.drive_manager.set_profile_override(req.device_path, req.profile_id)
    updated_drive = api.drive_manager.get_drive(req.device_path)

    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])

    if updated_drive and updated_drive.active_job_id:
        try:
            await api.job_store.update_job(
                updated_drive.active_job_id,
                active_profile=updated_drive.active_profile,
            )
        except Exception:
            pass
        try:
            await api.broadcast_ws(
                "transcode_queue_update",
                [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
            )
        except Exception:
            pass

    prof_label = updated_drive.active_profile if (updated_drive and updated_drive.active_profile) else "auto"
    await api.emit_log(
        f"[{req.device_path}] Quality profile set to '{prof_label}' for disc '{updated_drive.disc_label if updated_drive else 'disc'}'.",
        "info",
    )
    return {
        "status": "ok",
        "device_path": req.device_path,
        "active_profile": updated_drive.active_profile if updated_drive else None,
    }


@router.post("/api/drive/label")
async def update_drive_label(req: DriveLabelUpdateRequest):
    """Sets or clears a custom 1-2 character tray label for a specific optical drive."""
    api = _api()
    drive = api.drive_manager.get_drive(req.device_path)
    if not drive:
        raise HTTPException(status_code=404, detail=f"Optical drive {req.device_path} not found")

    cleaned_label = api.drive_manager.set_drive_label(req.device_path, req.tray_label)

    if not hasattr(api.settings, "drive_labels") or api.settings.drive_labels is None:
        api.settings.drive_labels = {}
    if cleaned_label:
        api.settings.drive_labels[req.device_path] = cleaned_label
        if drive.serial_number:
            api.settings.drive_labels[drive.serial_number] = cleaned_label
    else:
        api.settings.drive_labels.pop(req.device_path, None)
        if drive.serial_number:
            api.settings.drive_labels.pop(drive.serial_number, None)
    api.save_settings(api.settings)

    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    await api.broadcast_ws("drive_status", drive.model_dump())
    lbl_str = f"'{cleaned_label}'" if cleaned_label else "Default"
    await api.emit_log(f"[{req.device_path}] Optical drive tray label set to {lbl_str}.", "info")
    return {"status": "ok", "device_path": req.device_path, "tray_label": cleaned_label}


@router.post("/api/drives/order")
async def update_drive_order(req: DriveOrderUpdateRequest):
    """Persists preferred display ordering of optical drive cards (canonicalizing to serial_number when available)."""
    api = _api()
    active_by_path = {d.device_path: d for d in api.drive_manager.get_drives()}
    resolved: list[str] = []
    for raw in req.order or []:
        val = (raw or "").strip()
        if not val:
            continue
        drv = active_by_path.get(val)
        if drv and drv.serial_number:
            resolved.append(drv.serial_number)
        else:
            resolved.append(val)

    cleaned = api.drive_manager.set_drive_order(resolved)
    api.settings.drive_order = cleaned
    api.save_settings(api.settings)

    sorted_drives = api.drive_manager.get_drives()
    serialized = [d.model_dump() for d in sorted_drives]
    await api.broadcast_ws("drives_update", serialized)
    return {"status": "ok", "drive_order": cleaned, "drives": serialized}


@router.get("/api/drive/titles")
async def scan_drive_titles(device_path: Optional[str] = None):
    """Scans titles on an inserted optical disc so the user can choose specific titles to rip."""
    api = _api()
    dev = device_path or api.drive_manager.device_path
    drive = api.drive_manager.get_drive(dev)

    if dev in api.active_pipeline_drives or (drive and drive.state == DriveState.BUSY.value):
        raise HTTPException(status_code=409, detail=f"Optical drive {dev} is currently busy ripping.")

    state = DriveState(drive.state) if drive else None
    label = drive.disc_label if drive else None
    dtype = drive.disc_type if drive else None

    if not drive or state != DriveState.DISC_DETECTED or not label:
        st, lbl, dt = api.drive_manager.get_hardware_status(dev)
        if st != DriveState.DISC_DETECTED or not lbl:
            raise HTTPException(status_code=400, detail=f"No disc detected in optical drive {dev}.")
        label = lbl
        dtype = dt

    existing = _INFLIGHT_TITLE_SCANS.get(dev)
    if existing is not None and not existing.done():
        logger.info("Coalescing concurrent title scan request on %s with in-flight scan.", dev)
        return await asyncio.shield(existing)

    async def _run_scan() -> dict:
        dtype_norm = (dtype or "DVD").upper()
        min_sec = getattr(api.settings, "min_title_length_seconds", 120)
        needs_makemkv_for_dvd = (
            dtype_norm not in ("BD", "4K", "BLURAY", "UHD")
            and hasattr(api.transcoder, "salvage_ripper")
            and api.transcoder.salvage_ripper._needs_scsi_css_unlock(dev)
        )

        titles: list[dict] = []
        if dtype_norm in ("BD", "4K", "BLURAY", "UHD") or needs_makemkv_for_dvd:
            backend = "makemkv"
            info = await api.ripper.get_disc_info(dev, min_length_seconds=min_sec)
            for idx, t in enumerate(info.get("titles") or []):
                t_index = t.get("index")
                if t_index is None:
                    t_index = idx
                dur_s = int(t.get("duration_seconds") or 0)
                if not dur_s and t.get("duration"):
                    m_dur = re.match(r'^(\d+):(\d+)(?::(\d+))?$', str(t["duration"]))
                    if m_dur:
                        if m_dur.group(3) is not None:
                            dur_s = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + int(m_dur.group(3))
                        else:
                            dur_s = int(m_dur.group(1)) * 60 + int(m_dur.group(2))
                ch_val = t.get("chapters")
                try:
                    chapters_int = int(ch_val) if ch_val is not None else None
                except (TypeError, ValueError):
                    chapters_int = None
                titles.append({
                    "index": int(t_index),
                    "name": t.get("name") or f"Title {t_index}",
                    "duration_seconds": dur_s,
                    "chapters": chapters_int,
                    "size": t.get("size"),
                    "source_file": t.get("source_file"),
                    "filename": t.get("filename"),
                    "is_play_all": False,
                })

        if not titles and dtype_norm not in ("BD", "4K", "BLURAY", "UHD"):
            if needs_makemkv_for_dvd:
                logger.warning("MakeMKV title scan returned 0 titles on %s; falling back to lsdvd/HandBrake scan.", dev)
            backend = "handbrake"
            scanned = await api.transcoder.scan_dvd_titles_fast(dev, min_duration_sec=min_sec)
            if not scanned:
                api.drive_manager.ensure_dvd_region(dev, 1)
                scanned = await api.transcoder.scan_dvd_titles(
                    dev,
                    min_duration_sec=min_sec,
                    force_no_dvdnav=True,
                    disc_type=dtype,
                )
            for t in scanned:
                if t.get("index") is None:
                    continue
                titles.append({
                    "index": int(t["index"]),
                    "name": t.get("name") or f"Title {t['index']}",
                    "duration_seconds": int(t.get("duration_seconds") or 0),
                    "chapters": t.get("chapters"),
                    "audio_tracks": t.get("audio_tracks"),
                    "subtitle_tracks": t.get("subtitle_tracks"),
                    "no_dvdnav": bool(t.get("no_dvdnav", True)),
                    "is_play_all": False,
                })

        # Annotate likely TV 'Play All' compilation titles so users can skip them easily
        if len(titles) >= 3:
            durs = sorted(t["duration_seconds"] for t in titles if t["duration_seconds"] > 0)
            if len(durs) >= 3:
                max_dur = durs[-1]
                others = durs[:-1]
                median_other = others[len(others) // 2]
                if max_dur >= max(2400, median_other * 2.5):
                    sum_others = sum(others)
                    ep_cluster = [d for d in others if median_other > 0 and abs(d - median_other) <= 0.35 * median_other]
                    sum_eps = sum(ep_cluster) if len(ep_cluster) >= 2 else 0
                    matches_all = sum_others > 0 and abs(max_dur - sum_others) <= 0.15 * sum_others
                    matches_eps = sum_eps > 0 and abs(max_dur - sum_eps) <= 0.15 * sum_eps
                    if matches_all or matches_eps:
                        for t in titles:
                            if t["duration_seconds"] == max_dur:
                                t["is_play_all"] = True
                                break

        history_meta = await annotate_titles_with_rip_history(api, label, titles)

        return {
            "device_path": dev,
            "disc_label": label,
            "disc_type": dtype or "DVD",
            "backend": backend,
            "has_prior_rip": history_meta["has_prior_rip"],
            "missing_count": history_meta["missing_count"],
            "prior_job_id": history_meta["prior_job_id"],
            "titles": titles,
        }

    task = asyncio.create_task(_run_scan())
    _INFLIGHT_TITLE_SCANS[dev] = task

    def _cleanup(done_task: asyncio.Task) -> None:
        if _INFLIGHT_TITLE_SCANS.get(dev) is done_task:
            _INFLIGHT_TITLE_SCANS.pop(dev, None)

    task.add_done_callback(_cleanup)
    return await asyncio.shield(task)


@router.post("/api/rip/start")
async def manual_start_rip(background_tasks: BackgroundTasks, req: Optional[DriveActionRequest] = None):
    api = _api()
    dev = req.device_path if req and req.device_path else api.drive_manager.device_path
    await _cancel_inflight_title_scan(dev)
    drive = api.drive_manager.get_drive(dev)

    state = DriveState(drive.state) if drive else None
    label = drive.disc_label if drive else None
    dtype = drive.disc_type if drive else None

    if not drive or state != DriveState.DISC_DETECTED or not label:
        st, lbl, dt = api.drive_manager.get_hardware_status(dev)
        if st != DriveState.DISC_DETECTED or not lbl:
            raise HTTPException(status_code=400, detail=f"No disc detected in optical drive {dev}.")
        label = lbl
        dtype = dt

    selected_titles = req.selected_titles if req else None
    title_backend = req.title_backend if req else None

    api.drive_manager.clear_drive_error(dev)
    api.drive_manager.set_already_ripped(dev, False, None)
    if selected_titles:
        api.drive_manager.set_retry_selection(dev, label, selected_titles, title_backend)
    else:
        api.drive_manager.clear_retry_selection(dev)
    api.drive_manager.set_drive_busy(dev, True)
    background_tasks.add_task(
        api.run_disc_pipeline,
        label,
        dtype or "DVD",
        dev,
        selected_titles=selected_titles,
        title_backend=title_backend,
    )
    return {
        "status": "started",
        "disc_label": label,
        "device_path": dev,
        "selected_titles": selected_titles,
    }


def _force_kill_processes(names: tuple[str, ...]) -> None:
    for name in names:
        try:
            subprocess.run(["pkill", "-9", "-x", name], capture_output=True, timeout=5)
        except Exception as e:
            logger.warning("pkill %s failed: %s", name, e)


@router.post("/api/rip/cancel_all")
async def cancel_all_rips(purge_files: bool = True):
    """Cancels all active MakeMKV and HandBrake processes, deletes job files, and unlocks/ejects drives."""
    api = _api()
    await api.emit_log("Cancelling all active rip and transcode processes...", "warning")
    await api.ripper.cancel()
    await api.transcoder.cancel()
    await asyncio.to_thread(_force_kill_processes, ("mpv", "makemkvcon", "HandBrakeCLI"))

    if purge_files:
        await api.emit_log("Purging all staged files and resetting job records...", "warning")
        for sub in ["raw", "transcoded", "thumbnails", "frames"]:
            dir_path = api.settings.staging_dir / sub
            if dir_path.exists():
                for item in dir_path.iterdir():
                    try:
                        if item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                        else:
                            item.unlink(missing_ok=True)
                    except Exception as e:
                        logger.warning("Failed to remove staging item %s: %s", item, e)

        async with api.job_store.get_connection() as db:
            await db.execute("DELETE FROM tracks;")
            await db.execute("DELETE FROM jobs;")
            await db.commit()

    for dev, drive in list(api.drive_manager._drives.items()):
        if drive.state == DriveState.BUSY.value:
            api.drive_manager.set_drive_busy(dev, False)

    await asyncio.gather(*(asyncio.to_thread(api.drive_manager.unlock_and_eject, dev) for dev in list(api.drive_manager._drives.keys())))

    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    await api.broadcast_ws("staging_update", [])
    await api.broadcast_ws("system_log", api._record_system_log("All active rips cancelled and all job files purged.", "warning"))
    return {"status": "cancelled_and_purged"}


@router.post("/api/jobs/resume_raw")
async def resume_raw_rip(background_tasks: BackgroundTasks, folder_name: str, disc_label: str):
    """Processes an already-ripped raw directory in /staging/raw through the Gemini AI pipeline."""
    api = _api()
    raw_dir = api.settings.staging_dir / "raw" / folder_name
    if not raw_dir.exists():
        raise HTTPException(status_code=404, detail=f"Directory {raw_dir} does not exist.")

    job_id = folder_name.split("_")[0] if "_" in folder_name else str(uuid.uuid4())[:8]
    await api.job_store.create_job(job_id, disc_label, "DVD", "staging")
    background_tasks.add_task(api.process_ripped_tracks, job_id, disc_label, "DVD", raw_dir, None)
    return {"status": "resumed", "job_id": job_id, "folder": folder_name}
