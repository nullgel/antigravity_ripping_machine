from contextlib import AsyncExitStack
import asyncio
import inspect
import json
import logging
import os
import re
import shutil
import statistics
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional
from weakref import WeakKeyDictionary

from backend.api.schemas import DriveInfo, TrackResponse
from backend.core.ai_snapshot import build_ai_match_snapshot
from backend.core.drive_manager import (
    CDS_DISC_OK,
    CDS_DRIVE_NOT_READY,
    CDS_NO_DISC,
    CDS_TRAY_OPEN,
    DriveState,
)
from backend.core.ripper import (
    MAKEMKV_META_FILENAME,
    HardwareCSSError,
    PartialExtractionError,
    RipCancelledError,
)
from backend.core.tasks import spawn
from backend.intelligence.play_all_detector import detect_play_all_tracks, filter_protected_skip_indices

logger = logging.getLogger("agrm.pipeline")


def _api():
    from backend.api import main as api_main
    return api_main


def on_drive_changed(drive: DriveInfo, old_state: DriveState, new_state: DriveState):
    api = _api()
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return

    spawn(api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()]))
    spawn(api.broadcast_ws("drive_status", drive.model_dump()))

    if new_state == DriveState.DISC_DETECTED and drive.disc_label:
        spawn(handle_disc_inserted(drive), name=f"disc_inserted:{drive.device_path}")


def _should_prefer_movie_lookup(disc_label: Optional[str], disc_type: Optional[str]) -> bool:
    """Returns True for Blu-ray/4K discs without explicit TV series or multi-disc numbering tokens."""
    dtype = (disc_type or "").strip().upper()
    if not any(tok in dtype for tok in ("BD", "4K", "UHD", "BLURAY")):
        return False
    from backend.intelligence.metadata_fetcher import MetadataFetcher
    return not MetadataFetcher.has_explicit_tv_disc_tokens(disc_label)


async def _check_pre_rip_animated(
    api: Any,
    show_hint: str,
    disc_label: str,
    disc_type: Optional[str],
) -> bool:
    """Checks animation status pre-rip, preferring TMDB Movie lookup on standalone BD/4K discs."""
    fn = api.metadata_fetcher.is_show_animated
    prefer_movie = _should_prefer_movie_lookup(disc_label, disc_type)
    try:
        sig = inspect.signature(fn)
        accepts_kw = "prefer_movie" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_kw = False
    if accepts_kw:
        return bool(await fn(show_hint, prefer_movie=prefer_movie))
    return bool(await fn(show_hint))


async def _identify_and_confirm_drive_title(
    dev: str,
    disc_label: str,
    disc_type: Optional[str],
    drive: Optional[DriveInfo] = None,
    job_id: Optional[str] = None,
    emit_unconfirmed_warning: bool = False,
) -> None:
    """Runs async metadata lookup (TMDB Movie on standalone BD/4K, else TV/Gemini) to detect animation & confirm title."""
    api = _api()
    show_hint, _, _ = api.metadata_fetcher.clean_disc_title(disc_label)
    if not show_hint:
        return
    try:
        prefer_movie = _should_prefer_movie_lookup(disc_label, disc_type)
        movie_confirmed = False
        show_data = None
        is_anim = False

        search_movie_fn = getattr(api.metadata_fetcher, "search_movie", None)
        if prefer_movie and callable(search_movie_fn):
            movie_data = await search_movie_fn(show_hint)
            if isinstance(movie_data, dict) and movie_data.get("title"):
                is_anim = bool(movie_data.get("is_animated"))
                movie_confirmed = True
                cache = getattr(api.metadata_fetcher, "_cache", None)
                if isinstance(cache, dict):
                    cache[f"is_anim_movie_{show_hint.lower().strip()}"] = {"is_animated": is_anim}

        if not movie_confirmed:
            is_anim = await _check_pre_rip_animated(api, show_hint, disc_label, disc_type)
            show_data = await api.metadata_fetcher.search_show(show_hint)
            cache = getattr(api.metadata_fetcher, "_cache", None)
            if isinstance(cache, dict):
                anim_prefix = "is_anim_movie_" if prefer_movie else "is_anim_"
                if is_anim:
                    cache[f"{anim_prefix}{show_hint.lower().strip()}"] = {"is_animated": True}
                elif show_data:
                    cache[f"{anim_prefix}{show_hint.lower().strip()}"] = {"is_animated": bool(show_data.get("is_animated"))}

        real_drv = api.drive_manager.get_drive(dev)
        if real_drv and real_drv.profile_override:
            return
        if real_drv and job_id and real_drv.active_job_id and real_drv.active_job_id != job_id:
            return
        if is_anim:
            anim_prof = "bluray_animation" if "BD" in (disc_type or "").upper() else "dvd_animation"
            if drive:
                drive.active_profile = anim_prof
                drive.profile_confirmed = True
            if real_drv:
                real_drv.active_profile = anim_prof
                real_drv.profile_confirmed = True
            if job_id:
                await api.job_store.update_job(job_id, active_profile=anim_prof)
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
            await api.emit_log(f"[{dev}] Identified '{show_hint}' as Animation -> Auto-selected '{anim_prof}'", "ai")
        elif movie_confirmed or show_data or api.is_title_confirmed(disc_label, disc_type):
            if drive:
                drive.profile_confirmed = True
            if real_drv:
                real_drv.profile_confirmed = True
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
        else:
            if drive:
                drive.profile_confirmed = False
            if real_drv:
                real_drv.profile_confirmed = False
            if emit_unconfirmed_warning:
                await api.emit_log(
                    f"[{dev}] Disc title '{disc_label}' was not automatically confirmed. Applied default fallback profile.",
                    "warning",
                )
            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    except Exception as e:
        logger.debug("[%s] Error in async title identification/confirmation: %s", dev, e)


def _should_skip_label_only_history(device_path: str, disc_label: Optional[str]) -> bool:
    """Returns True when generic labels or physical fingerprinting prevent label-only 'already ripped' false positives."""
    api = _api()
    if api.drive_manager.is_placeholder_disc_label(disc_label):
        return True
    if api.drive_manager.has_distinct_completed_fingerprint(device_path, disc_label):
        return True
    boxset_reg = getattr(api.metadata_fetcher, "boxset_registry", None)
    if boxset_reg and disc_label:
        fp = api.drive_manager.get_disc_fingerprint(device_path, disc_label)
        if fp and boxset_reg.has_fingerprint_override(fp):
            return True
    return False


async def handle_disc_inserted(drive: DriveInfo):
    """Handles newly detected discs: checks if already ripped, prompts or auto-ejects/auto-rips."""
    api = _api()
    dev = drive.device_path
    if dev in api.active_pipeline_drives:
        logger.info("Ignoring duplicate disc insert trigger for active drive %s", dev)
        return

    if drive.last_error:
        logger.info("[%s] Optical drive has active error ('%s'); pausing auto-rip awaiting user action.", dev, drive.last_error)
        return

    # 1. Check physical disc fingerprint (prevents auto-closing drives from re-ripping the same physical disc)
    fp_match = api.drive_manager.get_completed_disc_match(dev, drive.disc_label)
    if fp_match:
        api.drive_manager.set_already_ripped(dev, True, fp_match)
        await api.emit_log(
            f"[{dev}] Same physical disc '{drive.disc_label}' detected after tray close "
            f"(fingerprint {fp_match.get('fingerprint')}, job {fp_match.get('job_id')}). "
            f"Skipping duplicate auto-rip (Awaiting user action: Eject / Re-rip / Ignore).",
            "warning",
        )
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
        await api.broadcast_ws("drive_status", drive.model_dump())
        return

    # Check if this disc's show is marked for re-ripping
    show_hint, _, _ = api.metadata_fetcher.clean_disc_title(drive.disc_label)

    # Immediate async check for Animation genre & title confirmation at disc insertion
    if show_hint and not drive.profile_override:
        await _identify_and_confirm_drive_title(
            dev,
            drive.disc_label,
            drive.disc_type,
            drive=drive,
            emit_unconfirmed_warning=True,
        )

    is_show_allowed = False
    if api.settings.allowed_rerip_series and show_hint:
        norm_show = re.sub(r'[^a-z0-9]', '', show_hint.lower())
        for allowed in api.settings.allowed_rerip_series:
            norm_allowed = re.sub(r'[^a-z0-9]', '', (allowed or '').lower())
            if norm_allowed and (norm_allowed == norm_show or norm_allowed in norm_show or norm_show in norm_allowed):
                is_show_allowed = True
                break

    # Check database to see if this disc label was previously ripped / staged / exported
    history = None
    if not is_show_allowed and not _should_skip_label_only_history(dev, drive.disc_label):
        history = await api.job_store.get_disc_history(drive.disc_label, api.settings.allowed_rerip_series)
    if not is_show_allowed and history and history.get("track_count", 0) > 0:
        api.drive_manager.set_already_ripped(dev, True, history)
        tracks_summary = f"{history.get('track_count')} track(s)"
        if history.get("canonical_show"):
            ep_info = f": {history['canonical_show']}"
            if history.get("canonical_season"):
                ep_info += f" S{history['canonical_season']:02d}"
            tracks_summary += ep_info

        await api.emit_log(
            f"[{dev}] Disc '{drive.disc_label}' was previously ripped ({tracks_summary}). "
            f"Pausing auto-rip (Awaiting user action: Eject / Re-rip / Ignore).",
            "warning",
        )
        if api.settings.auto_eject_already_ripped:
            await api.emit_log(f"[{dev}] Auto-ejecting already-ripped disc '{drive.disc_label}'...", "info")
            api.drive_manager.unlock_and_eject(dev)

        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
        await api.broadcast_ws("drive_status", drive.model_dump())
        return

    if is_show_allowed and history:
        await api.emit_log(
            f"[{dev}] Disc '{drive.disc_label}' ({show_hint}) is marked for re-ripping. Bypassing 'already ripped' lock.",
            "info",
        )

    # If new disc and auto-rip enabled, start ingestion pipeline
    if api.settings.auto_rip_on_insert:
        if drive.state != DriveState.BUSY.value:
            api.drive_manager.set_drive_busy(dev, True)
            spawn(run_disc_pipeline(drive.disc_label, drive.disc_type or "DVD", dev), name=f"pipeline:{dev}")


def _is_drive_ejected(dev: str) -> bool:
    """Returns True when a drive tray was recently ejected or physically reports open/empty."""
    api = _api()
    cooldown = api.drive_manager._eject_cooldown.get(dev, 0)
    if time.time() < cooldown:
        return True
    drv = api.drive_manager.get_drive(dev)
    cached_label = (drv.disc_label if drv and drv.disc_label else None) or "DISC"
    cached_type = (drv.disc_type if drv and drv.disc_type else None) or "DVD"
    try:
        hw_st, _, _ = api.drive_manager.get_hardware_status(
            dev, cached_label=cached_label, cached_type=cached_type
        )
    except TypeError:
        hw_st, _, _ = api.drive_manager.get_hardware_status(dev)
    return hw_st in (DriveState.TRAY_OPEN, DriveState.EMPTY)


async def _wait_for_drive_ready(
    api: Any,
    dev: str,
    timeout_s: float = 15.0,
    poll_s: float = 1.0,
) -> bool:
    """Waits up to timeout_s for an optical drive to transition out of CDS_DRIVE_NOT_READY."""
    get_status = getattr(api.drive_manager, "get_drive_ioctl_status", None)
    if not callable(get_status):
        return True
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        status = get_status(dev)
        if status is None or status == CDS_DISC_OK:
            return True
        if status in (CDS_TRAY_OPEN, CDS_NO_DISC):
            return False
        if status != CDS_DRIVE_NOT_READY or time.monotonic() >= deadline:
            return status == CDS_DISC_OK
        await asyncio.sleep(poll_s)


def _is_movie_extra_track(
    canonical_show: Optional[str],
    canonical_title: Optional[str],
    reasoning: Optional[str] = None,
) -> bool:
    """Returns True when a movie track is a bonus extra, featurette, or alternate cut rather than the main feature."""
    c_title = (canonical_title or "").strip()
    c_show = (canonical_show or "").strip()
    r_low = (reasoning or "").lower()

    if any(k in r_low for k in ("duplicate cut", "identical thumbnail")):
        return True

    extra_keywords = (
        "Duplicate / Alternate Cut",
        "Special Feature",
        "Alternate Cut",
        "Behind the Scenes",
        "Featurette",
        "Deleted",
        "Bonus",
    )
    if any(k in c_title for k in extra_keywords):
        return True

    if not c_title:
        return False

    t_low = c_title.lower()
    s_low = c_show.lower()
    if t_low in ("movie", "main feature", "main feature film", "feature film"):
        return False
    if s_low and t_low == s_low:
        return False
    if any(k in r_low for k in ("main feature", "theatrical running time", "feature presentation")):
        return False

    return bool(s_low)


def _resolve_ai_match_classification(match_obj, season_hint: Optional[int], exclude_extras: bool) -> dict:
    """Normalizes media type, episode/season, extra flag, and staging status for a Gemini track match."""
    is_movie = getattr(match_obj, "media_type", "tv") == "movie"
    target_year = getattr(match_obj, "year", None)
    ep_title = getattr(match_obj, "episode_title", None) or ""
    if is_movie:
        is_extra = _is_movie_extra_track(
            getattr(match_obj, "show_title", None),
            ep_title,
            getattr(match_obj, "reasoning", None),
        )
        return {
            "is_movie": True,
            "is_play_all": False,
            "is_extra": is_extra,
            "status": "ignored" if (is_extra and exclude_extras) else "staged",
            "season": None,
            "episode": None,
            "media_type": "movie",
            "year": target_year,
        }

    is_play_all = any(k in ep_title for k in ("Play All", "Compilation"))
    is_extra = (getattr(match_obj, "episode", None) is None and not is_play_all) or ("Special Feature" in ep_title)
    return {
        "is_movie": False,
        "is_play_all": is_play_all,
        "is_extra": is_extra,
        "status": "ignored" if (is_extra and exclude_extras) or is_play_all else "staged",
        "season": getattr(match_obj, "season", None) or season_hint or 1,
        "episode": getattr(match_obj, "episode", None),
        "media_type": "tv",
        "year": target_year,
    }


async def _auto_ai_match_transcoded_track(
    *,
    api: Any,
    job_id: str,
    track_id: str,
    actual_track_idx: int,
    raw_filename: str,
    dur: int,
    disc_label: str,
    show_hint: str,
    season_hint: Optional[int],
    show_year: Optional[int],
    boxset_matched: bool,
    triage_plan: Any,
    canonical_eps: list[dict],
    frames: list[Path],
    subtitles: str,
    dev_tag: str,
    collision_context: Optional[str] = None,
) -> dict[str, Any]:
    """Runs Gemini per-track matching under caller coordination and snaps TV results to catalog."""
    from backend.services.reidentifier import (
        _callable_accepts_kwarg,
        _exclude_split_parent_tracks,
        _filter_catalog_for_season_override,
        _format_claimed_episode,
        _format_ep_log_tag,
        _has_explicit_season_in_label,
        _is_unidentified_placeholder_track,
        _load_owned_library_context,
        _snap_candidate_to_canonical,
    )

    is_movie_disc = bool(getattr(triage_plan, "is_movie_disc", False))
    explicit_season = (
        None
        if is_movie_disc
        else (
            season_hint
            if (_has_explicit_season_in_label(disc_label) or boxset_matched)
            else None
        )
    )
    eval_canonical_eps = [] if is_movie_disc else _filter_catalog_for_season_override(
        list(canonical_eps or []), explicit_season
    )

    sibling_tracks = _exclude_split_parent_tracks(await api.job_store.get_tracks_for_job(job_id))
    identified_siblings = sorted(
        (
            tr for tr in sibling_tracks
            if tr.get("id") != track_id
            and not _is_unidentified_placeholder_track(tr)
            and (tr.get("canonical_episode") is not None or tr.get("media_type") == "movie")
        ),
        key=lambda tr: int(tr.get("track_index") or 0),
    )
    already_claimed = [
        claimed
        for tr in identified_siblings
        if (claimed := _format_claimed_episode(tr, explicit_season))
    ]
    eff_show_hint = show_hint
    if not is_movie_disc and not eval_canonical_eps:
        sibling_show = next(
            (tr.get("canonical_show") for tr in identified_siblings if tr.get("canonical_show")),
            None,
        )
        if sibling_show:
            eff_show_hint = sibling_show

    _, library_summary = await _load_owned_library_context(
        [eff_show_hint, show_hint],
        eval_canonical_eps,
        exclude_job_id=job_id,
    )
    model_name = (
        getattr(api.gemini_matcher, "model_name", None)
        or getattr(api.settings, "gemini_model", "gemini")
    )
    await api.emit_log(
        f"{dev_tag}Auto AI match ({model_name}): analyzing Track #{actual_track_idx+1} "
        f"('{raw_filename}', {len(frames)} frame(s))...",
        "ai",
    )

    track_kwargs: dict[str, Any] = {
        "show_hint": eff_show_hint,
        "season_hint": explicit_season,
        "track_index": actual_track_idx,
        "duration_seconds": dur,
        "subtitles_sample": subtitles,
        "title_card_images": frames,
        "canonical_episodes": eval_canonical_eps,
        "raw_filename": raw_filename,
        "already_claimed_episodes": already_claimed or None,
    }
    if library_summary and _callable_accepts_kwarg(api.gemini_matcher.match_track, "already_in_library"):
        track_kwargs["already_in_library"] = library_summary
    if collision_context and _callable_accepts_kwarg(api.gemini_matcher.match_track, "collision_context"):
        track_kwargs["collision_context"] = collision_context

    match = await api.gemini_matcher.match_track(**track_kwargs)
    classified = _resolve_ai_match_classification(match, explicit_season, api.settings.exclude_extras)
    if (
        not eval_canonical_eps
        and classified["media_type"] == "tv"
        and getattr(match, "show_title", None)
        and len(match.show_title.strip()) >= 3
    ):
        eval_canonical_eps = await api.metadata_fetcher.get_canonical_episodes(match.show_title.strip(), None)
        eval_canonical_eps = _filter_catalog_for_season_override(eval_canonical_eps, explicit_season)

    candidate = {
        "show": match.show_title,
        "season": classified["season"],
        "episode": classified["episode"],
        "title": match.episode_title,
        "second_episode": getattr(match, "second_episode", None),
        "second_title": getattr(match, "second_title", None),
        "media_type": classified["media_type"],
        "year": classified["year"] or show_year,
        "confidence": float(getattr(match, "confidence", 0.0) or 0.0),
        "reasoning": getattr(match, "reasoning", None),
    }
    _snap_candidate_to_canonical(candidate, eval_canonical_eps, season_hint)

    if classified["media_type"] == "movie":
        is_extra = classified["is_extra"]
    else:
        is_extra = candidate["episode"] is None or (
            bool(candidate["title"]) and "Special Feature" in str(candidate["title"])
        )

    ep_tag = _format_ep_log_tag(
        is_movie=classified["is_movie"],
        season=candidate["season"],
        episode=candidate["episode"],
        second_episode=candidate["second_episode"],
        year=candidate["year"],
        is_play_all=classified["is_play_all"],
    )
    await api.emit_log(
        f"{dev_tag}Auto AI matched Track {actual_track_idx+1}: {candidate['show']} {ep_tag} - "
        f"'{candidate['title']}' (Confidence: {candidate['confidence']*100:.0f}%)",
        "ai",
    )
    return {
        **candidate,
        "is_extra": is_extra,
        "canonical_eps": eval_canonical_eps,
    }


_CONCRETE_EVIDENCE_MARKERS = (
    "frame",
    "subtitle",
    "dialogue",
    "title card",
    "scene",
    "depict",
    "shows ",
    "showing ",
    "mentions ",
    "referencing ",
)
_POSITIONAL_GUESS_MARKERS = (
    "corresponds to",
    "placement on the disc",
    "track index",
    "sequential",
    "process of elimination",
)


def _collision_anchor_score(track: dict) -> tuple[int, int, float, int]:
    """Ranks colliding TV tracks so concrete visual/dialogue evidence beats positional guesses."""
    reasoning_low = str(track.get("reasoning") or "").lower()
    has_concrete = any(marker in reasoning_low for marker in _CONCRETE_EVIDENCE_MARKERS)
    positional_only = (not has_concrete) and any(
        marker in reasoning_low for marker in _POSITIONAL_GUESS_MARKERS
    )
    confidence = float(track.get("confidence") or 0.0)
    track_idx = int(track.get("track_index") or 0)
    return (1 if has_concrete else 0, 0 if positional_only else 1, confidence, -track_idx)


_AUTO_AI_DISC_LOCKS: WeakKeyDictionary = WeakKeyDictionary()


def _get_auto_ai_disc_lock() -> asyncio.Lock:
    """Returns a per-event-loop lock that serializes post-disc Auto AI matches across concurrent drives."""
    loop = asyncio.get_running_loop()
    lock = _AUTO_AI_DISC_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _AUTO_AI_DISC_LOCKS[loop] = lock
    return lock


def _resolve_expected_episode_duration(
    match_season: Optional[int],
    match_episode: Optional[int],
    *catalogs: list[dict],
    default_seconds: int = 2700,
) -> int:
    """Resolves expected episode duration (seconds) from catalog episode runtime or show median runtime."""
    if match_episode:
        for catalog in catalogs:
            if not catalog:
                continue
            matched_meta = next(
                (
                    e for e in catalog
                    if e.get("season", match_season) == match_season and e.get("episode") == match_episode
                ),
                None,
            )
            if matched_meta and (matched_meta.get("runtime") or 0) > 0:
                return int(matched_meta["runtime"]) * 60

    season_runtimes: list[int] = []
    all_runtimes: list[int] = []
    for catalog in catalogs:
        for e in catalog or ():
            rt = e.get("runtime") or 0
            if rt > 0:
                rt_int = int(rt)
                all_runtimes.append(rt_int)
                if match_season is not None and e.get("season") == match_season:
                    season_runtimes.append(rt_int)
    if season_runtimes:
        return int(round(statistics.median(season_runtimes))) * 60
    if all_runtimes:
        return int(round(statistics.median(all_runtimes))) * 60
    return default_seconds


async def _run_post_transcode_auto_ai_disc_match(
    *,
    api: Any,
    job_id: str,
    disc_label: str,
    show_hint: str,
    season_hint: Optional[int],
    show_year: Optional[int],
    show_meta: Optional[dict],
    boxset_matched: bool,
    boxset_track_ids: set[str],
    triage_plan: Any,
    canonical_eps: list[dict],
    is_selective: bool,
    is_anim: bool,
    effective_disc_type: str,
    dev_tag: str,
) -> int:
    """Runs Gemini AI matching across all transcoded tracks on a disc in track order."""
    if (
        getattr(api.settings, "auto_ai_match_after_transcode", False) is not True
        or boxset_matched
        or not getattr(api.settings, "gemini_api_key", "")
        or getattr(api, "gemini_matcher", None) is None
    ):
        return 0

    from backend.intelligence.matcher_validator import deduplicate_and_validate_disc_tracks
    from backend.services.reidentifier import (
        _callable_accepts_kwarg,
        _exclude_split_parent_tracks,
        _filter_catalog_for_season_override,
        _format_ep_log_tag,
        _has_explicit_season_in_label,
        _load_owned_library_context,
        _make_dynamic_catalog_resolver,
        _prepare_ai_batch_inputs,
        _resolve_canonical_episodes_for_disc,
        _run_disc_collision_reconciliation_pass,
        _run_disc_season_coherence_pass,
        _snap_candidate_to_canonical,
    )

    async with _get_auto_ai_disc_lock():
        job_tracks = _exclude_split_parent_tracks(await api.job_store.get_tracks_for_job(job_id))
        eligible_tracks = sorted(
            (
                tr for tr in job_tracks
                if tr.get("status") in ("staged", "identified")
                and tr.get("id") not in boxset_track_ids
                and (tr.get("transcode_path") or tr.get("raw_path"))
                and Path(tr.get("transcode_path") or tr["raw_path"]).exists()
            ),
            key=lambda tr: int(tr.get("track_index") or 0),
        )
        if not eligible_tracks:
            return 0

        is_movie_disc = bool(getattr(triage_plan, "is_movie_disc", False))
        explicit_season = (
            None
            if is_movie_disc
            else (
                season_hint
                if _has_explicit_season_in_label(disc_label)
                else None
            )
        )
        eff_show_hint = show_hint
        resolved_canonical_eps = list(canonical_eps or [])
        if not is_movie_disc and not resolved_canonical_eps:
            eff_show_hint, resolved_canonical_eps = await _resolve_canonical_episodes_for_disc(
                show_hint, eligible_tracks
            )
        eval_canonical_eps = (
            []
            if is_movie_disc
            else _filter_catalog_for_season_override(resolved_canonical_eps, explicit_season)
        )

        show_names = [eff_show_hint, show_hint] + [
            str(t.get("canonical_show") or "") for t in eligible_tracks if t.get("canonical_show")
        ]
        owned_eps, library_summary = await _load_owned_library_context(
            show_names,
            eval_canonical_eps,
            exclude_job_id=job_id,
        )
        batch_inputs = await _prepare_ai_batch_inputs(eligible_tracks)
        model_name = (
            getattr(api.gemini_matcher, "model_name", None)
            or getattr(api.settings, "gemini_model", "gemini")
        )
        await api.emit_log(
            f"{dev_tag}Auto AI match ({model_name}): analyzing {len(eligible_tracks)} transcoded track(s) in disc order for '{disc_label}'...",
            "ai",
        )

        try:
            batch_fn = getattr(api.gemini_matcher, "match_tracks_batch", None)
            if callable(batch_fn):
                match_kwargs: dict[str, Any] = {
                    "show_hint": eff_show_hint,
                    "season_hint": explicit_season,
                    "tracks": batch_inputs,
                    "canonical_episodes": eval_canonical_eps,
                }
                if library_summary and _callable_accepts_kwarg(batch_fn, "already_in_library"):
                    match_kwargs["already_in_library"] = library_summary
                if not eval_canonical_eps and _callable_accepts_kwarg(batch_fn, "catalog_resolver"):
                    match_kwargs["catalog_resolver"] = _make_dynamic_catalog_resolver(eval_canonical_eps)
                ai_results = await batch_fn(**match_kwargs)
            else:
                ai_results = []
                already_claimed: list[str] = []
                accepts_lib = bool(library_summary) and _callable_accepts_kwarg(api.gemini_matcher.match_track, "already_in_library")
                for tr, inp in zip(eligible_tracks, batch_inputs):
                    images = list(inp.get("title_card_images") or [])
                    if not images and inp.get("thumbnail_path") and Path(inp["thumbnail_path"]).exists():
                        images = [Path(inp["thumbnail_path"])]
                    track_kwargs: dict[str, Any] = {
                        "show_hint": eff_show_hint,
                        "season_hint": explicit_season,
                        "track_index": int(inp["track_index"]),
                        "duration_seconds": int(inp["duration_seconds"]),
                        "subtitles_sample": inp.get("subtitles_sample") or "",
                        "title_card_images": images,
                        "canonical_episodes": eval_canonical_eps,
                        "raw_filename": inp.get("raw_filename") or "",
                        "already_claimed_episodes": already_claimed or None,
                    }
                    if accepts_lib:
                        track_kwargs["already_in_library"] = library_summary
                    res = await api.gemini_matcher.match_track(**track_kwargs)
                    res.track_id = tr["id"]
                    ai_results.append(res)
                    if (
                        not eval_canonical_eps
                        and getattr(res, "media_type", "tv") == "tv"
                        and getattr(res, "show_title", None)
                        and len(res.show_title.strip()) >= 3
                    ):
                        fetched = await api.metadata_fetcher.get_canonical_episodes(res.show_title.strip(), None)
                        eval_canonical_eps.extend(_filter_catalog_for_season_override(fetched, explicit_season))
                    if getattr(res, "media_type", "tv") != "movie" and getattr(res, "episode", None) is not None:
                        s_val = int(getattr(res, "season", None) or explicit_season or 1)
                        ep_tag = f"S{s_val:02d}E{int(res.episode):02d}"
                        if getattr(res, "second_episode", None) is not None:
                            ep_tag += f"-E{int(res.second_episode):02d}"
                        already_claimed.append(
                            f"{ep_tag}: '{getattr(res, 'episode_title', '')}' (Track #{int(inp['track_index']) + 1})"
                        )

            effective_season_hint = explicit_season
            if not is_movie_disc:
                ai_results, effective_season_hint = await _run_disc_season_coherence_pass(
                    disc_label=disc_label,
                    show_hint=eff_show_hint,
                    ai_eval_tracks=eligible_tracks,
                    batch_inputs=batch_inputs,
                    ai_results=ai_results,
                    canonical_eps=eval_canonical_eps,
                    owned_eps=owned_eps,
                    library_summary=library_summary,
                    season_hint=explicit_season,
                )
                ai_results = await _run_disc_collision_reconciliation_pass(
                    disc_label=disc_label,
                    show_hint=eff_show_hint,
                    ai_eval_tracks=eligible_tracks,
                    batch_inputs=batch_inputs,
                    ai_results=ai_results,
                    canonical_eps=eval_canonical_eps,
                    owned_eps=owned_eps,
                    library_summary=library_summary,
                    season_hint=effective_season_hint,
                )
        except Exception as ai_err:
            await api.emit_log(
                f"{dev_tag}Auto AI disc match failed for '{disc_label}': {ai_err}. Keeping initial staged assignments.",
                "warning",
            )
            return 0

        forced_s = (
            effective_season_hint
            if (not is_movie_disc and effective_season_hint != explicit_season)
            else None
        )
        snap_catalog = _filter_catalog_for_season_override(eval_canonical_eps, forced_s)
        tracks_by_id = {tr["id"]: tr for tr in eligible_tracks}
        candidates = []
        for idx, res in enumerate(ai_results):
            tid = getattr(res, "track_id", None) or (eligible_tracks[idx]["id"] if idx < len(eligible_tracks) else None)
            if not tid or tid not in tracks_by_id:
                continue
            classified = _resolve_ai_match_classification(res, effective_season_hint, api.settings.exclude_extras)
            resolved_season = classified["season"]
            if forced_s is not None and classified["media_type"] != "movie" and classified["episode"] is not None:
                resolved_season = forced_s
            cand = {
                "track_id": tid,
                "show": res.show_title,
                "season": resolved_season,
                "episode": classified["episode"],
                "title": res.episode_title,
                "second_episode": res.second_episode,
                "second_title": res.second_title,
                "media_type": classified["media_type"],
                "year": classified["year"],
                "confidence": res.confidence,
                "reasoning": res.reasoning,
                "status": classified["status"],
            }
            _snap_candidate_to_canonical(cand, snap_catalog, effective_season_hint)
            candidates.append(cand)

        validated = deduplicate_and_validate_disc_tracks(
            eligible_tracks, candidates, api.settings.exclude_extras
        )
        updated_count = 0
        year_cache: dict[str, Optional[int]] = {}
        for item in validated:
            tid = item["track_id"]
            tr = tracks_by_id.get(tid)
            if not tr:
                continue
            t_idx = int(tr.get("track_index") or 0)
            dur = int(tr.get("duration_seconds") or 0)
            is_salvaged_track = bool(tr.get("is_salvaged"))
            processed_file = Path(tr.get("transcode_path") or tr["raw_path"])
            match_show = item["show"]
            match_season = item["season"]
            match_episode = item["episode"]
            match_title = item["title"]
            second_ep = item.get("second_episode")
            second_title = item.get("second_title")
            match_media_type = item.get("media_type") or "tv"
            match_confidence = float(item.get("confidence") or 0.0)
            match_reasoning = item.get("reasoning") or ""
            if match_media_type == "movie":
                is_extra = _is_movie_extra_track(match_show, match_title, match_reasoning)
            else:
                is_extra = (match_episode is None) or (bool(match_title) and "Special Feature" in match_title)

            track_year = item.get("year") if (match_media_type == "movie" and item.get("year")) else show_year
            if (
                match_media_type == "tv"
                and match_show
                and (not show_meta or (show_meta.get("title") or "").lower() != match_show.lower())
            ):
                if match_show.lower() not in year_cache:
                    resolved_meta = await api.metadata_fetcher.search_show(match_show)
                    year_cache[match_show.lower()] = (resolved_meta or {}).get("year")
                if year_cache[match_show.lower()]:
                    track_year = year_cache[match_show.lower()]

            if is_extra and api.settings.exclude_extras and not is_selective:
                ai_snapshot_ignored = build_ai_match_snapshot(
                    canonical_show=match_show,
                    canonical_season=match_season,
                    canonical_episode=None,
                    canonical_title=match_title,
                    media_type=match_media_type,
                    year=track_year,
                    confidence=match_confidence,
                    reasoning=match_reasoning,
                    status="ignored",
                )
                await api.job_store.update_track(
                    tid,
                    canonical_show=match_show,
                    canonical_season=match_season,
                    canonical_episode=None,
                    canonical_title=match_title,
                    second_episode=None,
                    second_title=None,
                    media_type=match_media_type,
                    year=track_year,
                    confidence=match_confidence,
                    reasoning=match_reasoning,
                    status="ignored",
                    ai_matched=1,
                    ai_match_snapshot=ai_snapshot_ignored,
                )
                await api.emit_log(
                    f"{dev_tag}Track {t_idx+1} is an Extra ('{match_title}') - Excluded from library as configured in settings.",
                    "info",
                )
                updated_count += 1
                continue

            if is_salvaged_track and "[HandBrake Read-Error Salvage]" not in match_reasoning:
                salvage_note = "[HandBrake Read-Error Salvage] Ripped and transcoded directly from disc after MakeMKV read errors; inspect playback around potential damaged sectors."
                match_reasoning = f"{salvage_note} {match_reasoning}".strip() if match_reasoning else salvage_note

            expected_dur = _resolve_expected_episode_duration(
                match_season, match_episode, snap_catalog, resolved_canonical_eps
            )

            if match_media_type == "movie":
                is_suspiciously_short = (not is_extra) and (dur < 1800)
            else:
                min_valid_dur = 480 if is_anim else 600
                is_suspiciously_short = (not is_extra) and (
                    dur < min_valid_dur or (not is_anim and expected_dur >= 1200 and dur < expected_dur * 0.50)
                )
            if is_suspiciously_short:
                match_reasoning = f"QUALITY WARNING: Track duration ({dur//60}m {dur%60}s) is suspiciously short (expected ~{expected_dur//60}m). Optical read errors likely occurred."
                match_confidence = min(match_confidence, 0.40)

            ai_snapshot = build_ai_match_snapshot(
                canonical_show=match_show,
                canonical_season=match_season,
                canonical_episode=match_episode,
                canonical_title=match_title,
                second_episode=second_ep,
                second_title=second_title,
                media_type=match_media_type,
                year=track_year,
                confidence=match_confidence,
                reasoning=match_reasoning,
                status="staged",
            )
            dest = api.file_organizer.build_destination_path(
                show_title=match_show,
                season=match_season if match_season is not None else 1,
                episode=match_episode,
                episode_title=match_title or (f"Episode {t_idx+1}" if match_episode else f"Special Feature {t_idx+1}"),
                year=track_year,
                second_episode=second_ep,
                second_title=second_title,
                media_type=match_media_type,
                disc_type=effective_disc_type,
            )
            dest_exists = isinstance(dest, Path) and dest.exists()
            ep_tag = _format_ep_log_tag(
                is_movie=(match_media_type == "movie"),
                season=match_season,
                episode=match_episode,
                second_episode=second_ep,
                year=track_year,
                is_play_all=False,
            )
            await api.emit_log(
                f"{dev_tag}Auto AI matched Track {t_idx+1}: {match_show} {ep_tag} - '{match_title}' (Confidence: {match_confidence*100:.0f}%)",
                "ai",
            )

            update_kwargs: dict[str, Any] = {
                "canonical_show": match_show,
                "canonical_season": match_season,
                "canonical_episode": match_episode,
                "canonical_title": match_title,
                "second_episode": second_ep,
                "second_title": second_title,
                "media_type": match_media_type,
                "year": track_year,
                "confidence": match_confidence,
                "reasoning": match_reasoning,
                "ai_matched": 1,
                "ai_match_snapshot": ai_snapshot,
            }
            if (
                not api.settings.review_mode
                and match_confidence >= api.settings.auto_export_threshold
                and not is_suspiciously_short
                and not is_salvaged_track
                and not dest_exists
            ):
                exported = await asyncio.to_thread(api.file_organizer.move_to_library, processed_file, dest)
                update_kwargs["export_path"] = str(exported)
                update_kwargs["status"] = "exported"
                await api.job_store.update_track(tid, **update_kwargs)
                await api.emit_log(f"{dev_tag}Auto-exported Track {t_idx+1} to Plex: {dest.name}", "ai")
            else:
                update_kwargs["status"] = "staged"
                await api.job_store.update_track(tid, **update_kwargs)
                if dest_exists:
                    await api.emit_log(
                        f"{dev_tag}Destination file '{dest.name}' already exists in Plex. Placed Track {t_idx+1} in Staging Review Queue for overwrite confirmation.",
                        "warning",
                    )
                else:
                    await api.emit_log(f"{dev_tag}Track {t_idx+1} placed in Staging Review Queue.", "info")
            updated_count += 1

        if (
            not is_movie_disc
            and not callable(getattr(api.gemini_matcher, "reconcile_disc_assignments", None))
        ):
            updated_count += await _reconcile_auto_ai_disc_collisions(
                api=api,
                job_id=job_id,
                disc_label=disc_label,
                show_hint=eff_show_hint,
                season_hint=effective_season_hint,
                show_year=show_year,
                boxset_matched=boxset_matched,
                triage_plan=triage_plan,
                canonical_eps=eval_canonical_eps,
                dev_tag=dev_tag,
            )

        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
        return updated_count


async def _reconcile_auto_ai_disc_collisions(
    *,
    api: Any,
    job_id: str,
    disc_label: str,
    show_hint: str,
    season_hint: Optional[int],
    show_year: Optional[int],
    boxset_matched: bool,
    triage_plan: Any,
    canonical_eps: list[dict],
    dev_tag: str,
) -> int:
    """Re-evaluates accidental duplicate TV episode claims after all disc tracks finish transcoding."""
    if (
        not getattr(api.settings, "auto_ai_match_after_transcode", False)
        or boxset_matched
        or getattr(triage_plan, "is_movie_disc", False)
        or not getattr(api.settings, "gemini_api_key", "")
        or getattr(api, "gemini_matcher", None) is None
        or not canonical_eps
    ):
        return 0

    from backend.services.reidentifier import _exclude_split_parent_tracks

    job_tracks = _exclude_split_parent_tracks(await api.job_store.get_tracks_for_job(job_id))
    claimed_ep_keys: set[tuple[int, int]] = set()
    for tr in job_tracks:
        if tr.get("status") == "ignored":
            continue
        if (tr.get("media_type") or "tv").lower() != "tv":
            continue
        ep_num = tr.get("canonical_episode")
        if ep_num is None:
            continue
        s_num = int(tr.get("canonical_season") or season_hint or 1)
        claimed_ep_keys.add((s_num, int(ep_num)))
        if tr.get("second_episode") is not None:
            claimed_ep_keys.add((s_num, int(tr["second_episode"])))

    eligible = [
        tr for tr in job_tracks
        if tr.get("status") in ("staged", "identified")
        and (tr.get("media_type") or "tv").lower() == "tv"
        and int(tr.get("ai_matched") or 0) == 1
        and tr.get("canonical_episode") is not None
    ]

    groups: dict[tuple[int, int, Optional[int]], list[dict]] = {}
    for tr in eligible:
        s_num = int(tr.get("canonical_season") or season_hint or 1)
        ep_num = int(tr["canonical_episode"])
        sec_ep = tr.get("second_episode")
        groups.setdefault((s_num, ep_num, int(sec_ep) if sec_ep is not None else None), []).append(tr)

    resolved_count = 0
    for (s_num, ep_num, _sec_ep), group in groups.items():
        if len(group) < 2:
            continue

        unclaimed_in_season = sorted(
            (
                ce for ce in canonical_eps
                if int(ce.get("season") or s_num) == s_num
                and ce.get("episode") is not None
                and (s_num, int(ce["episode"])) not in claimed_ep_keys
            ),
            key=lambda ce: int(ce["episode"]),
        )
        if not unclaimed_in_season:
            continue

        ranked = sorted(group, key=_collision_anchor_score, reverse=True)
        anchor = ranked[0]
        anchor_idx = int(anchor.get("track_index") or 0)
        anchor_conf = float(anchor.get("confidence") or 0.0) * 100
        anchor_title = anchor.get("canonical_title") or f"Episode {ep_num}"

        for suspect in ranked[1:]:
            s_idx = int(suspect.get("track_index") or 0)
            media_path_str = suspect.get("transcode_path") or suspect.get("raw_path")
            if not media_path_str:
                continue
            media_file = Path(media_path_str)
            if not media_file.exists():
                continue

            current_unclaimed = sorted(
                (
                    ce for ce in canonical_eps
                    if int(ce.get("season") or s_num) == s_num
                    and ce.get("episode") is not None
                    and (s_num, int(ce["episode"])) not in claimed_ep_keys
                ),
                key=lambda ce: int(ce["episode"]),
            )
            if not current_unclaimed:
                break

            frames: list[Path] = []
            subtitles = ""
            try:
                frames = await api.media_analyzer.extract_title_card_frames(
                    media_file, api.settings.staging_dir / "frames"
                )
            except Exception as frame_err:
                logger.debug("Reconciliation frame extraction skipped for %s: %s", suspect.get("id"), frame_err)
            try:
                subtitles = await api.media_analyzer.extract_subtitles_sample(media_file)
            except Exception as sub_err:
                logger.debug("Reconciliation subtitle extraction skipped for %s: %s", suspect.get("id"), sub_err)

            unclaimed_lines = "\n".join(
                f"- S{s_num:02d}E{int(ce['episode']):02d}: '{ce.get('title') or 'Episode ' + str(ce['episode'])}'"
                for ce in current_unclaimed
            )
            collision_context = (
                f"Track #{s_idx + 1} currently collided with anchor Track #{anchor_idx + 1} on "
                f"S{s_num:02d}E{ep_num:02d} '{anchor_title}' (anchor confidence {anchor_conf:.0f}%). "
                f"Keep S{s_num:02d}E{ep_num:02d} ONLY if the frames, title card, or dialogue UNMISTAKABLY prove "
                f"Track #{s_idx + 1} is literally the exact same episode cut as Track #{anchor_idx + 1}. "
                f"Otherwise match Track #{s_idx + 1} to the true episode among these currently unclaimed episodes in Season {s_num}:\n"
                f"{unclaimed_lines}"
            )

            raw_name = suspect.get("raw_filename") or Path(suspect.get("raw_path") or media_file).name
            try:
                recheck = await _auto_ai_match_transcoded_track(
                    api=api,
                    job_id=job_id,
                    track_id=suspect["id"],
                    actual_track_idx=s_idx,
                    raw_filename=raw_name,
                    dur=int(suspect.get("duration_seconds") or 0),
                    disc_label=disc_label,
                    show_hint=show_hint,
                    season_hint=season_hint,
                    show_year=show_year,
                    boxset_matched=boxset_matched,
                    triage_plan=triage_plan,
                    canonical_eps=canonical_eps,
                    frames=frames,
                    subtitles=subtitles,
                    dev_tag=dev_tag,
                    collision_context=collision_context,
                )
            except Exception as err:
                logger.warning("Auto AI collision re-check failed for %s: %s", suspect.get("id"), err)
                continue

            new_season = recheck.get("season")
            new_ep = recheck.get("episode")
            if (
                not recheck.get("is_extra")
                and recheck.get("media_type") == "tv"
                and new_ep is not None
                and new_season is not None
                and (int(new_season), int(new_ep)) not in claimed_ep_keys
                and (int(new_season), int(new_ep)) != (s_num, ep_num)
            ):
                new_s = int(new_season)
                new_e = int(new_ep)
                new_title = recheck.get("title")
                new_sec = recheck.get("second_episode")
                new_sec_title = recheck.get("second_title")
                new_year = recheck.get("year") or suspect.get("year") or show_year
                new_conf = float(recheck.get("confidence") or 0.0)
                new_reasoning = recheck.get("reasoning")
                snap = build_ai_match_snapshot(
                    canonical_show=recheck["show"],
                    canonical_season=new_s,
                    canonical_episode=new_e,
                    canonical_title=new_title,
                    second_episode=new_sec,
                    second_title=new_sec_title,
                    media_type="tv",
                    year=new_year,
                    confidence=new_conf,
                    reasoning=new_reasoning,
                    status=suspect.get("status") or "staged",
                )
                await api.job_store.update_track(
                    suspect["id"],
                    canonical_show=recheck["show"],
                    canonical_season=new_s,
                    canonical_episode=new_e,
                    canonical_title=new_title,
                    second_episode=new_sec,
                    second_title=new_sec_title,
                    media_type="tv",
                    year=new_year,
                    confidence=new_conf,
                    reasoning=new_reasoning,
                    ai_matched=1,
                    ai_match_snapshot=snap,
                )
                claimed_ep_keys.add((new_s, new_e))
                if new_sec is not None:
                    claimed_ep_keys.add((new_s, int(new_sec)))
                resolved_count += 1
                await api.emit_log(
                    f"{dev_tag}Auto AI reconciliation resolved duplicate on Track #{s_idx+1}: "
                    f"S{s_num:02d}E{ep_num:02d} -> S{new_s:02d}E{new_e:02d} '{new_title}' "
                    f"(Confidence: {new_conf*100:.0f}%)",
                    "ai",
                )
            else:
                await api.emit_log(
                    f"{dev_tag}Auto AI reconciliation re-checked Track #{s_idx+1}; "
                    f"still matches S{s_num:02d}E{ep_num:02d} and remains flagged as duplicate for review.",
                    "info",
                )

    return resolved_count


async def _probe_duration_seconds(file_path: Path) -> int:
    """Returns rounded duration in seconds for a media file via ffprobe, or 0 on error."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(file_path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        return max(0, int(float(stdout.decode().strip() or 0)))
    except Exception:
        return 0


async def _validate_or_salvage_boxset_rip(
    *,
    dev: str,
    disc_label: str,
    disc_type: str,
    raw_output_dir: Path,
    ripped_files: list[Path],
    salvaged_filenames: set[str],
    resolve_profile_fn: Callable[[], Any],
    progress_callback: Callable[[float, str, Optional[int]], Any],
    emit_log_fn: Callable[[str, str], Any],
    is_drive_ejected_fn: Callable[[str], bool],
    disc_fingerprint: Optional[str] = None,
) -> list[Path]:
    """Validates extracted track count against a box set profile, recovering via marathon detection or HandBrake salvage."""
    api = _api()
    if not (api.metadata_fetcher and getattr(api.metadata_fetcher, "boxset_registry", None)):
        return ripped_files

    chapter_splits = api.metadata_fetcher.boxset_registry.get_chapter_splits(
        disc_label, disc_label, disc_fingerprint=disc_fingerprint
    )
    if chapter_splits:
        if len(ripped_files) < 1:
            raise RuntimeError(
                f"Incomplete rip for '{disc_label}': extracted 0 tracks. "
                "Drive encountered read/decryption errors."
            )
        await emit_log_fn(
            f"[{dev}] Disc '{disc_label}' is configured as a marathon title ({len(chapter_splits)} episodes across chapters). "
            "Master track will be transcoded and split losslessly by chapters.",
            "info",
        )
        return ripped_files

    match = api.metadata_fetcher.boxset_registry.match_disc(
        disc_label, disc_label, disc_fingerprint=disc_fingerprint
    )
    if not match:
        return ripped_files

    profile, s_num, d_num = match
    profile_tracks = profile.get("seasons", {}).get(str(s_num), {}).get(str(d_num), [])
    expected_main_eps = [t for t in profile_tracks if not t.get("is_extra")]
    if len(ripped_files) >= len(expected_main_eps):
        return ripped_files

    # Detect unconfigured marathon masters (e.g. a 97m track holding 4 episodes) before failing
    marathon_threshold_sec = max(2400, len(expected_main_eps) * 900)
    durations = await asyncio.gather(*(api._probe_duration_seconds(p) for p in ripped_files))
    max_dur = max(durations, default=0)
    if max_dur >= marathon_threshold_sec:
        await emit_log_fn(
            f"[{dev}] Disc '{disc_label}' extracted a combined marathon track ({max_dur // 60}m for "
            f"{len(expected_main_eps)} expected episodes). Proceeding to transcode and chapter-split.",
            "info",
        )
        return ripped_files

    if not is_drive_ejected_fn(dev):
        disc_profile, show_hint_prof = await resolve_profile_fn()
        await emit_log_fn(
            f"[{dev}] MakeMKV extracted {len(ripped_files)} of {len(expected_main_eps)} expected episodes for "
            f"'{disc_label}'. Scanning via HandBrake ({disc_profile.name}) to salvage missing episode(s)...",
            "warning",
        )
        min_sec = getattr(api.settings, "min_title_length_seconds", 120)
        salvaged = await api.transcoder.salvage_failed_dvd_titles(
            device=dev,
            output_dir=raw_output_dir,
            saved_files=list(ripped_files),
            min_duration_sec=min_sec,
            preset=disc_profile.preset,
            quality=getattr(api.settings, "handbrake_quality", disc_profile.quality),
            series_hint=show_hint_prof,
            profile=disc_profile,
            include_commentary=getattr(api.settings, "include_commentary_tracks", False),
            progress_callback=progress_callback,
            base_progress=50.0,
            disc_type=disc_type,
        )
        if salvaged:
            salvaged_filenames.update(p.name for p in salvaged)
            seen_paths: dict[Path, Path] = {}
            for f in list(ripped_files) + list(salvaged):
                seen_paths[f.resolve()] = f
            ripped_files = list(seen_paths.values())
            await emit_log_fn(
                f"[{dev}] HandBrake salvaged {len(salvaged)} missing episode(s) for '{disc_label}' "
                f"({len(ripped_files)} total track(s)).",
                "ai",
            )

    if len(ripped_files) < len(expected_main_eps):
        missing_count = len(expected_main_eps) - len(ripped_files)
        raise RuntimeError(
            f"Incomplete rip for '{disc_label}': extracted {len(ripped_files)} of {len(expected_main_eps)} "
            f"expected episodes ({missing_count} missing). Drive encountered read/decryption errors. "
            "The tray will not eject automatically; please move the disc to another drive bay (e.g. /dev/sr0 or /dev/sr1)."
        )

    return ripped_files


async def run_disc_pipeline(
    disc_label: str,
    disc_type: str,
    device_path: Optional[str] = None,
    selected_titles: Optional[list[int]] = None,
    title_backend: Optional[str] = None,
):
    """Full end-to-end ingestion pipeline: Rip -> Transcode -> Gemini Match -> Export/Stage."""
    api = _api()
    dev = device_path or api.drive_manager.device_path
    selected_list = [int(t) for t in selected_titles] if selected_titles else None
    if dev in api.active_pipeline_drives:
        logger.warning("[%s] Pipeline already running for this drive. Skipping duplicate request.", dev)
        return

    api.active_pipeline_drives.add(dev)
    api.ripper.clear_cancelled(dev)
    if selected_list:
        api.drive_manager.set_retry_selection(dev, disc_label, selected_list, title_backend)
    else:
        api.drive_manager.clear_retry_selection(dev)
    job_id = str(uuid.uuid4())[:8]
    disc_fingerprint = api.drive_manager.get_disc_fingerprint(dev, disc_label)

    await api.emit_log(f"[{dev}] Disc detected: '{disc_label}' ({disc_type}). Starting ingestion pipeline...", "info")

    # Check if this show is animated to apply profile before job creation
    show_hint, _, _ = api.metadata_fetcher.clean_disc_title(disc_label)
    anim_prof = None
    drv = api.drive_manager.get_drive(dev)
    if show_hint and not (drv and (drv.profile_override or drv.profile_confirmed)):
        try:
            is_anim = await _check_pre_rip_animated(api, show_hint, disc_label, disc_type)
            if is_anim and drv and not drv.profile_override:
                anim_prof = "bluray_animation" if "BD" in (disc_type or "").upper() else "dvd_animation"
                drv.active_profile = anim_prof
        except Exception as e:
            logger.debug("[%s] Error checking animation in run_disc_pipeline: %s", dev, e)

    api.drive_manager.set_drive_busy(dev, True, job_id)
    drv = api.drive_manager.get_drive(dev)
    chosen_profile = (drv.active_profile if drv else None) or anim_prof
    await api.job_store.create_job(
        job_id,
        disc_label,
        disc_type,
        dev,
        active_profile=chosen_profile,
        serial_number=drv.serial_number if drv else None,
    )
    api.drive_manager.lock_tray(dev)
    await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])
    await api.broadcast_ws("job_progress", {
        "job_id": job_id,
        "optical_device": dev,
        "stage": "ripping",
        "progress": 0.0,
        "operation": f"Opening disc '{disc_label}'...",
        "eta": 0,
    })

    try:
        raw_output_dir = api.settings.staging_dir / "raw" / f"{job_id}_{disc_label}"
        raw_output_dir.mkdir(parents=True, exist_ok=True)

        last_db_time = 0.0
        last_ws_time = 0.0
        rip_start_time = time.time()
        rip_speed_tracker = {
            "max_mult": 0.0,
            "max_mb": 0.0,
            "sum_mult": 0.0,
            "count_mult": 0,
            "sum_mb": 0.0,
            "count_mb": 0,
        }

        max_rip_attempts = 3
        current_rip_attempt = 1
        ripped_files = []
        salvaged_filenames: set[str] = set()
        last_extract_err = None
        last_error_was_open_timeout = False
        css_retry_used = False

        def rip_progress(
            pct: float,
            op: str,
            eta: Optional[int],
            fps_or_rate: Optional[float] = None,
            read_speed_mb: Optional[float] = None,
            read_speed_multiplier: Optional[float] = None,
        ):
            nonlocal last_db_time, last_ws_time
            now = time.monotonic()
            if now - last_db_time >= 1.5 or pct >= 100.0:
                last_db_time = now
                spawn(api.job_store.update_job(job_id, progress=pct, eta_seconds=eta or 0))

            if now - last_ws_time >= 0.4 or pct >= 100.0 or last_ws_time == 0.0:
                last_ws_time = now
                display_op = (
                    f"Attempt {current_rip_attempt}/{max_rip_attempts}: {op}"
                    if current_rip_attempt > 1 and op and not op.startswith("Attempt ")
                    else op
                )
                payload = {
                    "job_id": job_id,
                    "optical_device": dev,
                    "stage": "ripping",
                    "progress": pct,
                    "operation": display_op,
                    "eta": eta or 0,
                }

                speed_mb = read_speed_mb
                speed_mult = read_speed_multiplier

                if speed_mb is None and fps_or_rate is not None:
                    op_l = op.lower()
                    if "dumping" in op_l or "saving" in op_l or "mkv" in op_l or "rip" in op_l:
                        speed_mb = fps_or_rate
                    else:
                        payload["fps"] = round(fps_or_rate, 1)

                if speed_mb is not None and speed_mult is None and speed_mb > 0:
                    base_1x = 4.5 if (disc_type and "BD" in disc_type.upper()) else 1.385
                    speed_mult = speed_mb / base_1x

                if speed_mult is not None and speed_mult > 0:
                    payload["read_speed_multiplier"] = round(speed_mult, 1)
                    rip_speed_tracker["max_mult"] = max(rip_speed_tracker["max_mult"], speed_mult)
                    rip_speed_tracker["sum_mult"] += speed_mult
                    rip_speed_tracker["count_mult"] += 1
                if speed_mb is not None and speed_mb > 0:
                    payload["read_speed_mb"] = round(speed_mb, 1)
                    rip_speed_tracker["max_mb"] = max(rip_speed_tracker["max_mb"], speed_mb)
                    rip_speed_tracker["sum_mb"] += speed_mb
                    rip_speed_tracker["count_mb"] += 1

                if "fps" not in payload and fps_or_rate is not None and speed_mb is None:
                    payload["fps"] = round(fps_or_rate, 1)

                api.drive_manager.set_drive_read_speed_telemetry(
                    dev,
                    payload.get("read_speed_multiplier"),
                    payload.get("read_speed_mb"),
                )
                spawn(api.broadcast_ws("job_progress", payload))

        async def _resolve_extraction_profile() -> tuple[Any, str]:
            from backend.core.quality_profiles import resolve_quality_profile
            show_hint_prof, _, _ = api.metadata_fetcher.clean_disc_title(disc_label)
            is_anim_prof = (
                await _check_pre_rip_animated(api, show_hint_prof, disc_label, disc_type)
                if show_hint_prof
                else False
            )
            override_prof = api.drive_manager.get_profile_override(dev)
            prof = resolve_quality_profile(
                requested_profile=override_prof or getattr(api.settings, "quality_profile", "auto"),
                disc_type=disc_type,
                series_name=show_hint_prof,
                disc_label=disc_label,
                is_animated_hint=is_anim_prof if is_anim_prof else None,
            )
            return prof, show_hint_prof

        for rip_attempt in range(1, max_rip_attempts + 1):
            current_rip_attempt = rip_attempt
            try:
                if api._is_drive_ejected(dev) or api.ripper.is_cancelled(dev):
                    raise RipCancelledError(f"Extraction on {dev} cancelled before attempt {rip_attempt}.")
                if rip_attempt > 1:
                    drv = api.drive_manager.get_drive(dev)
                    if drv:
                        restored = False
                        if not drv.disc_label and disc_label:
                            drv.disc_label = disc_label
                            restored = True
                        if not drv.disc_type and disc_type:
                            drv.disc_type = disc_type
                            restored = True
                        if drv.active_job_id != job_id:
                            drv.active_job_id = job_id
                            drv.state = DriveState.BUSY.value
                            restored = True
                        if restored:
                            await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])

                user_max_speed = getattr(api.settings, "max_read_speed", 0)
                if rip_attempt == 1:
                    if user_max_speed > 0:
                        api.drive_manager.set_drive_read_speed(dev, user_max_speed)
                        await api.emit_log(
                            f"[{dev}] Setting optical read speed to {user_max_speed}x (Max Read Speed setting) to reduce heat and laser jitter...",
                            "info",
                        )
                    else:
                        api.drive_manager.set_drive_read_speed(dev, 0)
                elif last_error_was_open_timeout:
                    api.drive_manager.set_drive_read_speed(dev, user_max_speed)
                    await api.emit_log(
                        f"[{dev}] Retrying rip (Attempt {rip_attempt}/{max_rip_attempts}) for '{disc_label}' at configured read speed "
                        f"(previous attempt timed out during disc scan)...",
                        "warning",
                    )
                elif rip_attempt == 2:
                    retry_speed = min(8, user_max_speed) if user_max_speed > 0 else 8
                    api.drive_manager.set_drive_read_speed(dev, retry_speed)
                    await api.emit_log(
                        f"[{dev}] Retrying rip (Attempt {rip_attempt}/{max_rip_attempts}) for '{disc_label}'. "
                        f"Throttling optical read speed to {retry_speed}x to stabilize laser tracking...",
                        "warning",
                    )
                elif rip_attempt >= 3:
                    deep_speed = min(4, user_max_speed) if user_max_speed > 0 else 4
                    api.drive_manager.set_drive_read_speed(dev, deep_speed)
                    await api.emit_log(
                        f"[{dev}] Retrying rip (Attempt {rip_attempt}/{max_rip_attempts}) for '{disc_label}'. "
                        f"Throttling optical read speed to {deep_speed}x (deep-clean recovery speed)...",
                        "warning",
                    )

                def handle_discovered_disc_title(discovered_title: str):
                    nonlocal disc_label, disc_fingerprint
                    if not discovered_title:
                        return
                    cleaned_title = re.sub(r'[-_][A-Za-z]\d*$', '', discovered_title).strip()
                    if api.is_generic_disc_label(disc_label) and not api.is_generic_disc_label(cleaned_title):
                        logger.info("[%s] Recovered true disc title: '%s' (replacing generic '%s')", dev, cleaned_title, disc_label)
                        disc_label = cleaned_title
                        updated_fp = api.drive_manager.get_disc_fingerprint(dev, disc_label)
                        if updated_fp:
                            disc_fingerprint = updated_fp
                        drv = api.drive_manager.get_drive(dev)
                        update_kwargs = {"disc_label": disc_label}
                        if drv:
                            drv.disc_label = disc_label
                            if api.drive_manager._profile_resolver and not drv.profile_override:
                                drv.active_profile = api.drive_manager._profile_resolver(drv.disc_type, disc_label)
                                if drv.active_profile:
                                    update_kwargs["active_profile"] = drv.active_profile
                        spawn(api.job_store.update_job(job_id, **update_kwargs))
                        spawn(api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()]))
                        prof_str = f" (Active Profile: {drv.active_profile})" if drv and drv.active_profile else ""
                        spawn(api.emit_log(f"[{dev}] Identified disc title: '{disc_label}'{prof_str}", "ai"))
                        if not (drv and drv.profile_override):
                            spawn(_identify_and_confirm_drive_title(
                                dev,
                                disc_label,
                                drv.disc_type if drv else disc_type,
                                job_id=job_id,
                            ))

                min_sec = getattr(api.settings, "min_title_length_seconds", 120)
                if disc_type == "DVD":
                    api.drive_manager.ensure_dvd_region(dev, 1)

                try:
                    if selected_list:
                        if rip_attempt == 1:
                            await api.emit_log(
                                f"[{dev}] Selective rip requested for '{disc_label}': {len(selected_list)} title(s) ({selected_list}).",
                                "info",
                            )
                        needs_hba_makemkv = (
                            hasattr(api.transcoder, "salvage_ripper")
                            and api.transcoder.salvage_ripper._needs_scsi_css_unlock(dev)
                        )
                        use_hb = (title_backend == "handbrake") or (
                            title_backend is None and (disc_type or "").upper() == "DVD" and not needs_hba_makemkv
                        )
                        if use_hb:
                            disc_profile, show_hint_prof = await _resolve_extraction_profile()
                            target_titles = [
                                {
                                    "index": idx,
                                    "output_name": f"selected_t{idx:02d}.mkv",
                                    "no_dvdnav": False,
                                }
                                for idx in selected_list
                            ]
                            ripped_files = await api.transcoder.rip_dvd_titles(
                                device=dev,
                                output_dir=raw_output_dir,
                                preset=disc_profile.preset,
                                min_duration_sec=min_sec,
                                progress_callback=lambda p, op, eta: rip_progress(p, op, eta),
                                quality=getattr(api.settings, "handbrake_quality", disc_profile.quality),
                                series_hint=show_hint_prof,
                                profile=disc_profile,
                                include_commentary=getattr(api.settings, "include_commentary_tracks", False),
                                target_titles=target_titles,
                                disc_type=disc_type,
                            )
                            salvaged_filenames.update(p.name for p in ripped_files)
                        else:
                            collected_paths: dict[Path, Path] = {}
                            total_sel = len(selected_list)
                            for title_pos, t_idx in enumerate(selected_list):
                                def _sel_progress(pct, op, eta=None, speed_mb=None, speed_mult=None, _pos=title_pos):
                                    scaled_pct = min(99.0, ((_pos + (float(pct or 0.0) / 100.0)) / total_sel) * 100.0)
                                    label_op = f"Title {_pos + 1}/{total_sel}: {op}" if total_sel > 1 else op
                                    rip_progress(
                                        scaled_pct,
                                        label_op,
                                        eta=eta,
                                        read_speed_mb=speed_mb,
                                        read_speed_multiplier=speed_mult,
                                    )

                                batch = await api.ripper.rip_disc(
                                    device=dev,
                                    output_dir=raw_output_dir,
                                    min_length_seconds=min_sec,
                                    progress_callback=_sel_progress,
                                    disc_type=disc_type,
                                    on_disc_title=handle_discovered_disc_title,
                                    title_spec=str(t_idx),
                                )
                                for f in batch:
                                    collected_paths[f.resolve()] = f
                            ripped_files = list(collected_paths.values())
                    else:
                        if rip_attempt == 1:
                            await api.emit_log(f"[{dev}] Starting MakeMKV extraction for '{disc_label}'...", "info")
                        ripped_files = await api.ripper.rip_disc(
                            device=dev,
                            output_dir=raw_output_dir,
                            min_length_seconds=min_sec,
                            progress_callback=rip_progress,
                            disc_type=disc_type,
                            on_disc_title=handle_discovered_disc_title,
                        )
                except Exception as makemkv_err:
                    if isinstance(makemkv_err, RipCancelledError):
                        raise makemkv_err
                    err_msg = str(makemkv_err).lower()
                    if isinstance(makemkv_err, HardwareCSSError) or (
                        disc_type == "DVD" and ("hardware css" in err_msg or "scrambled" in err_msg)
                    ):
                        raise makemkv_err
                    is_open_failure = (
                        "failed to open disc" in err_msg or "could not open drive" in err_msg
                    ) and not getattr(makemkv_err, "saved_files", None)
                    if disc_type == "DVD" and ("css" in err_msg or "rpc-2" in err_msg):
                        disc_profile, show_hint_prof = await _resolve_extraction_profile()
                        await api.emit_log(
                            f"[{dev}] MakeMKV encountered CSS/drive restriction ({makemkv_err}). "
                            f"Falling back to direct-from-disc transcode via HandBrake (Profile: '{disc_profile.name}')...",
                            "warning",
                        )
                        ripped_files = await api.transcoder.rip_dvd_titles(
                            device=dev,
                            output_dir=raw_output_dir,
                            preset=disc_profile.preset,
                            min_duration_sec=min_sec,
                            progress_callback=lambda p, op, eta: rip_progress(p, op, eta),
                            quality=getattr(api.settings, "handbrake_quality", disc_profile.quality),
                            series_hint=show_hint_prof,
                            profile=disc_profile,
                            include_commentary=getattr(api.settings, "include_commentary_tracks", False),
                            disc_type=disc_type,
                            css_pre_unlocked=True,
                        )
                        salvaged_filenames.update(p.name for p in ripped_files)
                    else:
                        is_mid_rip_stall_with_saved = (
                            isinstance(makemkv_err, PartialExtractionError)
                            and "makemkv stalled" in err_msg
                            and bool(getattr(makemkv_err, "saved_files", None))
                        )
                        is_dvd_scan_stall = (
                            disc_type == "DVD"
                            and ("makemkv stalled" in err_msg or "opening disc exceeded" in err_msg)
                        )
                        is_dvd_read_error_stall = is_dvd_scan_stall and any(
                            k in err_msg for k in ("read error", "medium error", "uncorrectable")
                        )
                        is_salvage_eligible = (not is_open_failure) and (
                            isinstance(makemkv_err, PartialExtractionError)
                            or any(k in err_msg for k in ("read error", "medium error", "uncorrectable", "failed to save", "incomplete extraction"))
                            or is_dvd_scan_stall
                        )
                        should_salvage_now = (
                            rip_attempt >= max_rip_attempts
                            or is_mid_rip_stall_with_saved
                            or (is_dvd_read_error_stall and rip_attempt >= 2)
                        )
                        if should_salvage_now and is_salvage_eligible and not api._is_drive_ejected(dev):
                            healthy_files = list(getattr(makemkv_err, "saved_files", []) or [])
                            if not healthy_files:
                                healthy_files = sorted(
                                    f for f in raw_output_dir.glob("*.mkv")
                                    if f.is_file() and not f.name.startswith(".") and f.stat().st_size > 10 * 1024 * 1024
                                )
                            makemkv_titles = getattr(makemkv_err, "makemkv_titles", None)
                            total_mkv_titles = getattr(makemkv_err, "total_titles", 0) or len(healthy_files)
                            if disc_type == "DVD":
                                disc_profile, show_hint_prof = await _resolve_extraction_profile()
                                if is_mid_rip_stall_with_saved:
                                    await api.emit_log(
                                        f"[{dev}] MakeMKV stalled mid-rip ({len(healthy_files)} healthy title(s) preserved). "
                                        f"Skipping full retry and falling back to HandBrake salvage for missing title(s) "
                                        f"with profile '{disc_profile.name}'...",
                                        "warning",
                                    )
                                elif is_dvd_scan_stall and not healthy_files:
                                    await api.emit_log(
                                        f"[{dev}] MakeMKV stalled during disc scan/title processing on DVD (0 healthy title(s) preserved). "
                                        f"Falling back to HandBrake direct-from-disc salvage with profile '{disc_profile.name}'...",
                                        "warning",
                                    )
                                else:
                                    await api.emit_log(
                                        f"[{dev}] Final throttled MakeMKV attempt hit read/extraction errors ({len(healthy_files)} healthy title(s) preserved). "
                                        f"Falling back to HandBrake direct-from-disc salvage with profile '{disc_profile.name}'...",
                                        "warning",
                                    )
                                base_pct = (
                                    min(80.0, (len(healthy_files) / total_mkv_titles) * 100.0)
                                    if healthy_files and total_mkv_titles > 0
                                    else 0.0
                                )
                                salvaged = await api.transcoder.salvage_failed_dvd_titles(
                                    device=dev,
                                    output_dir=raw_output_dir,
                                    saved_files=healthy_files,
                                    makemkv_titles=makemkv_titles,
                                    min_duration_sec=min_sec,
                                    preset=disc_profile.preset,
                                    quality=getattr(api.settings, "handbrake_quality", disc_profile.quality),
                                    series_hint=show_hint_prof,
                                    profile=disc_profile,
                                    include_commentary=getattr(api.settings, "include_commentary_tracks", False),
                                    progress_callback=lambda p, op, eta: rip_progress(p, op, eta),
                                    base_progress=base_pct,
                                    disc_type=disc_type,
                                )
                            else:
                                salvaged = []
                                if healthy_files:
                                    await api.emit_log(
                                        f"[{dev}] MakeMKV stalled/failed mid-rip on {disc_type} disc; "
                                        f"proceeding with {len(healthy_files)} preserved title(s).",
                                        "warning",
                                    )
                            if salvaged or healthy_files:
                                salvaged_filenames.update(p.name for p in salvaged)
                                seen_paths: dict[Path, Path] = {}
                                for f in healthy_files + salvaged:
                                    seen_paths[f.resolve()] = f
                                ripped_files = list(seen_paths.values())
                                if salvaged:
                                    await api.emit_log(
                                        f"[{dev}] HandBrake salvaged {len(salvaged)} missing/damaged title(s) alongside "
                                        f"{len(healthy_files)} healthy MakeMKV title(s).",
                                        "ai",
                                    )
                                elif disc_type == "DVD":
                                    await api.emit_log(
                                        f"[{dev}] HandBrake could not recover additional titles; proceeding with "
                                        f"{len(healthy_files)} healthy MakeMKV title(s).",
                                        "warning",
                                    )
                            else:
                                raise makemkv_err
                        else:
                            raise makemkv_err

                if not ripped_files:
                    raise RuntimeError("Extraction completed without generating any video tracks.")

                # Success!
                api.drive_manager.clear_drive_error(dev)
                api.drive_manager.clear_retry_selection(dev)
                break

            except Exception as extract_err:
                last_extract_err = extract_err
                for partial_f in raw_output_dir.iterdir():
                    try:
                        partial_f.unlink()
                    except Exception:
                        pass

                if isinstance(extract_err, RipCancelledError) or api.ripper.is_cancelled(dev):
                    raise last_extract_err

                if api._is_drive_ejected(dev):
                    raise last_extract_err

                err_low = str(extract_err).lower()
                is_hardware_css = isinstance(extract_err, HardwareCSSError) or any(
                    k in err_low for k in ("hardware rpc-2", "hardware css", "scrambled")
                )
                if is_hardware_css:
                    if not css_retry_used and rip_attempt < max_rip_attempts:
                        css_retry_used = True
                        last_error_was_open_timeout = False
                        extracted_before = len(getattr(extract_err, "saved_files", []) or [])
                        await api.emit_log(
                            f"[{dev}] Hardware CSS error for '{disc_label}' "
                            f"({extracted_before} file(s) extracted before CSS drop). "
                            "Waiting 5s to retry once with a fresh CSS handshake...",
                            "warning",
                        )
                        await asyncio.sleep(5.0)
                        await _wait_for_drive_ready(api, dev, timeout_s=12.0)
                        continue
                    raise last_extract_err

                if rip_attempt < max_rip_attempts:
                    is_open_failure = (
                        "failed to open disc" in err_low or "could not open drive" in err_low
                    ) and not getattr(extract_err, "saved_files", None)
                    last_error_was_open_timeout = is_open_failure or (
                        ("makemkv stalled" in err_low or "opening disc exceeded" in err_low)
                        and not any(k in err_low for k in ("read error", "failed to save", "incomplete extraction"))
                    )
                    retry_mode_msg = (
                        "Waiting for drive readiness before retrying at full read speed..."
                        if is_open_failure
                        else (
                            "Retrying at full read speed..."
                            if last_error_was_open_timeout
                            else "Retrying at throttled read speed..."
                        )
                    )
                    await api.emit_log(
                        f"[{dev}] Extraction attempt {rip_attempt}/{max_rip_attempts} failed: {extract_err}. "
                        f"{retry_mode_msg}",
                        "warning",
                    )
                    await asyncio.sleep(8.0 if is_open_failure else 2.0)
                    if is_open_failure:
                        await _wait_for_drive_ready(api, dev, timeout_s=15.0)
                else:
                    raise last_extract_err

        # Validate extracted track count against box set profile (unless ripping a user-selected subset)
        if not selected_list:
            ripped_files = await _validate_or_salvage_boxset_rip(
                dev=dev,
                disc_label=disc_label,
                disc_type=disc_type,
                raw_output_dir=raw_output_dir,
                ripped_files=ripped_files,
                salvaged_filenames=salvaged_filenames,
                resolve_profile_fn=_resolve_extraction_profile,
                progress_callback=lambda p, op, eta: rip_progress(p, op, eta),
                emit_log_fn=api.emit_log,
                is_drive_ejected_fn=api._is_drive_ejected,
                disc_fingerprint=disc_fingerprint,
            )

        await api.emit_log(
            f"[{dev}] Raw optical extraction complete: extracted {len(ripped_files)} track(s) for '{disc_label}'.",
            "ai",
        )
        await api.job_store.update_job(job_id, progress=100.0, eta_seconds=0)

        # Record lifetime drive telemetry and speeds asynchronously
        rip_duration = time.time() - rip_start_time
        avg_mult = (rip_speed_tracker["sum_mult"] / rip_speed_tracker["count_mult"]) if rip_speed_tracker["count_mult"] > 0 else None
        avg_mb = (rip_speed_tracker["sum_mb"] / rip_speed_tracker["count_mb"]) if rip_speed_tracker["count_mb"] > 0 else None
        active_drv = api.drive_manager.get_drive(dev)
        spawn(api.job_store.record_drive_rip_result(
            device_path=dev,
            serial_number=active_drv.serial_number if active_drv else None,
            model=active_drv.model if active_drv else None,
            firmware_revision=active_drv.firmware_revision if active_drv else None,
            success=True,
            job_id=job_id,
            disc_label=disc_label,
            disc_type=disc_type,
            duration_seconds=rip_duration,
            max_speed_mult=rip_speed_tracker["max_mult"] if rip_speed_tracker["max_mult"] > 0 else None,
            max_speed_mb=rip_speed_tracker["max_mb"] if rip_speed_tracker["max_mb"] > 0 else None,
            avg_speed_mult=avg_mult,
            avg_speed_mb=avg_mb,
            track_count=len(ripped_files),
        ))

        # Reset optical drive read speed to configured max_read_speed
        api.drive_manager.set_drive_read_speed(dev, getattr(api.settings, "max_read_speed", 0))

        # Record physical disc fingerprint for full-disc rips so auto-closing trays never re-rip the same disc
        if not selected_list:
            show_hint_done, _, _ = api.metadata_fetcher.clean_disc_title(disc_label)
            api.drive_manager.record_completed_disc(
                dev,
                disc_label,
                job_id=job_id,
                track_count=len(ripped_files),
                canonical_show=show_hint_done,
                fingerprint=disc_fingerprint,
            )

        # Optical rip complete: free drive bay IMMEDIATELY and eject so user can change discs!
        api.drive_manager.set_drive_busy(dev, False)
        api.active_pipeline_drives.discard(dev)
        if api.settings.auto_eject_on_finish:
            await api.emit_log(f"[{dev}] Extraction complete! Auto-ejecting bay for disc swap...", "ai")
            api.drive_manager.unlock_and_eject(dev)
        await api.broadcast_ws("rip_completed", {"device_path": dev, "disc_label": disc_label})
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])

        # Process tracks through AI intelligence and background transcoding from SSD
        spawn(
            process_ripped_tracks(
                job_id,
                disc_label,
                disc_type,
                raw_output_dir,
                dev,
                salvaged_filenames=salvaged_filenames,
                disc_fingerprint=disc_fingerprint,
                is_selective=bool(selected_list),
            ),
            name=f"process_tracks:{job_id}",
        )

    except Exception as e:
        is_manual_eject = isinstance(e, RipCancelledError) or api.ripper.is_cancelled(dev) or api._is_drive_ejected(dev)

        if is_manual_eject:
            await api.emit_log(f"[{dev}] Disc '{disc_label}' ejected before rip completed. Operation cancelled.", "warning")
            await api.job_store.update_job(job_id, status="cancelled", error_message="Rip aborted: Disc was ejected during extraction")
            api.drive_manager.clear_drive_error(dev)
            api.drive_manager.clear_retry_selection(dev)
            await api.broadcast_ws("rip_aborted", {"device_path": dev, "disc_label": disc_label})
            await api.broadcast_ws("job_finished", {"job_id": job_id})
        else:
            await api.emit_log(f"[{dev}] Job failed for '{disc_label}': {e}", "error")
            await api.job_store.update_job(job_id, status="failed", error_message=str(e))
            api.drive_manager.set_drive_error(dev, str(e))
            await api.broadcast_ws("job_finished", {"job_id": job_id})

        rip_duration = time.time() - rip_start_time
        avg_mult = (rip_speed_tracker["sum_mult"] / rip_speed_tracker["count_mult"]) if rip_speed_tracker["count_mult"] > 0 else None
        avg_mb = (rip_speed_tracker["sum_mb"] / rip_speed_tracker["count_mb"]) if rip_speed_tracker["count_mb"] > 0 else None
        active_drv = api.drive_manager.get_drive(dev)
        spawn(api.job_store.record_drive_rip_result(
            device_path=dev,
            serial_number=active_drv.serial_number if active_drv else None,
            model=active_drv.model if active_drv else None,
            firmware_revision=active_drv.firmware_revision if active_drv else None,
            success=False,
            job_id=job_id,
            disc_label=disc_label,
            disc_type=disc_type,
            duration_seconds=rip_duration,
            max_speed_mult=rip_speed_tracker["max_mult"] if rip_speed_tracker["max_mult"] > 0 else None,
            max_speed_mb=rip_speed_tracker["max_mb"] if rip_speed_tracker["max_mb"] > 0 else None,
            avg_speed_mult=avg_mult,
            avg_speed_mb=avg_mb,
            track_count=len(ripped_files),
            error_message="Rip aborted: Disc ejected" if is_manual_eject else str(e),
        ))
    finally:
        api.active_pipeline_drives.discard(dev)
        api.ripper.clear_cancelled(dev)
        api.drive_manager.set_drive_read_speed(dev, getattr(api.settings, "max_read_speed", 0))
        drive = api.drive_manager.get_drive(dev)
        cooldown = api.drive_manager._eject_cooldown.get(dev, 0)
        is_ejected = (drive and drive.state == DriveState.TRAY_OPEN.value) or (time.time() < cooldown)
        if is_ejected:
            api.drive_manager.set_drive_busy(dev, False)
            if drive:
                drive.state = DriveState.TRAY_OPEN.value
                drive.disc_label = None
                drive.disc_type = None
        else:
            api.drive_manager.set_drive_busy(dev, False)
            api.drive_manager.unlock_tray(dev)
        await api.broadcast_ws("drives_update", [d.model_dump() for d in api.drive_manager.get_drives()])

        # Refresh frontend queue and jobs
        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])


def cleanup_track_staging_files(
    staging_dir: Path,
    track_id: str,
    job_id: Optional[str] = None,
    raw_filename: Optional[str] = None,
    extra_paths: Optional[list[Optional[Path | str]]] = None,
) -> None:
    """Safely unlinks raw, transcoded, partial, and thumbnail staging files for an ignored track."""
    resolved_staging = staging_dir.resolve()

    def _safe_unlink(candidate: Optional[Path | str]) -> None:
        if not candidate:
            return
        p = Path(candidate)
        try:
            resolved = p.resolve()
            if not (resolved.is_relative_to(resolved_staging) or "staging" in str(p)):
                return
            if p.exists() or p.is_symlink():
                p.unlink(missing_ok=True)
        except Exception as err:
            logger.warning("Failed to unlink staging file %s: %s", p, err)

    for path in extra_paths or []:
        _safe_unlink(path)

    thumbs_dir = staging_dir / "thumbnails"
    _safe_unlink(thumbs_dir / f"{track_id}.jpg")
    if thumbs_dir.exists():
        for scrub_p in thumbs_dir.glob(f"{track_id}_*.jpg"):
            _safe_unlink(scrub_p)

    if job_id and raw_filename:
        raw_stem = Path(raw_filename).stem
        transcoded_dir = staging_dir / "transcoded"
        if transcoded_dir.exists():
            for match in transcoded_dir.glob(f"{job_id}_{raw_stem}*.mkv*"):
                _safe_unlink(match)


async def _resolve_movie_duplicate_tracks(
    api: Any,
    job_id: str,
    disc_label: str,
    triage_plan: Any,
    track_durations: list[dict],
    raw_path_by_idx: dict[int, Path],
    gemini_matcher: Any,
    gemini_ready: bool,
    dev_tag: str = "",
) -> tuple[set[int], dict[int, str]]:
    """Resolves ambiguous localized movie clusters via title-card vision or deterministic priority."""
    from backend.intelligence.disc_triage import pick_deterministic_movie_winner

    dup_indices: set[int] = set(triage_plan.duplicate_movie_indices)
    dup_reasons: dict[int, str] = dict(triage_plan.duplicate_movie_reasons)

    if not triage_plan.is_movie_disc or not triage_plan.ambiguous_movie_clusters:
        return dup_indices, dup_reasons

    thumbs_dir = api.settings.staging_dir / "thumbnails"
    media_analyzer = getattr(api, "media_analyzer", None)
    can_visual = bool(
        gemini_ready
        and gemini_matcher is not None
        and hasattr(gemini_matcher, "select_english_feature_track")
        and media_analyzer is not None
        and hasattr(media_analyzer, "extract_frame_at")
    )

    for cluster_indices in triage_plan.ambiguous_movie_clusters:
        cluster_tracks = [t for t in track_durations if t["track_index"] in cluster_indices]
        if len(cluster_tracks) < 2:
            continue

        winner: Optional[dict] = None
        reason = ""
        if can_visual:
            temp_imgs: list[Path] = []
            movie_name = triage_plan.title_override or disc_label
            model_name = getattr(gemini_matcher, "model_name", None) or getattr(api.settings, "gemini_model", "gemini")
            try:
                candidates: list[dict] = []
                for ct in cluster_tracks:
                    tidx = ct["track_index"]
                    ct_path = raw_path_by_idx.get(tidx)
                    img_list: list[Path] = []
                    if ct_path and ct_path.exists():
                        first_ch_end = ct.get("first_chapter_end_sec")
                        dur = int(ct.get("duration_seconds") or 0)
                        open_ts = (
                            max(5, int(first_ch_end) - 3)
                            if isinstance(first_ch_end, int) and 15 <= first_ch_end <= 900
                            else max(15, int(dur * 0.045))
                        )
                        open_img = thumbs_dir / f"{job_id}_branch_t{tidx}_open.jpg"
                        temp_imgs.append(open_img)
                        extracted_open = await media_analyzer.extract_frame_at(ct_path, open_img, open_ts)
                        if extracted_open and extracted_open.exists():
                            img_list.append(extracted_open)
                        mid_ts = max(120, int(dur * 0.35)) if dur >= 360 else max(30, dur // 2)
                        if abs(mid_ts - open_ts) >= 30:
                            mid_img = thumbs_dir / f"{job_id}_branch_t{tidx}_mid.jpg"
                            temp_imgs.append(mid_img)
                            extracted_mid = await media_analyzer.extract_frame_at(ct_path, mid_img, mid_ts)
                            if extracted_mid and extracted_mid.exists():
                                img_list.append(extracted_mid)
                    candidates.append({
                        "track_index": tidx,
                        "raw_filename": ct.get("raw_filename"),
                        "duration_seconds": ct.get("duration_seconds"),
                        "source_file": ct.get("source_file"),
                        "raw_size_bytes": ct.get("raw_size_bytes"),
                        "video_bytes": ct.get("video_bytes"),
                        "audio_track_count": ct.get("audio_track_count"),
                        "max_audio_channels": ct.get("max_audio_channels"),
                        "has_lossless_audio": ct.get("has_lossless_audio"),
                        "has_english_surround": ct.get("has_english_surround"),
                        "audio_summary": ct.get("audio_summary"),
                        "video_stream_count": ct.get("video_stream_count"),
                        "image_paths": img_list,
                    })
                await api.emit_log(
                    f"{dev_tag}AI branch check ({model_name}): comparing {len(candidates)} title-card frame(s) for '{movie_name}'...",
                    "ai",
                )
                vis_res = await gemini_matcher.select_english_feature_track(
                    movie_name,
                    candidates,
                )
                if vis_res is not None:
                    winner_idx, vconf, vreason = vis_res
                    winner = next((ct for ct in cluster_tracks if ct["track_index"] == winner_idx), None)
                    if winner is not None:
                        reason = vreason or "Visual English title-card match"
                        await api.emit_log(
                            f"{dev_tag}AI branch result: kept Track #{winner['track_index'] + 1} "
                            f"('{winner['raw_filename']}', conf {vconf * 100:.0f}%) — {reason}",
                            "ai",
                        )
                if winner is None:
                    await api.emit_log(
                        f"{dev_tag}AI branch result: inconclusive for '{movie_name}'; using playlist priority.",
                        "ai",
                    )
            except Exception as vis_err:
                logger.debug("Visual movie branch selection skipped: %s", vis_err)
                await api.emit_log(
                    f"{dev_tag}AI branch check failed for '{movie_name}': {vis_err}",
                    "warning",
                )
            finally:
                for p in temp_imgs:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass

        if winner is None:
            winner, reason = pick_deterministic_movie_winner(cluster_tracks)

        w_idx = winner["track_index"]
        w_name = winner.get("raw_filename") or f"track #{w_idx + 1}"
        for other in cluster_tracks:
            ot_idx = other["track_index"]
            if ot_idx != w_idx:
                dup_indices.add(ot_idx)
                dup_reasons[ot_idx] = f"Localized alternate playlist of main feature ({w_name}; {reason})"

    if len(dup_indices | set(triage_plan.skipped_extra_indices)) >= len(track_durations):
        dup_indices.clear()
        dup_reasons.clear()

    return dup_indices, dup_reasons


async def process_ripped_tracks(
    job_id: str,
    disc_label: str,
    disc_type: str,
    raw_output_dir: Path,
    device_path: Optional[str] = None,
    salvaged_filenames: Optional[set[str]] = None,
    disc_fingerprint: Optional[str] = None,
    forced_profile_id: Optional[str] = None,
    is_selective: bool = False,
):
    api = _api()
    dev_tag = f"[{device_path}] " if device_path else ""
    salvaged_set = set(salvaged_filenames or set())
    try:
        def track_sort_key(p: Path) -> int:
            m = re.search(r'_t(\d+)', p.stem)
            if m:
                return int(m.group(1))
            m = re.search(r'title_(\d+)', p.stem)
            if m:
                return int(m.group(1))
            m = re.search(r'(\d+)', p.stem)
            return int(m.group(1)) if m else 999

        ripped_files = sorted(
            [f for f in raw_output_dir.iterdir() if f.is_file() and f.suffix.lower() in ('.mkv', '.vob', '.mp4')],
            key=track_sort_key,
        )
        if not ripped_files:
            raise RuntimeError(f"No video tracks found in {raw_output_dir}")

        # If disc_label is generic, recover the internal title from MakeMKV's output filename if present
        if api.is_generic_disc_label(disc_label) and ripped_files:
            non_salvaged_files = [f for f in ripped_files if not f.name.startswith("salvaged_t")]
            if non_salvaged_files:
                stem_prefix = re.sub(r'_t\d+$', '', non_salvaged_files[0].stem).strip()
                clean_stem = re.sub(r'[-_][A-Za-z]\d*$', '', stem_prefix).strip()
                if len(clean_stem) > 2 and clean_stem.lower() != "salvaged" and not api.is_generic_disc_label(clean_stem):
                    disc_label = clean_stem
                    await api.job_store.update_job(job_id, disc_label=disc_label)

        await api.job_store.update_job(job_id, status="transcoding", progress=0.0)

        # 1. Probe ripped tracks up front (durations, resolutions, chapters, raw sizes, MakeMKV metadata)
        makemkv_meta_by_file: dict[str, dict] = {}
        mkv_meta_path = raw_output_dir / MAKEMKV_META_FILENAME
        if mkv_meta_path.exists():
            try:
                loaded_meta = json.loads(mkv_meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded_meta, dict):
                    makemkv_meta_by_file = loaded_meta
            except Exception as meta_read_err:
                logger.debug("Could not read MakeMKV metadata sidecar %s: %s", mkv_meta_path, meta_read_err)

        track_durations = []
        raw_path_by_idx: dict[int, Path] = {}
        for idx, raw_file in enumerate(ripped_files):
            m = re.search(r'_t(\d+)', raw_file.stem)
            actual_track_idx = int(m.group(1)) if m else idx
            raw_path_by_idx[actual_track_idx] = raw_file
            dur = await api.media_analyzer.get_duration(raw_file)
            v_bytes = 0
            v_frames = 0
            v_width = 0
            v_height = 0
            chapter_count: Optional[int] = None
            first_chapter_end_sec: Optional[int] = None
            raw_size_bytes = 0
            audio_track_count = 0
            max_audio_channels = 0
            has_lossless_audio = False
            has_english_surround = False
            audio_summary = ""
            video_stream_count = 0
            mkv_meta = makemkv_meta_by_file.get(raw_file.name) or {}
            try:
                raw_size_bytes = int(raw_file.stat().st_size)
            except Exception:
                pass
            try:
                probe_info = await api.media_analyzer.probe(raw_file)
                if isinstance(probe_info, dict):
                    streams = probe_info.get("streams") or []
                    video_stream_count = sum(
                        1 for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"
                    )
                    v_stream = next(
                        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
                        None,
                    )
                    if isinstance(v_stream, dict):
                        v_width = int(v_stream.get("width") or 0)
                        v_height = int(v_stream.get("height") or 0)
                        tags = v_stream.get("tags") or {}
                        for tk, tv in tags.items():
                            if tk.startswith("NUMBER_OF_BYTES"):
                                v_bytes = int(tv or 0)
                            elif tk.startswith("NUMBER_OF_FRAMES"):
                                v_frames = int(tv or 0)
                    audio_streams = [
                        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
                    ]
                    audio_track_count = len(audio_streams)
                    audio_parts: list[str] = []
                    for a_idx, a_stream in enumerate(audio_streams):
                        codec = str(a_stream.get("codec_name") or "").lower()
                        profile = str(a_stream.get("profile") or "").lower()
                        ch = int(a_stream.get("channels") or 0)
                        a_tags = a_stream.get("tags") or {}
                        lang = str(a_tags.get("language") or a_tags.get("LANGUAGE") or "").strip().lower()
                        title = str(a_tags.get("title") or a_tags.get("TITLE") or "").strip()
                        title_low = title.lower()
                        if ch > max_audio_channels:
                            max_audio_channels = ch
                        if (
                            codec in ("truehd", "flac", "mlp")
                            or codec.startswith("pcm_")
                            or (codec == "dts" and any(k in profile for k in ("hd", "ma", "hra")))
                        ):
                            has_lossless_audio = True
                        if (
                            ch >= 6
                            and lang in ("", "eng", "en", "und")
                            and not any(k in title_low for k in ("commentary", "descriptive", "audio description"))
                        ):
                            has_english_surround = True
                        if a_idx < 4:
                            ch_label = {8: "7.1", 6: "5.1", 2: "2.0", 1: "1.0"}.get(
                                ch, f"{ch}ch" if ch > 0 else ""
                            )
                            part_tokens = [tok for tok in (codec or "audio", ch_label) if tok]
                            part = " ".join(part_tokens)
                            if lang:
                                part += f" ({lang})"
                            if title and any(k in title_low for k in ("commentary", "stereo", "surround", "descriptive")):
                                part += f" [{title[:24]}]"
                            audio_parts.append(part)
                    audio_summary = ", ".join(audio_parts)
                    chapters_list = probe_info.get("chapters")
                    if isinstance(chapters_list, list):
                        chapter_count = len(chapters_list)
                        if chapters_list and isinstance(chapters_list[0], dict):
                            try:
                                end_val = float(chapters_list[0].get("end_time") or 0)
                                if end_val > 0:
                                    first_chapter_end_sec = int(round(end_val))
                            except (TypeError, ValueError):
                                pass
            except Exception:
                pass
            if chapter_count is None and isinstance(mkv_meta.get("chapters"), int):
                chapter_count = mkv_meta["chapters"]
            res_str = f"{v_width}x{v_height}" if (v_width > 0 and v_height > 0) else None
            track_durations.append({
                "id": f"{job_id}_t{actual_track_idx+1:02d}",
                "duration_seconds": dur,
                "track_index": actual_track_idx,
                "raw_filename": raw_file.name,
                "video_bytes": v_bytes,
                "video_frames": v_frames,
                "video_width": v_width,
                "video_height": v_height,
                "resolution": res_str,
                "raw_size_bytes": raw_size_bytes,
                "audio_track_count": audio_track_count,
                "max_audio_channels": max_audio_channels,
                "has_lossless_audio": has_lossless_audio,
                "has_english_surround": has_english_surround,
                "audio_summary": audio_summary,
                "video_stream_count": video_stream_count,
                "chapter_count": chapter_count,
                "first_chapter_end_sec": first_chapter_end_sec,
                "source_file": mkv_meta.get("source_file"),
                "segment_map": mkv_meta.get("segment_map"),
            })

        # Determine disc resolution tier across all probed tracks (fallback to _probe_video_size)
        job = await api.job_store.get_job(job_id)
        effective_disc_type = (job.get("disc_type") if job else None) or disc_type
        max_w = max((t.get("video_width") or 0 for t in track_durations), default=0)
        max_h = max((t.get("video_height") or 0 for t in track_durations), default=0)
        if max_w == 0 and max_h == 0 and ripped_files:
            try:
                max_w, max_h = await asyncio.to_thread(api._probe_video_size, ripped_files[0])
            except Exception as e:
                logger.warning("Could not probe resolution of %s: %s", ripped_files[0], e)
        if max_h >= 1440 or max_w >= 2560:
            effective_disc_type = "4K"
            await api.job_store.update_job(job_id, disc_type="4K")
        elif max_h >= 720 or max_w >= 1280:
            if effective_disc_type != "4K":
                effective_disc_type = "BD"
                await api.job_store.update_job(job_id, disc_type="BD")

        # 2. Pre-Transcode AI Disc Triage (multimodal: preview keyframes + optional subtitles + metadata)
        from backend.intelligence.disc_triage import TriagePlan, build_triage_plan

        triage_frames: list[Path] = []
        triage_subs = ""
        primary_raw_path: Optional[Path] = None
        primary_dur = 0
        frame_fn = None
        thumbs_dir: Optional[Path] = None
        if track_durations:
            primary_track = max(
                track_durations,
                key=lambda t: (int(t.get("duration_seconds") or 0), int(t.get("raw_size_bytes") or 0)),
            )
            primary_raw_path = raw_path_by_idx.get(primary_track["track_index"])
            primary_dur = int(primary_track.get("duration_seconds") or 0)
            if primary_raw_path and primary_raw_path.exists() and getattr(api, "media_analyzer", None):
                thumbs_dir = api.settings.staging_dir / "thumbnails"
                frame_fn = getattr(api.media_analyzer, "extract_triage_preview_frames", None)
                if frame_fn is not None:
                    try:
                        frame_res = frame_fn(
                            primary_raw_path,
                            thumbs_dir,
                            job_id,
                            duration_sec=primary_dur,
                        )
                        if inspect.isawaitable(frame_res):
                            frame_res = await frame_res
                        if isinstance(frame_res, list):
                            triage_frames = [Path(p) for p in frame_res if isinstance(p, (str, Path)) and Path(p).exists()]
                    except Exception as frame_err:
                        logger.debug("Pre-transcode triage frame extraction skipped: %s", frame_err)

                needs_sub_hint = api.is_generic_disc_label(disc_label) or not api.is_title_confirmed(
                    disc_label, effective_disc_type
                )
                sub_fn = getattr(api.media_analyzer, "extract_subtitles_sample", None)
                if needs_sub_hint and sub_fn is not None:
                    try:
                        sub_call = sub_fn(primary_raw_path, max_duration_sec=180)
                        if inspect.isawaitable(sub_call):
                            sub_res = await asyncio.wait_for(sub_call, timeout=12.0)
                        else:
                            sub_res = sub_call
                        if isinstance(sub_res, str):
                            triage_subs = sub_res.strip()[:1500]
                    except Exception as sub_err:
                        logger.debug("Pre-transcode triage subtitle sample skipped: %s", sub_err)

        triage_plan = TriagePlan()
        raw_triage = None
        gemini_matcher = getattr(api, "gemini_matcher", None)
        gemini_ready = bool(
            getattr(api.settings, "pre_transcode_ai_triage", True)
            and getattr(api.settings, "gemini_api_key", "")
            and gemini_matcher is not None
            and getattr(gemini_matcher, "api_key", "")
            and (getattr(gemini_matcher, "client", None) is not None or hasattr(gemini_matcher, "legacy_model"))
        )
        if gemini_ready:
            triage_model = getattr(gemini_matcher, "model_name", None) or getattr(api.settings, "gemini_model", "gemini")
            await api.emit_log(
                f"{dev_tag}AI disc triage ({triage_model}): analyzing '{disc_label}' ({len(track_durations)} track(s), {len(triage_frames)} frame(s))...",
                "ai",
            )
            def _is_empty_or_blocked_triage_error(exc: Exception) -> bool:
                msg = (str(exc) or "").lower()
                return any(tok in msg for tok in ("empty response", "safety", "blocked", "prohibited"))

            try:
                try:
                    raw_triage = await gemini_matcher.triage_disc(
                        disc_label,
                        effective_disc_type,
                        track_durations,
                        sample_images=triage_frames,
                        subtitles_sample=triage_subs,
                    )
                except Exception as first_err:
                    if not (triage_frames and _is_empty_or_blocked_triage_error(first_err)):
                        raise
                    last_triage_err: Exception = first_err
                    # Tier 2: retry once with 3 alternate preview frames
                    alt_frames: list[Path] = []
                    if frame_fn is not None and primary_raw_path is not None and thumbs_dir is not None:
                        try:
                            sig = inspect.signature(frame_fn)
                            accepts_alt = (
                                ("fractions" in sig.parameters and "suffix" in sig.parameters)
                                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                            )
                        except (TypeError, ValueError):
                            accepts_alt = False
                        if accepts_alt:
                            try:
                                alt_res = frame_fn(
                                    primary_raw_path,
                                    thumbs_dir,
                                    job_id,
                                    duration_sec=primary_dur,
                                    fractions=(0.25, 0.55, 0.85),
                                    suffix="alt",
                                )
                                if inspect.isawaitable(alt_res):
                                    alt_res = await alt_res
                                if isinstance(alt_res, list):
                                    alt_frames = [
                                        Path(p) for p in alt_res
                                        if isinstance(p, (str, Path)) and Path(p).exists()
                                    ]
                            except Exception as alt_extract_err:
                                logger.debug("Alternate triage frame extraction failed: %s", alt_extract_err)
                    if alt_frames:
                        await api.emit_log(
                            f"{dev_tag}Pre-transcode AI disc triage returned an empty/blocked response; retrying with 3 alternate preview frames...",
                            "warning",
                        )
                        try:
                            raw_triage = await gemini_matcher.triage_disc(
                                disc_label,
                                effective_disc_type,
                                track_durations,
                                sample_images=alt_frames,
                                subtitles_sample=triage_subs,
                            )
                            triage_frames = alt_frames
                        except Exception as second_err:
                            if not _is_empty_or_blocked_triage_error(second_err):
                                raise
                            last_triage_err = second_err
                    # Tier 3: text-only triage fallback (metadata + subtitles, no images)
                    if raw_triage is None:
                        await api.emit_log(
                            f"{dev_tag}Retrying pre-transcode AI disc triage without images (metadata/subtitles only)...",
                            "warning",
                        )
                        try:
                            raw_triage = await gemini_matcher.triage_disc(
                                disc_label,
                                effective_disc_type,
                                track_durations,
                                sample_images=[],
                                subtitles_sample=triage_subs,
                            )
                        except Exception:
                            raise last_triage_err
                triage_plan = build_triage_plan(
                    raw_triage,
                    track_durations,
                    exclude_extras=getattr(api.settings, "exclude_extras", True),
                    skip_play_all_tracks=getattr(api.settings, "skip_play_all_tracks", True),
                )
                triage_kind = "Movie" if triage_plan.is_movie_disc else (
                    raw_triage.media_type.upper() if raw_triage else "UNKNOWN"
                )
                triage_year_tag = f" ({triage_plan.year_override})" if triage_plan.year_override else ""
                style_tag = (
                    f", style={triage_plan.animation_style_override}"
                    if triage_plan.animation_style_override
                    else ""
                )
                season_tag = (
                    f", season={triage_plan.season_override}"
                    if triage_plan.season_override is not None
                    else ""
                )
                await api.emit_log(
                    f"{dev_tag}AI disc triage: {triage_kind} '{triage_plan.title_override or disc_label}'{triage_year_tag} "
                    f"(conf {triage_plan.confidence*100:.0f}%{season_tag}{style_tag}, pre-skip extras={len(triage_plan.skipped_extra_indices)}, "
                    f"play-all={len(triage_plan.ai_play_all_indices)}).",
                    "ai",
                )
            except Exception as triage_err:
                logger.warning("Pre-transcode AI disc triage failed for '%s': %s", disc_label, triage_err)
                await api.emit_log(
                    f"{dev_tag}Pre-transcode AI disc triage skipped due to error ({triage_err}); using deterministic catalog matching.",
                    "warning",
                )

        movie_duplicate_indices, movie_duplicate_reasons = await _resolve_movie_duplicate_tracks(
            api=api,
            job_id=job_id,
            disc_label=disc_label,
            triage_plan=triage_plan,
            track_durations=track_durations,
            raw_path_by_idx=raw_path_by_idx,
            gemini_matcher=gemini_matcher,
            gemini_ready=gemini_ready,
            dev_tag=dev_tag,
        )
        if movie_duplicate_indices:
            dup_names = ", ".join(
                f"{t['raw_filename']} (#{t['track_index'] + 1})"
                for t in track_durations
                if t["track_index"] in movie_duplicate_indices
            )
            await api.emit_log(
                f"{dev_tag}Auto-skipping {len(movie_duplicate_indices)} duplicate/partial movie track(s): {dup_names}.",
                "ai",
            )

        # 3. Disc Metadata Lookup & Quality Profile Resolution
        show_hint, season_hint, disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
        boxset_matched = False
        tmdb_movie_runtime_sec: Optional[int] = None
        movie_meta: Optional[dict] = None
        if triage_plan.is_movie_disc:
            show_hint = triage_plan.title_override or show_hint
            season_hint = None
            canonical_eps = []
            show_meta = None
            show_year = triage_plan.year_override
            search_movie_fn = getattr(api.metadata_fetcher, "search_movie", None)
            if callable(search_movie_fn):
                try:
                    res_meta = await search_movie_fn(show_hint, year=show_year)
                    if isinstance(res_meta, dict) and res_meta.get("title"):
                        movie_meta = res_meta
                        show_year = show_year or movie_meta.get("year")
                        tmdb_movie_runtime_sec = movie_meta.get("runtime_seconds")
                        year_str = f" ({movie_meta['year']})" if movie_meta.get("year") else ""
                        rt_min = movie_meta.get("runtime_minutes")
                        if rt_min:
                            await api.emit_log(
                                f"{dev_tag}TMDB verified Movie: '{movie_meta['title']}'{year_str} (runtime {rt_min}m).",
                                "ai",
                            )
                except Exception as mv_err:
                    logger.debug("TMDB movie lookup failed for '%s': %s", show_hint, mv_err)
            from backend.core.quality_profiles import is_series_animated
            is_anim = (
                triage_plan.is_animated_override
                if triage_plan.is_animated_override is not None
                else (
                    True
                    if (movie_meta and movie_meta.get("is_animated") is True)
                    else is_series_animated(show_hint)
                )
            )
            year_note = f" ({show_year})" if show_year else ""
            await api.emit_log(
                f"{dev_tag}Pre-transcode triage identified Movie: '{show_hint}'{year_note}. "
                f"Bypassing TV catalog lookup and TV Play-All detection.",
                "ai",
            )
        else:
            clean_hint_alnum = re.sub(r"[^A-Za-z0-9]", "", show_hint or "")
            hint_is_generic_or_numeric = (
                api.is_generic_disc_label(show_hint)
                or (bool(clean_hint_alnum) and clean_hint_alnum.isdigit())
            )
            if triage_plan.title_override and hint_is_generic_or_numeric:
                prev_hint = show_hint
                show_hint = triage_plan.title_override
                await api.emit_log(
                    f"{dev_tag}Adopted AI triage show title '{show_hint}' (replacing generic/numeric label '{prev_hint or disc_label}').",
                    "ai",
                )
            bs_registry = getattr(api.metadata_fetcher, "boxset_registry", None)
            if bs_registry is not None:
                boxset_hit = bs_registry.match_disc(
                    show_hint, disc_label, season_hint, disc_num, disc_fingerprint=disc_fingerprint
                )
                if isinstance(boxset_hit, tuple) and len(boxset_hit) == 3:
                    bs_profile, bs_season, bs_disc = boxset_hit
                    if bs_profile is not None:
                        boxset_matched = True
                    if isinstance(bs_profile, dict) and bs_profile.get("series_name"):
                        show_hint = bs_profile["series_name"]
                    if bs_season is not None:
                        season_hint = bs_season
                    if bs_disc is not None:
                        disc_num = bs_disc
            await api.emit_log(f"{dev_tag}Querying TV episode catalogs for '{show_hint}'...", "info")
            canonical_eps = await api.metadata_fetcher.get_canonical_episodes(show_hint, None)
            await api.emit_log(f"{dev_tag}Found {len(canonical_eps)} canonical episodes for {show_hint}.", "info")
            show_meta = await api.metadata_fetcher.search_show(show_hint) if show_hint else None
            if (
                not canonical_eps
                and triage_plan.title_override
                and triage_plan.title_override.lower() != (show_hint or "").lower()
            ):
                alt_eps = await api.metadata_fetcher.get_canonical_episodes(triage_plan.title_override, None)
                alt_meta = await api.metadata_fetcher.search_show(triage_plan.title_override)
                if alt_eps or alt_meta:
                    show_hint = triage_plan.title_override
                    canonical_eps = alt_eps
                    show_meta = alt_meta
                    await api.emit_log(
                        f"{dev_tag}Adopted AI triage show title '{show_hint}' ({len(canonical_eps)} canonical episodes).",
                        "ai",
                    )
            show_year = (show_meta.get("year") if show_meta else None) or triage_plan.year_override
            if season_hint is None and triage_plan.season_override is not None:
                season_hint = triage_plan.season_override
            is_anim = await api.metadata_fetcher.is_show_animated(show_hint)
            if not is_anim and triage_plan.is_animated_override is True:
                is_anim = True
            if show_meta is None and show_hint and not api.is_generic_disc_label(show_hint):
                search_movie_fn = getattr(api.metadata_fetcher, "search_movie", None)
                if callable(search_movie_fn):
                    try:
                        res_meta = await search_movie_fn(show_hint, year=show_year)
                        if isinstance(res_meta, dict) and res_meta.get("title"):
                            movie_meta = res_meta
                            show_year = show_year or movie_meta.get("year")
                            if not is_anim and movie_meta.get("is_animated") is True:
                                is_anim = True
                    except Exception as mv_err:
                        logger.debug("Fallback TMDB movie lookup failed for '%s': %s", show_hint, mv_err)

        # Resolve Quality Profile for this disc
        from backend.core.quality_profiles import PROFILES, is_series_animated, resolve_quality_profile
        override_prof = forced_profile_id or (api.drive_manager.get_profile_override(device_path) if device_path else None)
        requested_prof = override_prof or getattr(api.settings, "quality_profile", "auto")
        is_auto_mode = (requested_prof or "auto").lower().strip() == "auto"
        is_anim_hint: Optional[bool]
        if is_anim:
            is_anim_hint = True
        elif triage_plan.is_animated_override is False or (movie_meta and movie_meta.get("is_animated") is False):
            is_anim_hint = False
        else:
            is_anim_hint = None

        active_profile = resolve_quality_profile(
            requested_profile=requested_prof,
            disc_type=effective_disc_type,
            series_name=show_hint,
            disc_label=disc_label,
            is_animated_hint=is_anim_hint,
            animation_style=triage_plan.animation_style_override,
        )

        # Last-resort pause if Auto profile remains uncertain and Pause on Uncertain Profile is enabled
        is_4k_disc = (effective_disc_type or "").strip().upper() in ("4K", "UHD", "4K UHD", "4K-UHD")
        triage_has_style = (
            triage_plan.confidence >= 0.80
            and (
                triage_plan.is_animated_override is not None
                or triage_plan.animation_style_override in ("none", "2d", "3d_cgi")
            )
        )
        known_title_match = bool(
            boxset_matched
            or show_meta is not None
            or movie_meta is not None
            or is_series_animated(show_hint)
            or is_series_animated(disc_label)
        )
        profile_is_certain = bool(
            not is_auto_mode
            or is_4k_disc
            or known_title_match
            or triage_has_style
        )
        ai_expected_or_generic = bool(
            (getattr(api.settings, "pre_transcode_ai_triage", True) and getattr(api.settings, "gemini_api_key", ""))
            or api.is_generic_disc_label(disc_label)
        )
        user_confirmed_profile = False
        if (
            not profile_is_certain
            and ai_expected_or_generic
            and getattr(api.settings, "pause_on_uncertain_profile", True)
            and getattr(api.settings, "transcode_enabled", False)
        ):
            preview_urls = [f"/thumbnails/{p.name}" for p in triage_frames if p.exists()]
            triage_reason = (
                raw_triage.reasoning
                if (raw_triage and getattr(raw_triage, "reasoning", None))
                else f"Could not confidently confirm Live Action vs. Animation for '{disc_label}'. Choose a profile to begin transcoding."
            )
            confirm_event = asyncio.Event()
            confirm_state = {
                "event": confirm_event,
                "profile_id": None,
                "job_id": job_id,
                "disc_label": disc_label,
                "disc_type": effective_disc_type,
                "raw_dir": str(raw_output_dir),
                "device_path": device_path,
                "preview_thumbnails": preview_urls,
                "triage_reasoning": triage_reason,
                "suggested_profile": active_profile.id,
            }
            api.pending_profile_confirmations[job_id] = confirm_state
            await api.job_store.update_job(job_id, status="awaiting_profile", active_profile=active_profile.id)

            awaiting_payload = {
                "job_id": job_id,
                "optical_device": device_path or "SSD Staging",
                "stage": "awaiting_profile",
                "status": "awaiting_profile",
                "progress": 0.0,
                "is_active_encode": False,
                "total_tracks": len(ripped_files),
                "operation": f"Awaiting transcode profile confirmation for {disc_label}",
                "disc_label": disc_label,
                "disc_type": effective_disc_type,
                "active_profile": active_profile.id,
                "profile_id": active_profile.id,
                "profile_name": active_profile.name,
                "encoder_type": active_profile.encoder_type,
                "preview_thumbnails": preview_urls,
                "triage_reasoning": triage_reason,
                "suggested_profile": active_profile.id,
                "force_progress_update": True,
            }
            api.active_job_progress_cache[job_id] = dict(awaiting_payload)
            await api.broadcast_ws("job_progress", awaiting_payload)
            await api.emit_log(
                f"{dev_tag}Transcoding paused for '{disc_label}' — uncertain auto-profile. "
                f"Confirm Live Action vs. Animation in Transcoding Queue.",
                "warning",
            )
            try:
                await confirm_event.wait()
            finally:
                api.pending_profile_confirmations.pop(job_id, None)

            chosen_id = confirm_state.get("profile_id")
            if chosen_id and chosen_id in PROFILES:
                active_profile = PROFILES[chosen_id]
                user_confirmed_profile = True
            await api.job_store.update_job(job_id, status="transcoding", active_profile=active_profile.id)
        else:
            await api.job_store.update_job(job_id, active_profile=active_profile.id)

        anim_note = (
            f" [Auto-detected {triage_plan.animation_style_override.upper()}]"
            if triage_plan.animation_style_override in ("2d", "3d_cgi")
            else (" [Auto-detected Animation]" if is_anim else "")
        )
        await api.emit_log(
            f"{dev_tag}Applied Quality Profile: '{active_profile.name}' "
            f"({active_profile.encoder.upper()} {'CRF' if active_profile.encoder_type == 'cpu' else 'CQ'} {active_profile.quality}){anim_note}",
            "info",
        )

        # 4. Pre-compute deterministic catalog mapping & Play-All / Extra skips
        if triage_plan.is_movie_disc:
            catalog_map = {}
            play_all_indices: set[int] = set()
        else:
            catalog_matches = api.metadata_fetcher.map_disc_tracks_deterministically(
                show_hint, season_hint or 1, disc_num, track_durations, canonical_eps,
                raw_label=disc_label, disc_fingerprint=disc_fingerprint,
            )
            catalog_map = {m["track_id"]: m for m in catalog_matches}

            # Detect redundant Play-All marathon compilations to skip transcoding
            play_all_indices = set()
            if getattr(api.settings, "skip_play_all_tracks", True):
                play_all_indices = detect_play_all_tracks(track_durations, catalog_map, effective_disc_type)
                protected_ai_play_all = filter_protected_skip_indices(
                    triage_plan.ai_play_all_indices,
                    track_durations,
                    catalog_map,
                )
                play_all_indices.update(protected_ai_play_all)
                if play_all_indices:
                    non_play_all_tracks = [
                        t for t in track_durations if t["track_index"] not in play_all_indices
                    ]
                    if non_play_all_tracks:
                        remapped = api.metadata_fetcher.map_disc_tracks_deterministically(
                            show_hint, season_hint or 1, disc_num, non_play_all_tracks, canonical_eps,
                            raw_label=disc_label, disc_fingerprint=disc_fingerprint,
                        )
                        for rm in remapped:
                            catalog_map[rm["track_id"]] = rm

        ai_skipped_extra_indices = (
            filter_protected_skip_indices(
                set(triage_plan.skipped_extra_indices),
                track_durations,
                catalog_map,
            )
            - play_all_indices
            - movie_duplicate_indices
        )
        if is_selective:
            play_all_indices = set()
            movie_duplicate_indices = set()
            ai_skipped_extra_indices = set()

        has_tmdb_runtime_feature = bool(
            tmdb_movie_runtime_sec
            and any(
                abs(int(td.get("duration_seconds") or 0) - tmdb_movie_runtime_sec)
                <= max(300, int(tmdb_movie_runtime_sec * 0.12))
                for td in track_durations
                if td["track_index"] not in movie_duplicate_indices
                and td["track_index"] not in ai_skipped_extra_indices
            )
        )

        def _is_skipped_entry(td: dict) -> bool:
            if is_selective:
                return False
            if td["track_index"] in play_all_indices:
                return True
            if td["track_index"] in movie_duplicate_indices:
                return True
            if td["track_index"] in ai_skipped_extra_indices:
                return True
            ce = catalog_map.get(td["id"]) or {}
            return bool(ce.get("is_duplicate_cut")) or (
                "Duplicate Play-All Track" in (ce.get("canonical_title") or "")
            )

        total_tracks = len(ripped_files)
        track_weights: list[float] = [
            api.compute_track_transcode_weight(
                td["duration_seconds"],
                td.get("video_width", 0),
                td.get("video_height", 0),
                effective_disc_type,
            )
            for td in track_durations
        ]
        skipped_track_positions: set[int] = {
            i for i in range(total_tracks) if _is_skipped_entry(track_durations[i])
        }
        track_progresses: dict[int, float] = {
            i: (100.0 if _is_skipped_entry(track_durations[i]) else 0.0)
            for i in range(total_tracks)
        }
        track_fps: dict[int, float] = {}
        track_etas: dict[int, int] = {}
        active_track_indices: set[int] = set()
        remote_track_indices: set[int] = set()
        progress_lock = asyncio.Lock()
        ai_match_lock = asyncio.Lock()
        logged_missing_ai_key = False
        boxset_track_ids = {
            tid
            for tid, entry in catalog_map.items()
            if "box set" in str(entry.get("reasoning") or "").lower()
        }
        last_ws_time = 0.0
        manually_ignored_tracks: set[str] = set()
        track_tasks: dict[str, asyncio.Task] = {}
        track_meta_by_id: dict[str, dict] = {}
        for i, raw_f in enumerate(ripped_files):
            td = track_durations[i]
            track_meta_by_id[td["id"]] = {
                "idx": i,
                "track_index": td["track_index"],
                "raw_file": raw_f,
                "duration_seconds": td["duration_seconds"],
                "transcode_out": api.settings.staging_dir / "transcoded" / f"{job_id}_{raw_f.stem}_h265.mkv",
            }

        async def emit_disc_progress(
            force_active: Optional[bool] = None,
            custom_op: Optional[str] = None,
            force_progress_update: bool = False,
        ):
            nonlocal last_ws_time
            now = time.monotonic()
            overall_pct = api.compute_weighted_overall_progress(
                track_progresses,
                track_weights,
                skipped_indices=skipped_track_positions,
            )
            total_fps = sum(track_fps.values())
            track_eta = max(track_etas.values(), default=0)
            curr_active = sorted(list(active_track_indices))
            curr_remote = sorted(list(remote_track_indices))
            is_active = force_active if force_active is not None else (len(curr_active) > 0)
            completed_tracks_count = sum(1 for p in track_progresses.values() if p >= 99.9)

            if overall_pct >= 99.9 or not is_active:
                disc_eta = 0 if overall_pct >= 99.9 else track_eta
            else:
                if total_fps > 5.0:
                    speed_ratio = max(0.2, total_fps / 24.0)
                elif active_profile.encoder_type == "nvenc":
                    speed_ratio = 4.5
                else:
                    speed_ratio = 1.0

                total_rem_sec = 0.0
                for i in range(total_tracks):
                    pct = track_progresses.get(i, 0.0)
                    if pct >= 99.9 or i in skipped_track_positions:
                        continue
                    dur = track_durations[i]["duration_seconds"] if i < len(track_durations) else 1500
                    if (i + 1) in active_track_indices:
                        t_eta = track_etas.get(i, 0)
                        if t_eta > 0:
                            total_rem_sec += t_eta
                        else:
                            rem_ratio = max(0.0, (100.0 - pct) / 100.0)
                            total_rem_sec += (dur * rem_ratio) / speed_ratio
                    else:
                        total_rem_sec += dur / speed_ratio

                disc_eta = max(track_eta, int(total_rem_sec))

            if len(curr_active) > 1:
                track_str = ", ".join(str(t) for t in curr_active)
                op = custom_op or f"Transcoding tracks {track_str} of {total_tracks} ({total_fps:.0f} fps total)"
                display_track_pct = sum(track_progresses[t - 1] for t in curr_active) / len(curr_active)
                primary_idx = curr_active[0]
            elif len(curr_active) == 1:
                primary_idx = curr_active[0]
                display_track_pct = track_progresses.get(primary_idx - 1, 0.0)
                op = custom_op or f"Transcoding track {primary_idx}/{total_tracks} ({total_fps:.0f} fps)"
            else:
                primary_idx = total_tracks
                display_track_pct = 100.0 if overall_pct >= 99.9 else 0.0
                op = custom_op or ("Finalizing tracks..." if overall_pct >= 99.9 else f"Waiting for transcode slot ({total_tracks} tracks)...")

            last_ws_time = now
            payload = {
                "job_id": job_id,
                "optical_device": device_path,
                "track_id": f"{job_id}_t{primary_idx:02d}",
                "stage": "transcoding" if overall_pct < 100.0 else "finalizing",
                "progress": round(overall_pct, 1),
                "track_progress": round(display_track_pct, 1),
                "tracks_progress": [round(track_progresses.get(i, 0.0), 1) for i in range(total_tracks)],
                "tracks_eta": [track_etas.get(i, 0) for i in range(total_tracks)],
                "tracks_duration": [int(track_durations[i]["duration_seconds"] or 0) for i in range(total_tracks)],
                "tracks_weight": [track_weights[i] for i in range(total_tracks)],
                "tracks_resolution": [track_durations[i].get("resolution") for i in range(total_tracks)],
                "tracks_size_bytes": [int(track_durations[i].get("raw_size_bytes") or 0) for i in range(total_tracks)],
                "tracks_id": [track_durations[i]["id"] for i in range(total_tracks)],
                "tracks_filename": [track_durations[i]["raw_filename"] for i in range(total_tracks)],
                "tracks_ignored": [i in skipped_track_positions for i in range(total_tracks)],
                "track_index": primary_idx,
                "total_tracks": total_tracks,
                "completed_tracks_count": completed_tracks_count,
                "active_track_indices": curr_active,
                "remote_track_indices": curr_remote,
                "active_transcodes_count": len(curr_active),
                "fps": round(total_fps, 1),
                "eta": disc_eta,
                "track_eta": track_eta,
                "disc_eta": disc_eta,
                "total_eta": disc_eta,
                "is_active_encode": is_active,
                "operation": op,
                "disc_label": disc_label,
                "active_profile": active_profile.id,
                "profile_id": active_profile.id,
                "profile_name": active_profile.name,
                "encoder_type": active_profile.encoder_type,
                "encoder_name": "NVIDIA NVENC" if active_profile.encoder_type == "nvenc" else "CPU x265",
                "quality_val": (
                    active_profile.quality
                    if (user_confirmed_profile or forced_profile_id or override_prof or is_auto_mode)
                    else getattr(api.settings, "handbrake_quality", active_profile.quality)
                ),
                "disc_type": effective_disc_type,
            }
            if force_progress_update:
                payload["force_progress_update"] = True
            api.active_job_progress_cache[job_id] = dict(payload)
            await api.broadcast_ws("job_progress", payload)
            await api.job_store.update_job(job_id, progress=overall_pct, eta_seconds=disc_eta)

        async def ignore_track(track_id: str, reason: Optional[str] = None) -> dict:
            meta = track_meta_by_id.get(track_id)
            if not meta:
                raise KeyError(track_id)

            existing = await api.job_store.get_track(track_id)
            if existing and existing.get("status") == "exported":
                raise ValueError("Track has already been exported to library")

            idx = meta["idx"]
            actual_track_idx = meta["track_index"]
            raw_file = meta["raw_file"]
            dur = meta["duration_seconds"]
            transcode_out = meta["transcode_out"]

            if track_id in manually_ignored_tracks or idx in skipped_track_positions:
                return {"status": "already_ignored", "track_id": track_id, "job_id": job_id}

            manually_ignored_tracks.add(track_id)
            async with progress_lock:
                skipped_track_positions.add(idx)
                track_progresses[idx] = 100.0
                active_track_indices.discard(idx + 1)
                remote_track_indices.discard(idx + 1)
                track_fps.pop(idx, None)
                track_etas.pop(idx, None)

            await api.transcoder.cancel(raw_file)
            task = track_tasks.get(track_id)
            if task and not task.done():
                task.cancel()
                try:
                    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=5.0)
                except asyncio.TimeoutError:
                    pass

            if not existing:
                await api.job_store.add_track(
                    track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file)
                )
            preserved_title = (
                existing.get("canonical_title")
                if existing and existing.get("canonical_title")
                else "Manually Ignored (Skipped)"
            )
            await api.job_store.update_track(
                track_id,
                status="ignored",
                canonical_title=preserved_title,
                reasoning=reason or "Manually ignored from Transcoding Queue",
            )

            cleanup_track_staging_files(
                staging_dir=api.settings.staging_dir,
                track_id=track_id,
                job_id=job_id,
                raw_filename=raw_file.name,
                extra_paths=[
                    raw_file,
                    transcode_out,
                    transcode_out.with_suffix(".mkv.part"),
                    existing.get("transcode_path") if existing else None,
                    existing.get("raw_path") if existing else None,
                    existing.get("thumbnail_path") if existing else None,
                ],
            )

            await api.emit_log(
                f"{dev_tag}⏭️ Track {idx+1}/{total_tracks} ('{raw_file.name}', {dur//60}m): Manually ignored by user. Skipped transcoding.",
                "warning",
            )
            await emit_disc_progress(force_progress_update=True)
            try:
                await api.broadcast_ws(
                    "transcode_queue_update",
                    [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
                )
            except Exception:
                pass
            try:
                staged = await api.job_store.get_staged_tracks()
                await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
            except Exception:
                pass
            return {"status": "ignored", "track_id": track_id, "job_id": job_id}

        api.active_transcode_controllers[job_id] = {
            "ignore_track": ignore_track,
            "track_ids": set(track_meta_by_id.keys()),
        }

        # 3. Process Track Worker (Runs concurrently per track, bounded by transcoder._semaphore)
        async def _process_single_track_impl(idx: int, raw_file: Path):
            m = re.search(r'_t(\d+)', raw_file.stem)
            actual_track_idx = int(m.group(1)) if m else idx
            track_id = f"{job_id}_t{actual_track_idx+1:02d}"
            dur = track_durations[idx]["duration_seconds"]
            src_file = track_durations[idx].get("source_file") if idx < len(track_durations) else None
            is_salvaged_track = (raw_file.name in salvaged_set) or raw_file.name.startswith("salvaged_t")
            salvage_issues = []
            if is_salvaged_track:
                sr = getattr(getattr(api, "transcoder", None), "salvage_ripper", None)
                if sr is not None and hasattr(sr, "pop_salvage_issues"):
                    salvage_issues = sr.pop_salvage_issues(raw_file) or []

            # Auto-skip redundant Play-All compilation tracks
            if actual_track_idx in play_all_indices:
                await api.emit_log(
                    f"{dev_tag}⏩ Track {actual_track_idx+1}/{total_tracks} ('{raw_file.name}', {dur//60}m): "
                    f"Auto-detected as redundant 'Play All' compilation of disc episodes. Skipping transcode to save CPU/GPU time.",
                    "ai",
                )
                await api.job_store.add_track(track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file))
                await api.job_store.update_track(
                    track_id,
                    status="ignored",
                    canonical_title="Play All Compilation (Skipped)",
                    reasoning="Auto-detected redundant 'Play All' compilation of disc episodes",
                    **({"source_file": src_file} if src_file else {}),
                )
                async with progress_lock:
                    track_progresses[idx] = 100.0
                try:
                    raw_file.unlink(missing_ok=True)
                except Exception as unlink_err:
                    logger.warning("Could not unlink redundant Play-All file %s: %s", raw_file, unlink_err)
                return

            # Auto-skip redundant duplicate DVD title cuts (e.g. A1/B1/C1 triplets)
            cat_entry = catalog_map.get(track_id) or {}
            is_dup_cut = (not is_selective) and (
                bool(cat_entry.get("is_duplicate_cut"))
                or ("Duplicate Play-All Track" in (cat_entry.get("canonical_title") or ""))
            )
            if is_dup_cut:
                await api.emit_log(
                    f"{dev_tag}⏩ Track {actual_track_idx+1}/{total_tracks} ('{raw_file.name}', {dur//60}m): "
                    f"Duplicate DVD title cut detected. Skipping transcode to save CPU/GPU time.",
                    "ai",
                )
                await api.job_store.add_track(track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file))
                await api.job_store.update_track(
                    track_id,
                    canonical_show=cat_entry.get("canonical_show") or show_hint,
                    canonical_season=cat_entry.get("canonical_season") or (season_hint or 1),
                    canonical_episode=None,
                    canonical_title=cat_entry.get("canonical_title") or f"Duplicate Play-All Track ({raw_file.name})",
                    status="ignored",
                    confidence=cat_entry.get("confidence", 0.99),
                    reasoning=cat_entry.get("reasoning") or "Duplicate DVD title cut detected; excluded in favor of primary track",
                    **({"source_file": src_file} if src_file else {}),
                )
                async with progress_lock:
                    track_progresses[idx] = 100.0
                try:
                    raw_file.unlink(missing_ok=True)
                except Exception as unlink_err:
                    logger.warning("Could not unlink duplicate title cut %s: %s", raw_file, unlink_err)
                return

            # Auto-skip duplicate localized movie playlists & unchaptered partial feature segments
            if actual_track_idx in movie_duplicate_indices:
                dup_reason = movie_duplicate_reasons.get(
                    actual_track_idx,
                    "Duplicate/partial feature segment excluded in favor of English main feature",
                )
                dup_title = (
                    "Partial Feature Segment (Skipped)"
                    if "segment" in dup_reason.lower()
                    else "Duplicate Feature Playlist (Skipped)"
                )
                await api.emit_log(
                    f"{dev_tag}⏩ Track {actual_track_idx+1}/{total_tracks} ('{raw_file.name}', {dur//60}m): "
                    f"{dup_reason}. Skipping transcode.",
                    "ai",
                )
                await api.job_store.add_track(track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file))
                await api.job_store.update_track(
                    track_id,
                    status="ignored",
                    media_type="movie",
                    canonical_show=show_hint,
                    canonical_season=None,
                    canonical_episode=None,
                    canonical_title=dup_title,
                    year=show_year,
                    confidence=max(triage_plan.confidence, 0.95),
                    reasoning=dup_reason,
                    **({"source_file": src_file} if src_file else {}),
                )
                async with progress_lock:
                    track_progresses[idx] = 100.0
                try:
                    raw_file.unlink(missing_ok=True)
                except Exception as unlink_err:
                    logger.warning("Could not unlink duplicate/partial movie track %s: %s", raw_file, unlink_err)
                return

            # Auto-skip high-confidence bonus extras identified by pre-transcode AI disc triage
            if actual_track_idx in ai_skipped_extra_indices:
                dec = triage_plan.track_decisions.get(actual_track_idx)
                extra_title = (dec.title if dec and dec.title else None) or "Special Feature (Skipped)"
                extra_reason = (
                    f"Pre-transcode AI triage skipped bonus extra: {dec.reasoning}"
                    if (dec and dec.reasoning)
                    else "Pre-transcode AI triage identified track as bonus extra (Exclude Extras enabled)"
                )
                extra_media_type = "movie" if triage_plan.is_movie_disc else "tv"
                extra_season = None if triage_plan.is_movie_disc else (season_hint or 1)
                extra_conf = dec.confidence if dec else triage_plan.confidence
                cat_show = cat_entry.get("canonical_show") or next(
                    (cm.get("canonical_show") for cm in catalog_map.values() if cm.get("canonical_show")),
                    None,
                )
                extra_show = (
                    show_hint
                    if triage_plan.is_movie_disc
                    else (cat_show or triage_plan.title_override or show_hint)
                )
                await api.emit_log(
                    f"{dev_tag}⏩ Track {actual_track_idx+1}/{total_tracks} ('{raw_file.name}', {dur//60}m): "
                    f"Pre-transcode AI triage marked as bonus extra ('{extra_title}'). Skipping transcode.",
                    "ai",
                )
                await api.job_store.add_track(track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file))
                await api.job_store.update_track(
                    track_id,
                    status="ignored",
                    media_type=extra_media_type,
                    canonical_show=extra_show,
                    canonical_season=extra_season,
                    canonical_episode=None,
                    canonical_title=extra_title,
                    year=show_year,
                    confidence=extra_conf,
                    reasoning=extra_reason,
                    **({"source_file": src_file} if src_file else {}),
                )
                async with progress_lock:
                    track_progresses[idx] = 100.0
                try:
                    raw_file.unlink(missing_ok=True)
                except Exception as unlink_err:
                    logger.warning("Could not unlink skipped bonus extra %s: %s", raw_file, unlink_err)
                return

            existing_track = await api.job_store.get_track(track_id)
            if existing_track and existing_track.get("status") in ("staged", "exported", "ignored"):
                await api.emit_log(
                    f"{dev_tag}Track {actual_track_idx+1}/{total_tracks} already {existing_track.get('status')}. Skipping.",
                    "info",
                )
                async with progress_lock:
                    skipped_track_positions.add(idx)
                    track_progresses[idx] = 100.0
                return

            if track_id in manually_ignored_tracks:
                return

            await api.job_store.add_track(track_id, job_id, actual_track_idx, dur, raw_file.name, str(raw_file))
            if src_file:
                await api.job_store.update_track(track_id, source_file=src_file)

            processed_file = raw_file
            if api.settings.transcode_enabled:
                if active_profile and getattr(active_profile, "encoder_type", "") == "passthrough":
                    await api.emit_log(
                        f"{dev_tag}Track {idx+1}/{total_tracks} is 4K UHD Remux Passthrough. Keeping original 4K HDR stream without re-encode...",
                        "info",
                    )
                    remux_out = api.settings.staging_dir / "transcoded" / f"{job_id}_{raw_file.stem}.mkv"
                    remux_out.parent.mkdir(parents=True, exist_ok=True)
                    if raw_file.resolve() != remux_out.resolve():
                        shutil.move(str(raw_file), str(remux_out))
                    processed_file = remux_out
                    async with progress_lock:
                        track_progresses[idx] = 100.0
                else:
                    transcode_out = api.settings.staging_dir / "transcoded" / f"{job_id}_{raw_file.stem}_h265.mkv"
                    transcode_out.parent.mkdir(parents=True, exist_ok=True)
                    is_already_h265 = False
                    try:
                        probe = await api.media_analyzer.probe(raw_file)
                        if any(s.get("codec_name") in ("hevc", "h265") for s in probe.get("streams", [])):
                            is_already_h265 = True
                    except Exception:
                        pass

                    is_valid_existing = False
                    if transcode_out.exists() and transcode_out.stat().st_size > 10 * 1024 * 1024:
                        try:
                            out_dur = await api.media_analyzer.get_duration(transcode_out)
                            if out_dur > 0 and (dur <= 0 or abs(out_dur - dur) <= 5.0 or out_dur >= dur * 0.95):
                                is_valid_existing = True
                            else:
                                logger.warning(
                                    "Found partial/corrupted transcode file %s (duration=%.1fs, expected=%.1fs). Discarding.",
                                    transcode_out, out_dur, dur,
                                )
                        except Exception as probe_err:
                            logger.warning("Could not probe existing transcode %s: %s", transcode_out, probe_err)

                    if is_valid_existing:
                        await api.emit_log(
                            f"{dev_tag}Track {idx+1}/{total_tracks} already transcoded. Reusing existing output...",
                            "info",
                        )
                        processed_file = transcode_out
                        async with progress_lock:
                            track_progresses[idx] = 100.0
                    elif is_salvaged_track:
                        await api.emit_log(
                            f"{dev_tag}Track {idx+1}/{total_tracks} was already encoded from disc via HandBrake salvage ({active_profile.name}). Skipping duplicate re-encode...",
                            "info",
                        )
                        if raw_file.resolve() != transcode_out.resolve():
                            shutil.move(str(raw_file), str(transcode_out))
                        processed_file = transcode_out
                        async with progress_lock:
                            track_progresses[idx] = 100.0
                    elif is_already_h265:
                        await api.emit_log(
                            f"{dev_tag}Track {idx+1}/{total_tracks} is already encoded in H.265. Skipping re-encode...",
                            "info",
                        )
                        if raw_file.resolve() != transcode_out.resolve():
                            shutil.move(str(raw_file), str(transcode_out))
                        processed_file = transcode_out
                        async with progress_lock:
                            track_progresses[idx] = 100.0
                    else:
                        if transcode_out.exists():
                            try:
                                transcode_out.unlink()
                                logger.info("Removed incomplete transcode output prior to re-encode: %s", transcode_out)
                            except Exception as unl_err:
                                logger.warning("Could not remove partial transcode %s: %s", transcode_out, unl_err)

                        await api.emit_log(
                            f"{dev_tag}Queued Track {idx+1}/{total_tracks} for transcoding with {api.settings.handbrake_preset}...",
                            "info",
                        )
                        try:
                            await api.broadcast_ws(
                                "transcode_queue_update",
                                [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
                            )
                        except Exception:
                            pass

                        async def on_transcode_start(slot=None):
                            if track_id in manually_ignored_tracks:
                                raise asyncio.CancelledError()
                            await api.job_store.update_track(track_id, status="transcoding")
                            async with progress_lock:
                                if track_id in manually_ignored_tracks:
                                    raise asyncio.CancelledError()
                                active_track_indices.add(idx + 1)
                                if slot and slot.get("remote"):
                                    remote_track_indices.add(idx + 1)
                                else:
                                    remote_track_indices.discard(idx + 1)
                            if slot and slot.get("fallback_from"):
                                failed_name = slot["fallback_from"].get("name") or slot["fallback_from"].get("host")
                                if slot.get("remote"):
                                    target_desc = f"Worker {slot.get('name')}"
                                elif slot.get("node_id") is not None:
                                    target_desc = f"NUMA Node {slot['node_id']}, CPUs {slot.get('cpulist')}"
                                else:
                                    target_desc = "Local CPU Fallback"
                                await api.emit_log(
                                    f"{dev_tag}Remote worker {failed_name} failed for Track {idx+1}/{total_tracks}; "
                                    f"failing over to [{target_desc}]...",
                                    "warning",
                                )
                            elif slot and slot.get("remote"):
                                await api.emit_log(
                                    f"{dev_tag}Started remote CPU transcode for Track {idx+1}/{total_tracks} [Worker {slot.get('name')}]...",
                                    "info",
                                )
                            elif slot and slot.get("node_id") is not None:
                                await api.emit_log(
                                    f"{dev_tag}Started CPU transcode for Track {idx+1}/{total_tracks} [NUMA Node {slot['node_id']}, CPUs {slot.get('cpulist')}]...",
                                    "info",
                                )
                            await emit_disc_progress(force_active=True)
                            try:
                                await api.broadcast_ws(
                                    "transcode_queue_update",
                                    [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
                                )
                            except Exception:
                                pass

                        async def on_transcode_requeue(failed_slot=None, reason=""):
                            if track_id in manually_ignored_tracks:
                                return
                            await api.job_store.update_track(track_id, status="ripped")
                            async with progress_lock:
                                active_track_indices.discard(idx + 1)
                                remote_track_indices.discard(idx + 1)
                                track_progresses[idx] = 0.0
                                track_fps.pop(idx, None)
                                track_etas.pop(idx, None)
                            failed_name = (
                                (failed_slot.get("name") or failed_slot.get("host"))
                                if isinstance(failed_slot, dict)
                                else None
                            ) or "remote worker"
                            await api.emit_log(
                                f"{dev_tag}Remote worker {failed_name} failed for Track {idx+1}/{total_tracks}; "
                                f"returning to front of queue to await another healthy worker...",
                                "warning",
                            )
                            await emit_disc_progress(force_progress_update=True)
                            try:
                                await api.broadcast_ws(
                                    "transcode_queue_update",
                                    [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
                                )
                            except Exception:
                                pass

                        def transcode_progress(pct: float, fps: float, eta_sec: int):
                            nonlocal last_ws_time
                            if track_id in manually_ignored_tracks:
                                return
                            track_progresses[idx] = pct
                            track_fps[idx] = fps
                            track_etas[idx] = eta_sec
                            now = time.monotonic()
                            if now - last_ws_time >= 0.4 or pct >= 100.0:
                                last_ws_time = now
                                spawn(emit_disc_progress(force_active=True))

                        async with progress_lock:
                            has_active = len(active_track_indices) > 0
                        if not has_active:
                            await emit_disc_progress(force_active=False)

                        if track_id in manually_ignored_tracks:
                            return

                        include_commentary = getattr(api.settings, "include_commentary_tracks", False)
                        effective_quality = (
                            active_profile.quality
                            if (user_confirmed_profile or forced_profile_id or override_prof or is_auto_mode)
                            else getattr(api.settings, "handbrake_quality", active_profile.quality)
                        )
                        transcode_succeeded = False
                        cancelled_err = False
                        try:
                            processed_file = await api.transcoder.transcode_track(
                                raw_file,
                                transcode_out,
                                preset=active_profile.preset,
                                progress_callback=transcode_progress,
                                on_start=on_transcode_start,
                                on_requeue=on_transcode_requeue,
                                quality=effective_quality,
                                series_hint=show_hint,
                                profile=active_profile,
                                include_commentary=include_commentary,
                            )
                            transcode_succeeded = True
                        except asyncio.CancelledError:
                            cancelled_err = True
                            raise
                        finally:
                            async with progress_lock:
                                active_track_indices.discard(idx + 1)
                                remote_track_indices.discard(idx + 1)
                                if transcode_succeeded:
                                    track_progresses[idx] = 100.0
                                track_fps.pop(idx, None)
                                track_etas.pop(idx, None)
                            if not transcode_succeeded and not cancelled_err and track_id not in manually_ignored_tracks:
                                try:
                                    await emit_disc_progress(force_progress_update=True)
                                except Exception:
                                    pass

                        if track_id in manually_ignored_tracks:
                            return

                        await emit_disc_progress()

                true_dur = await api.media_analyzer.get_duration(processed_file)
                if true_dur > 0:
                    dur = true_dur
                    track_durations[idx]["duration_seconds"] = dur

                await api.job_store.update_track(
                    track_id, transcode_path=str(processed_file), duration_seconds=dur, status="transcoded"
                )
                try:
                    await api.broadcast_ws(
                        "transcode_queue_update",
                        [TrackResponse(**t).model_dump() for t in await api.job_store.get_transcoding_tracks()],
                    )
                except Exception:
                    pass

            thumb_path = api.settings.staging_dir / "thumbnails" / f"{track_id}.jpg"
            await api.media_analyzer.extract_thumbnail(processed_file, thumb_path)

            cat_match = None
            if triage_plan.is_movie_disc:
                dec = triage_plan.track_decisions.get(actual_track_idx)
                is_extra = bool(dec and dec.role == "extra")
                match_media_type = "movie"
                match_show = show_hint
                match_season = None
                match_episode = None
                triage_reason_src = (
                    dec.reasoning
                    if (dec and dec.reasoning)
                    else (triage_plan.triage.reasoning if triage_plan.triage else "Identified as movie")
                )
                extra_rt_note = ""
                if (
                    not is_extra
                    and has_tmdb_runtime_feature
                    and tmdb_movie_runtime_sec
                    and dur < int(tmdb_movie_runtime_sec * 0.80)
                ):
                    is_extra = True
                    extra_rt_note = (
                        f" [TMDB runtime check: {dur//60}m vs {tmdb_movie_runtime_sec//60}m feature -> classified as extra]"
                    )
                if is_extra:
                    dec_title = dec.title.strip() if (dec and dec.title) else ""
                    if dec_title and dec_title.lower() != (show_hint or "").lower():
                        match_title = dec_title
                    else:
                        match_title = f"Special Feature {idx + 1}"
                else:
                    match_title = show_hint
                raw_conf = dec.confidence if (dec and dec.confidence > 0) else triage_plan.confidence
                match_confidence = min(raw_conf, 0.90)
                match_reasoning = f"Pre-transcode AI triage: {triage_reason_src}{extra_rt_note} (Click 'AI Match' for frame/subtitle verification)"
                second_ep = None
                second_title = None
            else:
                match_media_type = "tv"
                cat_match = catalog_map.get(track_id)
                if cat_match and cat_match.get("confidence", 0) >= 0.90:
                    match_show = cat_match["canonical_show"]
                    match_season = cat_match["canonical_season"]
                    match_episode = cat_match["canonical_episode"]
                    match_title = cat_match["canonical_title"]
                    match_confidence = cat_match["confidence"]
                    match_reasoning = cat_match["reasoning"]
                    second_ep = cat_match.get("second_episode")
                    second_title = cat_match.get("second_title")
                elif cat_match:
                    match_show = cat_match["canonical_show"]
                    match_season = cat_match["canonical_season"]
                    match_episode = cat_match.get("canonical_episode")
                    match_title = cat_match.get("canonical_title") or f"Episode {idx + 1}"
                    match_confidence = cat_match.get("confidence", 0.60)
                    match_reasoning = f"{cat_match.get('reasoning', '')} (Click 'AI Match' to query Gemini AI on-demand)"
                    second_ep = cat_match.get("second_episode")
                    second_title = cat_match.get("second_title")
                else:
                    match_show = show_hint
                    match_season = season_hint or 1
                    match_episode = idx + 1
                    match_title = f"Episode {idx + 1}"
                    match_confidence = 0.50
                    match_reasoning = "Default sequential assignment (Click 'AI Match' to query Gemini AI on-demand)"
                    second_ep = None
                    second_title = None

                is_extra = match_episode is None or (match_title and "Special Feature" in match_title)

            nonlocal logged_missing_ai_key
            track_ai_matched = False
            track_expected_canonical_eps = canonical_eps
            ai_match_year_override: Optional[int] = None
            defer_auto_ai_to_disc = (
                getattr(api.settings, "auto_ai_match_after_transcode", False) is True
                and track_id not in boxset_track_ids
            )
            if defer_auto_ai_to_disc and (not getattr(api.settings, "gemini_api_key", "") or getattr(api, "gemini_matcher", None) is None):
                defer_auto_ai_to_disc = False
                if not logged_missing_ai_key:
                    logged_missing_ai_key = True
                    await api.emit_log(
                        f"{dev_tag}Auto AI Match After Transcoding is enabled, but Gemini API key is not configured; using catalog/triage matching.",
                        "warning",
                    )

            async with AsyncExitStack() as match_stack:
                if not defer_auto_ai_to_disc:
                    if triage_plan.is_movie_disc:
                        await api.emit_log(
                            f"{dev_tag}AI triage staged Movie Track {idx+1}: {match_show} - '{match_title}' (Confidence: {match_confidence*100:.0f}%)",
                            "ai",
                        )
                    elif cat_match:
                        ep_tag = f"S{match_season:02d}E{match_episode:02d}" if match_episode else "Extra"
                        await api.emit_log(
                            f"{dev_tag}Catalog matched Track {idx+1}: {match_show} {ep_tag} - '{match_title}' (Confidence: {match_confidence*100:.0f}%)",
                            "ai",
                        )

                track_year = ai_match_year_override if (match_media_type == "movie" and ai_match_year_override) else show_year
                if (
                    not defer_auto_ai_to_disc
                    and match_media_type == "tv"
                    and match_show
                    and (not show_meta or (show_meta.get("title") or "").lower() != match_show.lower())
                ):
                    resolved_meta = await api.metadata_fetcher.search_show(match_show)
                    if resolved_meta and resolved_meta.get("year"):
                        track_year = resolved_meta["year"]

                if not defer_auto_ai_to_disc and is_extra and api.settings.exclude_extras and not is_selective:
                    ai_snapshot_ignored = (
                        build_ai_match_snapshot(
                            canonical_show=match_show,
                            canonical_season=match_season,
                            canonical_episode=None,
                            canonical_title=match_title,
                            media_type=match_media_type,
                            year=track_year,
                            confidence=match_confidence,
                            reasoning=match_reasoning,
                            status="ignored",
                        )
                        if track_ai_matched
                        else None
                    )
                    update_ignored_kwargs = {
                        "canonical_show": match_show,
                        "canonical_season": match_season,
                        "canonical_episode": None,
                        "canonical_title": match_title,
                        "media_type": match_media_type,
                        "year": track_year,
                        "status": "ignored",
                        "confidence": match_confidence,
                        "reasoning": match_reasoning,
                        "thumbnail_path": str(thumb_path),
                        "ai_matched": 1 if track_ai_matched else 0,
                    }
                    if ai_snapshot_ignored is not None:
                        update_ignored_kwargs["ai_match_snapshot"] = ai_snapshot_ignored
                    await api.job_store.update_track(track_id, **update_ignored_kwargs)
                    await api.emit_log(
                        f"{dev_tag}Track {idx+1} is an Extra ('{match_title}') - Excluded from library as configured in settings.",
                        "info",
                    )
                    return

                if is_salvaged_track and "[HandBrake Read-Error Salvage]" not in (match_reasoning or ""):
                    salvage_note = "[HandBrake Read-Error Salvage] Ripped and transcoded directly from disc after MakeMKV read errors; inspect playback around potential damaged sectors."
                    match_reasoning = f"{salvage_note} {match_reasoning}".strip() if match_reasoning else salvage_note

                ai_snapshot_staged = (
                    build_ai_match_snapshot(
                        canonical_show=match_show,
                        canonical_season=match_season,
                        canonical_episode=match_episode,
                        canonical_title=match_title,
                        second_episode=second_ep,
                        second_title=second_title,
                        media_type=match_media_type,
                        year=track_year,
                        confidence=match_confidence,
                        reasoning=match_reasoning,
                        status="staged",
                    )
                    if track_ai_matched
                    else None
                )
                update_staged_kwargs = {
                    "canonical_show": match_show,
                    "canonical_season": match_season,
                    "canonical_episode": match_episode,
                    "canonical_title": match_title,
                    "second_episode": second_ep,
                    "second_title": second_title,
                    "media_type": match_media_type,
                    "year": track_year,
                    "confidence": match_confidence,
                    "reasoning": match_reasoning,
                    "thumbnail_path": str(thumb_path),
                    "is_salvaged": 1 if is_salvaged_track else 0,
                    "ai_matched": 1 if track_ai_matched else 0,
                    "status": "identified",
                }
                if ai_snapshot_staged is not None:
                    update_staged_kwargs["ai_match_snapshot"] = ai_snapshot_staged
                if salvage_issues:
                    update_staged_kwargs["salvage_issues_json"] = json.dumps(salvage_issues)
                await api.job_store.update_track(track_id, **update_staged_kwargs)

            dest = api.file_organizer.build_destination_path(
                show_title=match_show,
                season=match_season if match_season is not None else 1,
                episode=match_episode,
                episode_title=match_title or (f"Episode {idx+1}" if match_episode else f"Special Feature {idx+1}"),
                year=track_year,
                second_episode=second_ep,
                second_title=second_title,
                media_type=match_media_type,
                disc_type=effective_disc_type,
            )

            expected_dur = _resolve_expected_episode_duration(
                match_season, match_episode, track_expected_canonical_eps, canonical_eps
            )

            if match_media_type == "movie":
                is_suspiciously_short = (not is_extra) and (dur < 1800)
            else:
                min_valid_dur = 480 if is_anim else 600
                is_suspiciously_short = (not is_extra) and (
                    dur < min_valid_dur or (not is_anim and expected_dur >= 1200 and dur < expected_dur * 0.50)
                )
            if is_suspiciously_short:
                match_reasoning = f"QUALITY WARNING: Track duration ({dur//60}m {dur%60}s) is suspiciously short (expected ~{expected_dur//60}m). Optical read errors likely occurred."
                match_confidence = min(match_confidence, 0.40)
                await api.emit_log(
                    f"{dev_tag}Quality Warning for Track {idx+1}: Duration is only {dur//60}m {dur%60}s. Flagging for review instead of auto-exporting.",
                    "warning",
                )

            dest_exists = isinstance(dest, Path) and dest.exists()
            if defer_auto_ai_to_disc:
                await api.job_store.update_track(
                    track_id, status="staged", reasoning=match_reasoning, confidence=match_confidence
                )
                await api.emit_log(
                    f"{dev_tag}Track {idx+1} transcoded; awaiting disc-level Auto AI match after remaining tracks finish.",
                    "info",
                )
            elif not api.settings.review_mode and match_confidence >= api.settings.auto_export_threshold and not is_suspiciously_short and not is_salvaged_track and not dest_exists:
                exported = await asyncio.to_thread(api.file_organizer.move_to_library, processed_file, dest)
                await api.job_store.update_track(
                    track_id, export_path=str(exported), status="exported", reasoning=match_reasoning
                )
                await api.emit_log(f"{dev_tag}Auto-exported Track {idx+1} to Plex: {dest.name}", "ai")
            else:
                await api.job_store.update_track(
                    track_id, status="staged", reasoning=match_reasoning, confidence=match_confidence
                )
                if dest_exists:
                    await api.emit_log(
                        f"{dev_tag}Destination file '{dest.name}' already exists in Plex. Placed Track {idx+1} in Staging Review Queue for overwrite confirmation.",
                        "warning",
                    )
                elif is_salvaged_track:
                    await api.emit_log(
                        f"{dev_tag}HandBrake-salvaged Track {idx+1} placed in Staging Review Queue for spot-check.",
                        "warning",
                    )
                else:
                    await api.emit_log(f"{dev_tag}Track {idx+1} placed in Staging Review Queue.", "info")

        async def process_single_track(idx: int, raw_file: Path):
            track_id = track_durations[idx]["id"]
            if track_id in manually_ignored_tracks:
                return
            try:
                await _process_single_track_impl(idx, raw_file)
            except (asyncio.CancelledError, Exception):
                if track_id in manually_ignored_tracks:
                    async with progress_lock:
                        active_track_indices.discard(idx + 1)
                        remote_track_indices.discard(idx + 1)
                        track_fps.pop(idx, None)
                        track_etas.pop(idx, None)
                        skipped_track_positions.add(idx)
                        track_progresses[idx] = 100.0
                    return
                raise

        for idx, f in enumerate(ripped_files):
            tid = track_durations[idx]["id"]
            track_tasks[tid] = asyncio.create_task(process_single_track(idx, f), name=f"track:{tid}")

        results = await asyncio.gather(*track_tasks.values(), return_exceptions=True)
        track_errors = []
        for idx, res in enumerate(results):
            if isinstance(res, Exception):
                track_errors.append((idx + 1, res))
                await api.emit_log(f"{dev_tag}Track {idx+1} encountered an error during processing: {res}", "error")

        await _run_post_transcode_auto_ai_disc_match(
            api=api,
            job_id=job_id,
            disc_label=disc_label,
            show_hint=show_hint,
            season_hint=season_hint,
            show_year=show_year,
            show_meta=show_meta,
            boxset_matched=boxset_matched,
            boxset_track_ids=boxset_track_ids,
            triage_plan=triage_plan,
            canonical_eps=canonical_eps,
            is_selective=is_selective,
            is_anim=is_anim,
            effective_disc_type=effective_disc_type,
            dev_tag=dev_tag,
        )

        if not track_errors and api.settings.transcode_enabled:
            shutil.rmtree(raw_output_dir, ignore_errors=True)

        if track_errors:
            err_summary = f"{len(track_errors)}/{len(ripped_files)} track(s) failed during processing: {track_errors[0][1]}"
            await api.job_store.update_job(job_id, status="failed", error_message=err_summary)
            await api.emit_log(
                f"{dev_tag}Ingestion pipeline failed for '{disc_label}': {err_summary} (raw files preserved in {raw_output_dir})",
                "error",
            )
        else:
            await api.job_store.update_job(job_id, status="completed", progress=100.0)
            if api.settings.plex_refresh_on_export:
                await api.file_organizer.trigger_plex_refresh()
            await api.emit_log(f"{dev_tag}Ingestion pipeline completed successfully for '{disc_label}'.", "ai")

        await api.broadcast_ws("job_finished", {"job_id": job_id})
        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])
    except Exception as e:
        await api.emit_log(f"{dev_tag}Processing failed for '{disc_label}': {e}", "error")
        await api.job_store.update_job(job_id, status="failed", error_message=str(e))
        await api.broadcast_ws("job_finished", {"job_id": job_id})
    finally:
        api.active_transcode_controllers.pop(job_id, None)
        api.active_job_progress_cache.pop(job_id, None)


async def auto_resume_raw_folders():
    """Scans /staging/raw for any un-transcoded or interrupted folders and queues them."""
    api = _api()
    await asyncio.sleep(3.0)
    raw_base = api.settings.staging_dir / "raw"
    if not raw_base.exists():
        return
    for item in sorted(raw_base.iterdir()):
        if item.is_dir() and "_" in item.name:
            raw_mkvs = [f for f in item.glob("*.mkv") if f.stat().st_size > 10 * 1024 * 1024]
            if raw_mkvs:
                parts = item.name.split("_", 1)
                job_id = parts[0]
                disc_label = parts[1] if len(parts) > 1 else item.name
                existing_job = await api.job_store.get_job(job_id)
                if existing_job and existing_job.get("status") in ("completed", "staged", "cancelled", "failed", "ignored"):
                    continue
                orig_dev = (existing_job.get("optical_device") if existing_job else None) or "SSD Staging"
                if orig_dev == "staging":
                    orig_dev = "SSD Staging"
                orig_dtype = (existing_job.get("disc_type") if existing_job else None) or "DVD"
                logger.info(f"Auto-resuming raw rip folder: {item.name} ({len(raw_mkvs)} tracks)")
                await api.emit_log(f"Auto-resuming transcode queue for '{disc_label}' ({item.name})...", "info")
                await api.job_store.create_job(
                    job_id,
                    disc_label,
                    orig_dtype,
                    orig_dev,
                    active_profile=existing_job.get("active_profile") if existing_job else None,
                    serial_number=existing_job.get("serial_number") if existing_job else None,
                )
                saved_fp = api.drive_manager.get_fingerprint_for_job(job_id)
                spawn(
                    process_ripped_tracks(job_id, disc_label, orig_dtype, item, orig_dev, disc_fingerprint=saved_fp),
                    name=f"process_tracks:{job_id}",
                )


async def sync_extras_staging(exclude_extras: bool) -> int:
    """
    Dynamically synchronizes track statuses between 'staged' and 'ignored' in real time
    when the 'exclude_extras' setting is toggled, provided transcode/raw files exist on disk.
    Applies to active staging jobs (jobs currently visible or active in staging, or unexported recent jobs).
    Returns count of tracks updated.
    """
    api = _api()
    async with api.job_store.get_connection() as db:
        cur = await db.execute("SELECT DISTINCT job_id FROM tracks WHERE status IN ('staged', 'identified')")
        active_job_ids = {r[0] for r in await cur.fetchall()}

        cur = await db.execute("""
            SELECT id FROM jobs WHERE id NOT IN (
                SELECT DISTINCT job_id FROM tracks WHERE status = 'exported'
            )
        """)
        active_job_ids.update({r[0] for r in await cur.fetchall()})

        if not active_job_ids:
            return 0

        placeholders = ",".join("?" for _ in active_job_ids)
        params = list(active_job_ids)

        cur = await db.execute(f"""
            SELECT id, job_id, track_index, status, canonical_show, canonical_season,
                   canonical_episode, canonical_title, reasoning, transcode_path, raw_path, media_type
            FROM tracks
            WHERE job_id IN ({placeholders})
        """, params)
        rows = [dict(r) for r in await cur.fetchall()]

        updated_count = 0
        for t in rows:
            p = t.get("transcode_path") or t.get("raw_path")
            file_exists = bool(p and os.path.exists(p))
            if not file_exists:
                continue

            c_title = t.get("canonical_title") or ""
            reasoning = (t.get("reasoning") or "").lower()
            if "manually ignored" in reasoning:
                continue
            is_play_all = "Play All" in c_title or "marathon" in reasoning
            if is_play_all and api.settings.skip_play_all_tracks:
                continue

            is_movie = t.get("media_type") == "movie" or (
                t.get("canonical_season") is None and t.get("canonical_episode") is None and not is_play_all
            )

            if is_movie:
                is_extra = _is_movie_extra_track(t.get("canonical_show"), c_title, t.get("reasoning"))
            else:
                is_extra = (
                    t.get("canonical_episode") is None
                    or "Special Feature" in c_title
                    or "Animatic" in c_title
                    or "Commentary" in c_title
                    or "Extra" in c_title
                    or "Bonus" in c_title
                    or "Featurette" in c_title
                )

            if not is_extra:
                continue

            target_status = "ignored" if exclude_extras else "staged"
            if t["status"] != target_status:
                await db.execute("UPDATE tracks SET status = ? WHERE id = ?", (target_status, t["id"]))
                updated_count += 1

        if updated_count > 0:
            await db.commit()
            logger.info(
                "sync_extras_staging(exclude_extras=%s) updated %d tracks across active jobs %s",
                exclude_extras, updated_count, active_job_ids,
            )
        return updated_count
