from collections import Counter
import inspect
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.api.schemas import TrackResponse
from backend.core.ai_snapshot import (
    build_ai_match_snapshot,
    parse_ai_match_snapshot,
    track_differs_from_ai_snapshot,
)
from backend.intelligence.library_scanner import (
    format_library_episodes_summary,
    get_owned_episodes_for_show,
)
from backend.intelligence.matcher_validator import deduplicate_and_validate_disc_tracks

logger = logging.getLogger("agrm.reidentifier")


def _api():
    from backend.api import main as api_main
    return api_main


_INACTIVE_TRACK_STATUSES = ("archived", "split", "superseded", "exported", "rejected")
_SPLIT_TRACK_ID_RE = re.compile(r"_s\d+e\d+", re.IGNORECASE)
_SPLIT_FILENAME_RE = re.compile(r"_t\d+_s\d+e\d+(?:e\d+)?\.mkv$", re.IGNORECASE)
_PLACEHOLDER_TITLE_RE = re.compile(r"^Episode\s+\d+$", re.IGNORECASE)
_GENERIC_SHOW_NAMES = {"unknown", "unknown show", "disc", "dvd", "blu-ray", "bluray"}


def _callable_accepts_kwarg(fn: Any, kwarg: str) -> bool:
    """Returns True if callable (or its mock side_effect) accepts keyword arg `kwarg`."""
    side_effect = getattr(fn, "side_effect", None)
    target = side_effect if callable(side_effect) else fn
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    return kwarg in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


async def _resolve_canonical_episodes_for_disc(
    show_hint: str,
    tracks: list[dict],
) -> tuple[str, list[dict]]:
    """
    Fetches canonical episodes for `show_hint`, preferring a known non-generic
    `canonical_show` already assigned on the disc's tracks when `show_hint` is
    explicitly generic or numeric, or falling back to track candidates when
    `show_hint` yields no catalog.
    """
    api = _api()
    hint_stripped = (show_hint or "").strip()
    hint_lower = hint_stripped.lower()
    hint_alnum = re.sub(r"[^a-zA-Z0-9]", "", hint_stripped)
    generic_labels = getattr(api, "GENERIC_DISC_LABELS", set())
    is_explicitly_generic = (
        not hint_stripped
        or hint_lower in _GENERIC_SHOW_NAMES
        or hint_alnum.upper() in generic_labels
        or (len(hint_alnum) >= 5 and hint_alnum.isdigit())
    )

    def _valid_candidates(subset: list[dict]) -> list[str]:
        out = []
        for t in subset:
            s = str(t.get("canonical_show") or "").strip()
            s_alnum = re.sub(r"[^a-zA-Z0-9]", "", s)
            if not s or s.lower() == hint_lower or s.lower() in _GENERIC_SHOW_NAMES:
                continue
            if s_alnum.upper() in generic_labels or (len(s_alnum) >= 5 and s_alnum.isdigit()):
                continue
            if len(s_alnum) < 3:
                continue
            out.append(s)
        return out

    async def _try_track_candidates() -> tuple[Optional[str], list[dict], list[str]]:
        non_placeholder = [t for t in tracks if not _is_unidentified_placeholder_track(t)]
        candidates = _valid_candidates(non_placeholder) or _valid_candidates(tracks)
        if not candidates:
            return None, [], []
        for fallback_show, _cnt in Counter(candidates).most_common():
            fallback_eps = await api.metadata_fetcher.get_canonical_episodes(fallback_show, None)
            if fallback_eps:
                return fallback_show, fallback_eps, candidates
        return None, [], candidates

    if is_explicitly_generic:
        fallback_show, fallback_eps, candidates = await _try_track_candidates()
        if fallback_eps and fallback_show:
            return fallback_show, fallback_eps
        return (Counter(candidates).most_common(1)[0][0] if candidates else show_hint), []

    canonical_eps = await api.metadata_fetcher.get_canonical_episodes(show_hint, None)
    if canonical_eps:
        return show_hint, canonical_eps

    fallback_show, fallback_eps, candidates = await _try_track_candidates()
    if fallback_eps and fallback_show:
        return fallback_show, fallback_eps

    if candidates and len(hint_alnum) <= 2:
        return Counter(candidates).most_common(1)[0][0], []

    return show_hint, []


def _norm_ep_title(title: str) -> str:
    """Normalizes an episode title for deterministic canonical lookup."""
    s = (title or "").lower().replace("&", " and ")
    s = re.sub(r'[^a-z0-9\s]', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _strip_leading_article(norm_title: str) -> str:
    """Strips a leading English article ('the', 'a', 'an') from an already-normalized title."""
    return re.sub(r'^(?:the|a|an)\s+', '', norm_title).strip()


def _find_canonical_by_title(
    title: str,
    canonical_episodes: list[dict],
    preferred_season: Optional[int],
    preferred_episode: Optional[int],
    season_hint: Optional[int],
) -> Optional[dict]:
    """Finds an unambiguous canonical episode matching `title`."""
    target_norm = _norm_ep_title(title)
    if not target_norm:
        return None

    exact = [ep for ep in canonical_episodes if _norm_ep_title(ep.get("title") or "") == target_norm]
    matches = exact
    if not matches:
        target_stripped = _strip_leading_article(target_norm)
        if len(target_stripped) >= 4:
            matches = [
                ep for ep in canonical_episodes
                if _strip_leading_article(_norm_ep_title(ep.get("title") or "")) == target_stripped
            ]

    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]

    for ep in matches:
        if ep.get("season") == preferred_season and ep.get("episode") == preferred_episode:
            return ep

    pref_s = preferred_season if preferred_season is not None else season_hint
    if pref_s is not None:
        in_season = [ep for ep in matches if ep.get("season") == pref_s]
        if len(in_season) == 1:
            return in_season[0]

    return None


def _snap_candidate_to_canonical(
    candidate: dict,
    canonical_episodes: Optional[list[dict]],
    season_hint: Optional[int],
) -> dict:
    """Snaps an AI-matched TV track's season/episode/title to the authoritative canonical catalog."""
    if not canonical_episodes or candidate.get("media_type") == "movie" or candidate.get("episode") is None:
        return candidate

    ep_match = _find_canonical_by_title(
        candidate.get("title") or "",
        canonical_episodes,
        candidate.get("season"),
        candidate.get("episode"),
        season_hint,
    )
    if ep_match:
        new_s = ep_match.get("season") or candidate.get("season") or season_hint or 1
        new_e = ep_match.get("episode")
        if new_e is not None:
            changed_num = (candidate.get("season"), candidate.get("episode")) != (new_s, new_e)
            candidate["season"] = new_s
            candidate["episode"] = new_e
            if ep_match.get("title"):
                candidate["title"] = ep_match["title"]
            if changed_num:
                reason = str(candidate.get("reasoning") or "").strip()
                note = f"[Snapped to canonical S{new_s:02d}E{new_e:02d}]"
                candidate["reasoning"] = f"{reason} {note}".strip() if reason else note

    sec_ep = candidate.get("second_episode")
    sec_title = candidate.get("second_title")
    if sec_ep is not None and sec_title:
        sec_season = candidate.get("season") or season_hint
        sec_match = _find_canonical_by_title(
            sec_title,
            canonical_episodes,
            sec_season,
            sec_ep,
            season_hint,
        )
        if sec_match and (sec_match.get("season") or sec_season) == sec_season and sec_match.get("episode") is not None:
            candidate["second_episode"] = sec_match["episode"]
            if sec_match.get("title"):
                candidate["second_title"] = sec_match["title"]

    return candidate


def compute_track_changes(old_data: dict, new_data: dict) -> list[str]:
    """
    Returns list of user-facing episode/movie identification fields that changed.
    Excludes non-assignment metadata (e.g. TV series premiere year being enriched from null).
    Normalizes string punctuation and whitespace so cosmetic differences don't falsely register.
    """
    changed = []
    fields_to_check = ["show", "season", "episode", "title", "second_episode", "second_title", "status"]
    for k in fields_to_check:
        o = old_data.get(k)
        n = new_data.get(k)
        if o == n:
            continue
        if k in ("title", "second_title", "show"):
            s_old = re.sub(r'\s+', ' ', str(o or "").strip().replace("’", "'").replace("‘", "'").replace('“', '"').replace('”', '"'))
            s_new = re.sub(r'\s+', ' ', str(n or "").strip().replace("’", "'").replace("‘", "'").replace('“', '"').replace('”', '"'))
            if s_old.lower() != s_new.lower():
                changed.append(k)
        else:
            changed.append(k)

    # Media type change (TV episode <-> Standalone Movie)
    m_old = (old_data.get("media_type") or "tv").lower()
    m_new = (new_data.get("media_type") or "tv").lower()
    if m_old != m_new:
        changed.append("media_type")

    # Movie release year change (only when both are movies and both specify a release year)
    if m_old == "movie" and m_new == "movie":
        y_old = old_data.get("year")
        y_new = new_data.get("year")
        if y_old and y_new and y_old != y_new:
            changed.append("year")

    return changed


def _is_skipped_playall_or_unlinked_dup(t: dict) -> bool:
    """Returns True for split/inactive tracks, skipped Play-All compilations, or unlinked ignored/duplicate tracks."""
    if t.get("status") in _INACTIVE_TRACK_STATUSES:
        return True
    title = t.get("canonical_title") or ""
    if "Play All Compilation" in title:
        return True
    if t.get("status") == "ignored" and not t.get("transcode_path"):
        raw_p = t.get("raw_path")
        if not raw_p or not Path(raw_p).exists():
            return True
    if "Duplicate Play-All Track" in title and not t.get("transcode_path"):
        raw_p = t.get("raw_path")
        if not raw_p or not Path(raw_p).exists():
            return True
    return False


def _is_split_child_track(t: dict) -> bool:
    """Returns True if track metadata identifies an episode split from a marathon parent track."""
    return bool(
        _SPLIT_TRACK_ID_RE.search(str(t.get("id") or ""))
        or _SPLIT_FILENAME_RE.search(str(t.get("raw_filename") or ""))
        or "Split from marathon track" in str(t.get("reasoning") or "")
    )


def _exclude_split_parent_tracks(tracks: list[dict]) -> list[dict]:
    """Filters out inactive tracks and marathon parent tracks for jobs that already have split child tracks."""
    active = [t for t in tracks if t.get("status") not in _INACTIVE_TRACK_STATUSES]
    jobs_with_split_children = {
        t.get("job_id")
        for t in active
        if t.get("job_id") and _is_split_child_track(t)
    }
    if not jobs_with_split_children:
        return active
    return [
        t for t in active
        if not (
            t.get("job_id") in jobs_with_split_children
            and not _is_split_child_track(t)
            and (
                (t.get("duration_seconds") or 0) >= 1800
                or "Play All Compilation" in (t.get("canonical_title") or "")
            )
        )
    ]


def _prepare_boxset_reidentify_tracks(tracks: list[dict]) -> list[dict]:
    """Prepares active disc tracks for BoxSetRegistry matching, excluding split parents and ignored extras."""
    active = _exclude_split_parent_tracks(tracks)
    non_ignored = [t for t in active if t.get("status") != "ignored"]
    return non_ignored or active


def _is_unidentified_placeholder_track(t: dict) -> bool:
    """Returns True if track still has a split/sequential placeholder title or reasoning."""
    title = str(t.get("canonical_title") or "").strip()
    reasoning = str(t.get("reasoning") or "")
    return bool(
        _PLACEHOLDER_TITLE_RE.match(title)
        or "Split from marathon track" in reasoning
        or "Default sequential assignment" in reasoning
    )


def _format_claimed_episode(t: dict, fallback_season: Optional[int] = None) -> Optional[str]:
    """Formats an already-identified track as claimed-episode context for Gemini prompts."""
    if _is_unidentified_placeholder_track(t):
        return None
    ep_num = t.get("canonical_episode")
    if ep_num is None:
        return None
    s_num = t.get("canonical_season") or fallback_season or 1
    ep_label = f"S{s_num:02d}E{ep_num:02d}"
    if t.get("second_episode") is not None:
        ep_label += f"-E{t['second_episode']:02d}"
    title = t.get("canonical_title") or f"Episode {ep_num}"
    t_idx = t.get("track_index", 0)
    return f"{ep_label}: '{title}' (Track #{t_idx + 1})"


def _prepare_partial_disc_ai_eval(
    disc_tracks: list[dict],
    default_show_hint: str,
    season_hint: Optional[int],
    canonical_eps: Optional[list[dict]] = None,
) -> tuple[list[dict], list[str], str]:
    """
    When a disc mixes already-identified tracks and placeholder tracks, returns only the
    unidentified tracks alongside claimed-episode context from the identified siblings.
    When all tracks are identified (or all are placeholders), evaluates the full disc.
    """
    identified = [t for t in disc_tracks if not _is_unidentified_placeholder_track(t)]
    unidentified = [t for t in disc_tracks if _is_unidentified_placeholder_track(t)]
    resolved_show = default_show_hint
    if not canonical_eps:
        sibling_show = next(
            (t.get("canonical_show") for t in identified if t.get("canonical_show")),
            None,
        )
        if sibling_show:
            resolved_show = sibling_show
    if identified and unidentified:
        initial_claimed = [
            claimed
            for t in identified
            if (claimed := _format_claimed_episode(t, season_hint))
        ]
        return unidentified, initial_claimed, resolved_show
    return disc_tracks, [], default_show_hint


_NON_AI_REASONING_MARKERS = (
    "split from marathon track",
    "default sequential",
    "manual",
    "restored from",
    "catalog",
    "box set",
    "boxset",
    "bonus / extra track",
    "track exceeded season episode count",
    "auto-detected redundant",
    "duplicate dvd title cut",
    "excluded duplicate cut",
    "excluded 2-episode compilation",
    "track duration",
    "matched paired segments",
    "deterministic",
    "tvmaze",
    "tmdb",
    "pre-transcode ai triage",
)


def _is_track_already_ai_matched(t: dict) -> bool:
    """Returns True when a track already has a completed Gemini AI match."""
    if _is_unidentified_placeholder_track(t):
        return False
    title = str(t.get("canonical_title") or "").strip()
    if title.startswith(("Unsplit Episode", "Unknown Episode", "Special Feature")):
        return False
    if bool(t.get("ai_matched")):
        return True
    reasoning = str(t.get("reasoning") or "").strip().lower()
    if not reasoning:
        return False
    return not any(marker in reasoning for marker in _NON_AI_REASONING_MARKERS)


def _select_disc_ai_eval_tracks(
    disc_tracks: list[dict],
    default_show_hint: str,
    season_hint: Optional[int],
    canonical_eps: Optional[list[dict]] = None,
    only_unmatched: Optional[bool] = None,
) -> tuple[list[dict], list[str], str]:
    """Selects which tracks on a disc should be sent to Gemini AI based on matching mode."""
    if only_unmatched is True:
        matched = [t for t in disc_tracks if _is_track_already_ai_matched(t)]
        unmatched = [t for t in disc_tracks if not _is_track_already_ai_matched(t)]
        resolved_show = default_show_hint
        if not canonical_eps:
            sibling_show = next(
                (t.get("canonical_show") for t in matched if t.get("canonical_show")),
                None,
            )
            if sibling_show:
                resolved_show = sibling_show
        claimed = [
            c for t in matched
            if (c := _format_claimed_episode(t, season_hint))
        ]
        return unmatched, claimed, resolved_show

    if only_unmatched is False:
        return disc_tracks, [], default_show_hint

    return _prepare_partial_disc_ai_eval(
        disc_tracks, default_show_hint, season_hint, canonical_eps=canonical_eps
    )


def _snapshot_track(t: Optional[dict], *, include_media: bool = False) -> dict:
    """Captures comparable identification fields before re-identification."""
    snap = {
        "show": t.get("canonical_show") if t else None,
        "season": t.get("canonical_season") if t else None,
        "episode": t.get("canonical_episode") if t else None,
        "title": t.get("canonical_title") if t else None,
        "second_episode": t.get("second_episode") if t else None,
        "second_title": t.get("second_title") if t else None,
        "status": t.get("status") if t else None,
    }
    if include_media:
        snap["media_type"] = (t.get("media_type") or "tv") if t else "tv"
        snap["year"] = t.get("year") if t else None
    return snap


def _build_change_entry(
    track: Optional[dict],
    track_id: str,
    disc_label: str,
    old_data: dict,
    new_data: dict,
    changed_fields: list[str],
) -> dict:
    raw_fn = track.get("raw_filename") if track else None
    if not raw_fn and track and track.get("raw_path"):
        raw_fn = Path(track["raw_path"]).name
    return {
        "track_id": track_id,
        "disc_label": disc_label,
        "track_index": track.get("track_index", 0) if track else 0,
        "raw_filename": raw_fn or track_id,
        "duration_seconds": track.get("duration_seconds", 0) if track else 0,
        "changed_fields": changed_fields,
        "old": old_data,
        "new": new_data,
    }


def _format_ep_log_tag(
    *,
    is_movie: bool,
    season: Optional[int],
    episode: Optional[int],
    second_episode: Optional[int],
    year: Optional[int],
    is_play_all: bool,
) -> str:
    if is_movie:
        year_str = f" ({year})" if year else ""
        return f"Movie{year_str}"
    ep_str = f"S{(season or 1):02d}E{episode:02d}" if episode else ("Play-All" if is_play_all else "Extra")
    if second_episode:
        ep_str += f"-E{second_episode:02d}"
    return ep_str


async def _emit_reidentify_progress(fields: dict[str, Any]) -> None:
    api = _api()
    api.active_reidentify_progress.update(fields)
    await api.broadcast_ws("reidentify_progress", api.active_reidentify_progress)


async def _ensure_track_thumbnail(track: dict) -> Path:
    api = _api()
    tid = track["id"]
    thumb_path = api.settings.staging_dir / "thumbnails" / f"{tid}.jpg"
    processed_file = Path(track.get("transcode_path") or track["raw_path"])
    if processed_file.exists() and not thumb_path.exists():
        try:
            await api.media_analyzer.extract_thumbnail(processed_file, thumb_path)
        except Exception:
            pass
    return thumb_path


async def _prepare_ai_batch_inputs(ai_eval_tracks: list[dict]) -> list[dict]:
    api = _api()
    batch_inputs = []
    for t in ai_eval_tracks:
        processed_file = Path(t.get("transcode_path") or t["raw_path"])
        subtitles = ""
        frames = []
        thumb_path = api.settings.staging_dir / "thumbnails" / f"{t['id']}.jpg"
        if processed_file.exists():
            try:
                frames = await api.media_analyzer.extract_title_card_frames(
                    processed_file, api.settings.staging_dir / "frames"
                )
                subtitles = await api.media_analyzer.extract_subtitles_sample(processed_file)
            except Exception:
                pass
        raw_fn = t.get("raw_filename") or Path(t.get("raw_path", "")).name
        batch_inputs.append({
            "track_id": t["id"],
            "track_index": t["track_index"],
            "duration_seconds": t["duration_seconds"],
            "raw_filename": raw_fn,
            "subtitles_sample": subtitles,
            "title_card_images": frames,
            "thumbnail_path": thumb_path if thumb_path.exists() else None,
        })
    return batch_inputs


async def _apply_catalog_match(
    track: dict,
    cm: dict,
    disc_label: str,
    changes: list[dict],
    *,
    preserve_active_status: bool = True,
) -> dict:
    api = _api()
    tid = track["id"]
    exclude_extras = api.settings.exclude_extras
    is_extra = cm.get("canonical_episode") is None
    if preserve_active_status and track.get("status") in ("ripped", "transcoding", "interrupted") and not cm.get("is_duplicate_cut"):
        target_status = track.get("status")
    else:
        target_status = "ignored" if (is_extra and exclude_extras) else "staged"

    new_data = {
        "show": cm["canonical_show"],
        "season": cm["canonical_season"],
        "episode": None if (is_extra and exclude_extras) else cm["canonical_episode"],
        "title": cm["canonical_title"],
        "second_episode": None if (is_extra and exclude_extras) else cm.get("second_episode"),
        "second_title": None if (is_extra and exclude_extras) else cm.get("second_title"),
        "status": target_status,
        "confidence": cm["confidence"],
        "reasoning": cm["reasoning"],
    }
    old_data = _snapshot_track(track, include_media=False)
    changed_fields = compute_track_changes(old_data, new_data)
    if changed_fields:
        changes.append(_build_change_entry(track, tid, disc_label, old_data, new_data, changed_fields))

    thumb_path = api.settings.staging_dir / "thumbnails" / f"{tid}.jpg"
    await api.job_store.update_track(
        tid,
        canonical_show=new_data["show"],
        canonical_season=new_data["season"],
        canonical_episode=new_data["episode"],
        canonical_title=new_data["title"],
        second_episode=new_data["second_episode"],
        second_title=new_data["second_title"],
        confidence=new_data["confidence"],
        reasoning=new_data["reasoning"],
        thumbnail_path=str(thumb_path) if thumb_path.exists() else None,
        ai_matched=0,
        status=new_data["status"],
    )
    return new_data


_DIGIT_ALIAS_PREFIX_RE = re.compile(
    r'^(?:DS9|B5|SG1)(?:$|[\s_\-]+|(?=(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?|DISC|D|V|PT|PART)\s*\d))',
    re.IGNORECASE,
)
_EXPLICIT_SEASON_TOKEN_RE = re.compile(
    r'(?:\b|(?<=[A-Za-z]))(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?)[\s_]*\d+(?:\b|(?=[A-Za-z]))',
    re.IGNORECASE,
)


def _has_explicit_season_in_label(disc_label: str) -> bool:
    """Returns True only when `disc_label` explicitly encodes a season/book/series/volume number."""
    cleaned = re.sub(r'(\(.*?\))[\s\-_]+[A-Za-z]\d*$', r'\1', (disc_label or "")).strip()
    cleaned = cleaned.replace("_", " ").strip()
    cleaned = _DIGIT_ALIAS_PREFIX_RE.sub("", cleaned).strip()
    return bool(_EXPLICIT_SEASON_TOKEN_RE.search(cleaned))


def _filter_catalog_for_season_override(
    canonical_eps: list[dict],
    season_override: Optional[int],
) -> list[dict]:
    """Filters canonical catalog episodes to `season_override` when specified."""
    if season_override is None or not canonical_eps:
        return canonical_eps
    filtered = [ep for ep in canonical_eps if ep.get("season") == season_override]
    return filtered or canonical_eps


async def _load_owned_library_context(
    show_names: list[str],
    canonical_eps: list[dict],
    *,
    exclude_job_id: Optional[str] = None,
) -> tuple[set[tuple[int, int]], list[str]]:
    """Loads exported/on-disk/staged episodes for a show and returns `(owned_set, prompt_summary_lines)`."""
    api = _api()
    clean_names = [str(s).strip() for s in show_names if s and str(s).strip()]
    if not clean_names:
        return set(), []
    try:
        owned_eps = await get_owned_episodes_for_show(
            getattr(api, "job_store", None),
            getattr(getattr(api, "settings", None), "media_dir", None),
            clean_names,
            exclude_job_id=exclude_job_id,
        )
        summary = format_library_episodes_summary(owned_eps, canonical_eps)
        return owned_eps, summary
    except Exception as exc:
        logger.debug("Owned library context lookup skipped for %s: %s", clean_names, exc)
        return set(), []


def _detect_disc_coherence_season(
    ai_results: list[Any],
    owned_episodes: set[tuple[int, int]],
    canonical_episodes: list[dict],
    season_hint: Optional[int],
) -> Optional[int]:
    """
    When a multi-season TV disc has no explicit season hint and mixes seasons across its tracks,
    detects whether high-confidence / multiple unowned anchors lock cleanly onto a single unowned season.
    """
    if season_hint is not None or not canonical_episodes or not ai_results:
        return None

    catalog_seasons = {int(ep["season"]) for ep in canonical_episodes if ep.get("season") is not None}
    if len(catalog_seasons) <= 1:
        return None

    tv_results = [
        r for r in ai_results
        if getattr(r, "media_type", "tv") != "movie"
        and getattr(r, "season", None) is not None
        and getattr(r, "episode", None) is not None
    ]
    if len(tv_results) < 3:
        return None

    matched_seasons = {int(r.season) for r in tv_results}
    if len(matched_seasons) <= 1:
        return None

    unowned_count: Counter[int] = Counter()
    strong_unowned_count: Counter[int] = Counter()
    total_count: Counter[int] = Counter()

    for r in tv_results:
        s_num = int(r.season)
        e_num = int(r.episode)
        total_count[s_num] += 1
        is_owned = (s_num, e_num) in owned_episodes
        if getattr(r, "second_episode", None) is not None:
            is_owned = is_owned and ((s_num, int(r.second_episode)) in owned_episodes)
        if not is_owned:
            unowned_count[s_num] += 1
            if float(getattr(r, "confidence", 0.0) or 0.0) >= 0.85:
                strong_unowned_count[s_num] += 1

    candidates = [s for s in matched_seasons if s in catalog_seasons and unowned_count[s] > 0]
    if not candidates:
        return None

    candidates.sort(
        key=lambda s: (unowned_count[s], strong_unowned_count[s], total_count[s]),
        reverse=True,
    )
    best_s = candidates[0]
    runner_up_unowned = unowned_count[candidates[1]] if len(candidates) > 1 else 0
    if unowned_count[best_s] <= runner_up_unowned:
        return None

    if unowned_count[best_s] >= 2:
        return best_s
    if strong_unowned_count[best_s] >= 1 and runner_up_unowned == 0:
        return best_s
    return None


async def _run_disc_season_coherence_pass(
    disc_label: str,
    show_hint: str,
    ai_eval_tracks: list[dict],
    batch_inputs: list[dict],
    ai_results: list[Any],
    canonical_eps: list[dict],
    owned_eps: set[tuple[int, int]],
    library_summary: list[str],
    season_hint: Optional[int],
) -> tuple[list[Any], Optional[int]]:
    """
    Re-matches outlier tracks from other seasons strictly within the detected anchor season
    so single-season discs don't drift into already-owned seasons.
    """
    target_s = _detect_disc_coherence_season(ai_results, owned_eps, canonical_eps, season_hint)
    if target_s is None:
        return ai_results, season_hint

    season_eps = [ep for ep in canonical_eps if ep.get("season") == target_s]
    if not season_eps:
        return ai_results, season_hint

    outliers: list[tuple[int, Any]] = []
    claimed_in_target: list[str] = []
    for idx, res in enumerate(ai_results):
        if getattr(res, "media_type", "tv") == "movie" or getattr(res, "episode", None) is None:
            continue
        if res.season == target_s:
            ep_label = f"S{target_s:02d}E{int(res.episode):02d}"
            if getattr(res, "second_episode", None):
                ep_label += f"-E{int(res.second_episode):02d}"
            t_idx = batch_inputs[idx].get("track_index", idx) if idx < len(batch_inputs) else idx
            claimed_in_target.append(f"{ep_label}: '{res.episode_title}' (Track #{t_idx + 1})")
        else:
            outliers.append((idx, res))

    if not outliers:
        return ai_results, season_hint

    api = _api()
    await api.emit_log(
        f"Season coherence pass for '{disc_label}': anchors locked to Season {target_s}; re-matching {len(outliers)} outlier track(s)...",
        "ai",
    )

    input_by_tid = {
        (inp.get("track_id") or inp.get("id")): inp
        for inp in batch_inputs
        if inp.get("track_id") or inp.get("id")
    }
    updated_results = list(ai_results)
    accepts_lib = bool(library_summary) and _callable_accepts_kwarg(api.gemini_matcher.match_track, "already_in_library")

    for idx, old_res in outliers:
        tid = getattr(old_res, "track_id", None)
        if not tid and idx < len(ai_eval_tracks):
            tid = ai_eval_tracks[idx].get("id")
        inp = input_by_tid.get(tid) if tid else None
        if inp is None and idx < len(batch_inputs):
            inp = batch_inputs[idx]
        if inp is None:
            continue

        tidx = inp.get("track_index", idx)
        images = list(inp.get("title_card_images") or [])
        thumb = inp.get("thumbnail_path")
        if not images and thumb and Path(thumb).exists():
            images = [Path(thumb)]
        norm_images = [Path(p) for p in images if isinstance(p, (str, Path))]

        kwargs: dict[str, Any] = dict(
            show_hint=show_hint,
            season_hint=target_s,
            track_index=tidx,
            duration_seconds=inp.get("duration_seconds", 0),
            subtitles_sample=inp.get("subtitles_sample") or "",
            title_card_images=norm_images,
            canonical_episodes=season_eps,
            raw_filename=inp.get("raw_filename"),
            already_claimed_episodes=list(claimed_in_target),
        )
        if accepts_lib:
            kwargs["already_in_library"] = library_summary

        try:
            new_res = await api.gemini_matcher.match_track(**kwargs)
            new_res.track_id = tid
            if getattr(new_res, "media_type", "tv") != "movie" and getattr(new_res, "episode", None) is not None:
                new_res.season = target_s
                ep_label = f"S{target_s:02d}E{int(new_res.episode):02d}"
                if getattr(new_res, "second_episode", None):
                    ep_label += f"-E{int(new_res.second_episode):02d}"
                claimed_in_target.append(f"{ep_label}: '{new_res.episode_title}' (Track #{tidx + 1})")
            reason = str(getattr(new_res, "reasoning", "") or "").strip()
            note = f"[Season Coherence: locked to S{target_s:02d}]"
            new_res.reasoning = f"{reason} {note}".strip() if reason else note
            updated_results[idx] = new_res
        except Exception as err:
            logger.warning(
                "Season coherence re-match failed for track %s on '%s' (%s); keeping initial match.",
                tid, disc_label, err,
            )

    return updated_results, target_s


def _is_full_vs_half_duration(longer_dur: int, shorter_dur: int) -> bool:
    return longer_dur >= 1150 and 0 < shorter_dur < 850 and longer_dur >= shorter_dur * 1.6


def _detect_disc_assignment_anomalies(
    ai_results: list[Any],
    ai_eval_tracks: list[dict],
    canonical_eps: list[dict],
    season_hint: Optional[int],
    owned_eps: Optional[set[tuple[int, int]]] = None,
) -> list[str]:
    """
    Detects disc-level matching anomalies (same-duration episode collisions, sequence inversions,
    interior gaps in a single-season track list, or cross-disc/library overlaps on partially-owned discs)
    so Gemini can reconcile the disc holistically.
    Returns an empty list on clean discs.
    """
    if len(ai_results) < 2:
        return []

    tracks_by_id = {
        str(t.get("id") or t.get("track_id")): t
        for t in ai_eval_tracks
        if (t.get("id") or t.get("track_id"))
    }

    tv_entries: list[dict] = []
    for idx, res in enumerate(ai_results):
        if getattr(res, "media_type", "tv") == "movie" or getattr(res, "episode", None) is None:
            continue
        tid = getattr(res, "track_id", None)
        t_orig = tracks_by_id.get(str(tid)) if tid else None
        if t_orig is None and idx < len(ai_eval_tracks):
            t_orig = ai_eval_tracks[idx]
        t_orig = t_orig or {}
        t_idx = int(t_orig.get("track_index", idx))
        dur = int(t_orig.get("duration_seconds") or 0)
        s_num = int(getattr(res, "season", None) or season_hint or 1)
        ep_num = int(res.episode)
        sec_ep = int(res.second_episode) if getattr(res, "second_episode", None) is not None else None
        tv_entries.append({
            "track_index": t_idx,
            "raw_filename": t_orig.get("raw_filename") or f"Track #{t_idx + 1}",
            "dur": dur,
            "season": s_num,
            "episode": ep_num,
            "second_episode": sec_ep,
            "title": str(getattr(res, "episode_title", "") or ""),
        })

    if len(tv_entries) < 2:
        return []

    anomalies: list[str] = []
    by_ep: dict[tuple[int, int], list[dict]] = {}
    for entry in tv_entries:
        by_ep.setdefault((entry["season"], entry["episode"]), []).append(entry)

    catalog_eps_by_season: dict[int, set[int]] = {}
    for ep in canonical_eps or []:
        if ep.get("season") is not None and ep.get("episode") is not None:
            catalog_eps_by_season.setdefault(int(ep["season"]), set()).add(int(ep["episode"]))

    has_collision = False
    for (s_num, ep_num), group in sorted(by_ep.items()):
        if len(group) < 2:
            continue
        comparable_pair = False
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                d1, d2 = group[i]["dur"], group[j]["dur"]
                hi, lo = max(d1, d2), min(d1, d2)
                if abs(d1 - d2) <= 180 and not _is_full_vs_half_duration(hi, lo):
                    comparable_pair = True
                    break
            if comparable_pair:
                break
        if comparable_pair:
            has_collision = True
            track_labels = ", ".join(
                f"Track #{item['track_index'] + 1} ({item['raw_filename']})"
                for item in sorted(group, key=lambda x: x["track_index"])
            )
            claimed_in_s = {e["episode"] for e in tv_entries if e["season"] == s_num}
            claimed_in_s.update(e["second_episode"] for e in tv_entries if e["season"] == s_num and e["second_episode"] is not None)
            missing_in_s = sorted(catalog_eps_by_season.get(s_num, set()) - claimed_in_s)
            miss_hint = (
                f" (unclaimed catalog episodes in S{s_num:02d}: " + ", ".join(f"E{e:02d}" for e in missing_in_s) + ")"
                if missing_in_s
                else ""
            )
            anomalies.append(f"Duplicate assignment for S{s_num:02d}E{ep_num:02d} across {track_labels}{miss_hint}")

    matched_seasons = {e["season"] for e in tv_entries}
    if len(matched_seasons) == 1 and len(tv_entries) >= 3:
        s_only = next(iter(matched_seasons))
        ordered = sorted(tv_entries, key=lambda x: x["track_index"])
        has_inversion = False
        for a, b in zip(ordered, ordered[1:]):
            if a["episode"] > b["episode"]:
                has_inversion = True
                anomalies.append(
                    f"Episode order inversion: Track #{a['track_index'] + 1} (S{s_only:02d}E{a['episode']:02d}) "
                    f"precedes Track #{b['track_index'] + 1} (S{s_only:02d}E{b['episode']:02d})"
                )

        assigned_set = {e["episode"] for e in ordered}
        assigned_set.update(e["second_episode"] for e in ordered if e["second_episode"] is not None)
        cat_set = catalog_eps_by_season.get(s_only, set())
        if assigned_set and cat_set:
            min_ep, max_ep = min(assigned_set), max(assigned_set)
            interior_span_count = sum(1 for e in cat_set if min_ep <= e <= max_ep)
            interior_gaps = [e for e in sorted(cat_set) if min_ep < e < max_ep and e not in assigned_set]
            if interior_gaps and (has_collision or has_inversion or len(ordered) >= interior_span_count):
                gap_str = ", ".join(f"S{s_only:02d}E{e:02d}" for e in interior_gaps)
                anomalies.append(
                    f"Interior gap between S{s_only:02d}E{min_ep:02d} and S{s_only:02d}E{max_ep:02d}: missing {gap_str}"
                )

        # Single-track sequence-jump outlier detection (e.g., Track #1 misidentified as E01 before E09-E13 cluster)
        for entry in ordered:
            others = [o for o in ordered if o is not entry]
            if len(others) < 2:
                continue
            other_eps = {o["episode"] for o in others}
            other_eps.update(o["second_episode"] for o in others if o["second_episode"] is not None)
            if not other_eps:
                continue
            o_min, o_max = min(other_eps), max(other_eps)
            e_ep = entry["episode"]
            dist = (o_min - e_ep) if e_ep < o_min else ((e_ep - o_max) if e_ep > o_max else 0)
            if dist >= 3 and (o_max - o_min) <= len(other_eps) + 2:
                suggested: list[int] = []
                if cat_set:
                    adj_slot = (o_min - 1) if e_ep < o_min else (o_max + 1)
                    if (
                        adj_slot in cat_set
                        and adj_slot not in other_eps
                        and (not owned_eps or (s_only, adj_slot) not in owned_eps)
                    ):
                        suggested.append(adj_slot)
                    for gap_ep in sorted(cat_set):
                        if o_min < gap_ep < o_max and gap_ep not in other_eps and gap_ep not in suggested:
                            if not owned_eps or (s_only, gap_ep) not in owned_eps:
                                suggested.append(gap_ep)
                slot_hint = (
                    " (likely missing adjacent slot: " + ", ".join(f"S{s_only:02d}E{s:02d}" for s in suggested) + ")"
                    if suggested
                    else ""
                )
                anomalies.append(
                    f"Sequence outlier: Track #{entry['track_index'] + 1} ({entry['raw_filename']}) "
                    f"assigned to S{s_only:02d}E{e_ep:02d} jumps {dist} episodes from the disc cluster "
                    f"S{s_only:02d}E{o_min:02d}-E{o_max:02d}{slot_hint}"
                )

    if owned_eps:
        def _entry_is_owned(entry: dict) -> bool:
            if (entry["season"], entry["episode"]) not in owned_eps:
                return False
            if entry["second_episode"] is not None:
                return (entry["season"], entry["second_episode"]) in owned_eps
            return True

        has_unowned_track = any(not _entry_is_owned(entry) for entry in tv_entries)
        if has_unowned_track:
            assigned_by_season: dict[int, set[int]] = {}
            for entry in tv_entries:
                s_set = assigned_by_season.setdefault(entry["season"], set())
                s_set.add(entry["episode"])
                if entry["second_episode"] is not None:
                    s_set.add(entry["second_episode"])

            owned_by_season: dict[int, set[int]] = {}
            for s_o, e_o in owned_eps:
                owned_by_season.setdefault(int(s_o), set()).add(int(e_o))

            for entry in sorted(tv_entries, key=lambda x: x["track_index"]):
                if not _entry_is_owned(entry):
                    continue
                s_num = entry["season"]
                ep_num = entry["episode"]
                unclaimed_in_s = sorted(
                    catalog_eps_by_season.get(s_num, set())
                    - assigned_by_season.get(s_num, set())
                    - owned_by_season.get(s_num, set())
                )
                unclaimed_hint = (
                    f" (unclaimed unowned episodes in S{s_num:02d}: " + ", ".join(f"E{e:02d}" for e in unclaimed_in_s) + ")"
                    if unclaimed_in_s
                    else ""
                )
                anomalies.append(
                    f"Cross-disc/library overlap: Track #{entry['track_index'] + 1} ({entry['raw_filename']}) "
                    f"assigned to S{s_num:02d}E{ep_num:02d} which is already in Plex/staging{unclaimed_hint}"
                )

    return anomalies


async def _run_disc_collision_reconciliation_pass(
    *,
    disc_label: str,
    show_hint: str,
    ai_eval_tracks: list[dict],
    batch_inputs: list[dict],
    ai_results: list[Any],
    canonical_eps: list[dict],
    library_summary: list[str],
    season_hint: Optional[int],
    owned_eps: Optional[set[tuple[int, int]]] = None,
) -> list[Any]:
    """Runs one holistic Gemini reconciliation pass when a disc exhibits collisions, gaps, inversions, or cross-disc overlaps."""
    api = _api()
    anomalies = _detect_disc_assignment_anomalies(
        ai_results,
        ai_eval_tracks,
        canonical_eps,
        season_hint,
        owned_eps=owned_eps,
    )
    if not anomalies:
        return ai_results

    reconcile_fn = getattr(api.gemini_matcher, "reconcile_disc_assignments", None)
    if not callable(reconcile_fn):
        return ai_results

    target_season = season_hint
    if target_season is None:
        tv_seasons = {
            int(r.season)
            for r in ai_results
            if getattr(r, "media_type", "tv") != "movie" and getattr(r, "season", None) is not None and getattr(r, "episode", None) is not None
        }
        if len(tv_seasons) == 1:
            target_season = next(iter(tv_seasons))

    scoped_catalog = _filter_catalog_for_season_override(canonical_eps, target_season)
    await api.emit_log(
        f"Disc reconciliation pass for '{disc_label}': {'; '.join(anomalies[:3])}...",
        "ai",
    )

    try:
        reconciled = await reconcile_fn(
            show_hint=show_hint,
            season_hint=target_season,
            disc_label=disc_label,
            tracks=batch_inputs,
            initial_results=ai_results,
            canonical_episodes=scoped_catalog,
            anomalies=anomalies,
            already_in_library=library_summary,
        )
        if (
            isinstance(reconciled, list)
            and len(reconciled) == len(ai_results)
            and all(hasattr(item, "episode") and hasattr(item, "confidence") for item in reconciled)
        ):
            return reconciled
    except Exception as err:
        logger.warning("Disc collision reconciliation failed for '%s' (%s); keeping initial matches.", disc_label, err)
    return ai_results


def _make_dynamic_catalog_resolver(canonical_eps: list[dict]):
    """Builds a callback that dynamically populates `canonical_eps` once Gemini identifies the show."""
    api = _api()

    async def _resolve_dynamic_catalog(discovered_show: str) -> list[dict]:
        eps = await api.metadata_fetcher.get_canonical_episodes(discovered_show, None)
        if eps:
            canonical_eps.extend(eps)
            await api.emit_log(
                f"Loaded {len(eps)} canonical episode(s) for '{discovered_show}' from TVMaze.",
                "ai",
            )
        return eps

    return _resolve_dynamic_catalog


async def _apply_validated_ai_results(
    ai_eval_tracks: list[dict],
    ai_results: list[Any],
    season_hint: Optional[int],
    changes: list[dict],
    *,
    canonical_episodes: Optional[list[dict]] = None,
    fallback_first_track: bool = False,
    disc_label_override: Optional[str] = None,
    log_verb: str = "Gemini matched Track",
    forced_season: Optional[int] = None,
) -> None:
    api = _api()
    candidates = []
    for res in ai_results:
        tid = res.track_id or (ai_eval_tracks[0]["id"] if (fallback_first_track and ai_eval_tracks) else None)
        if not fallback_first_track:
            t_orig = next((x for x in ai_eval_tracks if x["id"] == tid), None)
            if not t_orig:
                continue

        classified = api._resolve_ai_match_classification(res, season_hint, api.settings.exclude_extras)
        resolved_season = classified["season"]
        if forced_season is not None and classified["media_type"] != "movie" and classified["episode"] is not None:
            resolved_season = forced_season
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
        _snap_candidate_to_canonical(cand, canonical_episodes, season_hint)
        candidates.append(cand)

    validated_candidates = deduplicate_and_validate_disc_tracks(
        ai_eval_tracks, candidates, api.settings.exclude_extras
    )

    for item in validated_candidates:
        tid = item["track_id"]
        t_orig = next((x for x in ai_eval_tracks if x["id"] == tid), None)
        if not fallback_first_track and not t_orig:
            continue
        thumb_path = api.settings.staging_dir / "thumbnails" / f"{tid}.jpg"

        is_movie = item.get("media_type") == "movie"
        status_to_set = item["status"]
        if t_orig and t_orig.get("status") in ("ripped", "transcoding", "interrupted") and status_to_set == "staged":
            status_to_set = t_orig.get("status")
        target_season = item["season"]
        target_episode = item["episode"]
        target_media_type = item.get("media_type", "tv")
        target_year = item.get("year")
        target_title = item.get("title", "")
        target_show = item.get("show") or (t_orig.get("canonical_show") if t_orig else None)
        target_second_episode = item.get("second_episode")
        target_second_title = item.get("second_title")
        target_confidence = item.get("confidence", 1.0)
        target_reasoning = item.get("reasoning", "")
        is_play_all = "Play All" in target_title or "Compilation" in target_title

        old_data = _snapshot_track(t_orig, include_media=True)
        new_data = {
            "show": target_show,
            "season": target_season,
            "episode": target_episode,
            "title": target_title,
            "second_episode": target_second_episode,
            "second_title": target_second_title,
            "media_type": target_media_type,
            "year": target_year,
            "status": status_to_set,
            "confidence": target_confidence,
            "reasoning": target_reasoning,
        }
        changed_fields = compute_track_changes(old_data, new_data)
        if changed_fields:
            lbl = disc_label_override if disc_label_override is not None else (t_orig.get("disc_label", "Unknown") if t_orig else "Unknown")
            changes.append(_build_change_entry(t_orig, tid, lbl, old_data, new_data, changed_fields))

        ai_snapshot = build_ai_match_snapshot(
            canonical_show=target_show,
            canonical_season=target_season,
            canonical_episode=target_episode,
            canonical_title=target_title,
            second_episode=target_second_episode,
            second_title=target_second_title,
            media_type=target_media_type,
            year=target_year,
            confidence=target_confidence,
            reasoning=target_reasoning,
            status=status_to_set,
        )
        await api.job_store.update_track(
            tid,
            canonical_show=target_show,
            canonical_season=target_season,
            canonical_episode=target_episode,
            canonical_title=target_title,
            second_episode=target_second_episode,
            second_title=target_second_title,
            media_type=target_media_type,
            year=target_year,
            confidence=target_confidence,
            reasoning=target_reasoning,
            thumbnail_path=str(thumb_path) if thumb_path.exists() else None,
            ai_matched=1,
            ai_match_snapshot=ai_snapshot,
            status=status_to_set,
        )
        ep_str = _format_ep_log_tag(
            is_movie=is_movie,
            season=target_season,
            episode=target_episode,
            second_episode=target_second_episode,
            year=target_year,
            is_play_all=is_play_all,
        )
        await api.emit_log(
            f"{log_verb}: {target_show} {ep_str} - '{target_title}' ({target_confidence*100:.0f}%)",
            "ai",
        )


async def _finalize_reidentify(
    *,
    mode: str,
    total_checked: int,
    changes: list[dict],
    ai_error: Optional[str] = None,
    progress_extra: Optional[dict[str, Any]] = None,
    summary_extra: Optional[dict[str, Any]] = None,
    broadcast_staging: bool = True,
) -> dict:
    api = _api()
    if broadcast_staging:
        staged = await api.job_store.get_staged_tracks()
        await api.broadcast_ws("staging_update", [TrackResponse(**t).model_dump() for t in staged])

    ts = datetime.now(timezone.utc).isoformat()
    summary: dict[str, Any] = {
        "status": "error" if ai_error else "completed",
        "mode": mode,
        "total_checked": total_checked,
        "changed_count": len(changes),
        "unchanged_count": total_checked - len(changes),
        "changes": changes,
        "timestamp": ts,
    }
    if ai_error is not None or summary_extra is None or "error" in (summary_extra or {}):
        summary["error"] = ai_error
    if summary_extra:
        for k, v in summary_extra.items():
            summary[k] = v

    progress_fields: dict[str, Any] = {
        "is_active": False,
        "mode": mode,
        "current": api.active_reidentify_progress.get("total", 1),
        "percentage": 100.0,
        "is_complete": True,
        "timestamp": ts,
    }
    if progress_extra:
        progress_fields.update(progress_extra)
    await _emit_reidentify_progress(progress_fields)
    await api.broadcast_ws("reidentify_summary", summary)
    return summary


async def reidentify_single_track(
    track_id: str,
    use_ai: bool = False,
    season_override: Optional[int] = None,
) -> dict:
    api = _api()
    mode = "ai" if use_ai else "deterministic"
    async with api.job_store.get_connection() as db:
        async with db.execute("""
            SELECT t.*, j.disc_label, j.disc_type
            FROM tracks t
            JOIN jobs j ON t.job_id = j.id
            WHERE t.id = ?
        """, (track_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                return {
                    "status": "not_found",
                    "mode": mode,
                    "total_checked": 0,
                    "changed_count": 0,
                    "unchanged_count": 0,
                    "changes": [],
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            track = dict(row)

    processed_file = Path(track.get("transcode_path") or track["raw_path"])
    if not processed_file.exists():
        await api.emit_log(f"Cannot re-identify track {track_id}: file {processed_file} missing", "error")
        return {
            "status": "error",
            "mode": mode,
            "error": f"File {processed_file} missing",
            "total_checked": 1,
            "changed_count": 0,
            "unchanged_count": 1,
            "changes": [],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    thumb_path = api.settings.staging_dir / "thumbnails" / f"{track_id}.jpg"
    if not thumb_path.exists():
        await api.media_analyzer.extract_thumbnail(processed_file, thumb_path)

    disc_label = track.get("disc_label") or "Unknown"
    show_hint, season_hint, disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
    ai_season_hint = (
        season_override
        if season_override is not None
        else (season_hint if _has_explicit_season_in_label(disc_label) else None)
    )
    if season_override is not None:
        season_hint = season_override
    sibling_tracks = _exclude_split_parent_tracks(await api.job_store.get_tracks_for_job(track["job_id"]))
    show_hint, canonical_eps = await _resolve_canonical_episodes_for_disc(show_hint, sibling_tracks or [track])
    effective_catalog_season = season_override if season_override is not None else (ai_season_hint if use_ai else None)
    canonical_eps = _filter_catalog_for_season_override(canonical_eps, effective_catalog_season)

    changes: list[dict] = []

    # Check declarative Box Set Profile first (100% verified physical DVD ground truth)
    boxset_match = None
    if getattr(api.metadata_fetcher, "boxset_registry", None):
        boxset_siblings = _prepare_boxset_reidentify_tracks(sibling_tracks)
        saved_fp = api.drive_manager.get_fingerprint_for_job(track["job_id"])
        b_matches = api.metadata_fetcher.boxset_registry.map_tracks(
            show_hint=show_hint,
            raw_label=disc_label,
            season=season_hint,
            disc_number=disc_num,
            tracks=boxset_siblings,
            disc_fingerprint=saved_fp,
        )
        if b_matches:
            boxset_match = next((m for m in b_matches if m["track_id"] == track_id), None)

    ai_error = None
    if boxset_match:
        new_data = await _apply_catalog_match(
            track, boxset_match, disc_label, changes, preserve_active_status=False
        )
        ep_str = f"S{new_data['season']:02d}E{new_data['episode']:02d}" if new_data["episode"] else "Extra"
        await api.emit_log(
            f"Box Set Profile matched Track {track['track_index']+1}: {new_data['show']} {ep_str} - '{new_data['title']}' (100%)",
            "info",
        )
    elif use_ai:
        if not api.settings.gemini_api_key:
            ai_error = "Gemini API key is not configured"
            await api.emit_log("Gemini API key is not configured; cannot perform on-demand AI matching.", "warning")
        else:
            try:
                frames = await api.media_analyzer.extract_title_card_frames(
                    processed_file, api.settings.staging_dir / "frames"
                )
                subtitles = await api.media_analyzer.extract_subtitles_sample(processed_file)
                raw_fn = track.get("raw_filename") or Path(track.get("raw_path", "")).name
                sibling_tracks = _exclude_split_parent_tracks(await api.job_store.get_tracks_for_job(track["job_id"]))
                identified_siblings = [
                    tr for tr in sibling_tracks
                    if tr.get("id") != track_id and not _is_unidentified_placeholder_track(tr)
                ]
                already_claimed = [
                    claimed
                    for tr in identified_siblings
                    if (claimed := _format_claimed_episode(tr, ai_season_hint))
                ]
                eff_show_hint = show_hint
                if not canonical_eps:
                    sibling_show = next(
                        (tr.get("canonical_show") for tr in identified_siblings if tr.get("canonical_show")),
                        None,
                    )
                    if sibling_show:
                        eff_show_hint = sibling_show
                model_name = getattr(api.gemini_matcher, "model_name", None) or getattr(api.settings, "gemini_model", "gemini")
                _, library_summary = await _load_owned_library_context(
                    [eff_show_hint, show_hint, track.get("canonical_show") or ""],
                    canonical_eps,
                    exclude_job_id=track.get("job_id"),
                )
                await api.emit_log(
                    f"AI match ({model_name}): analyzing Track #{track['track_index']+1} ('{raw_fn}', {len(frames)} frame(s))...",
                    "ai",
                )
                track_kwargs: dict[str, Any] = dict(
                    show_hint=eff_show_hint,
                    season_hint=ai_season_hint,
                    track_index=track["track_index"],
                    duration_seconds=track["duration_seconds"],
                    subtitles_sample=subtitles,
                    title_card_images=frames,
                    canonical_episodes=canonical_eps,
                    raw_filename=raw_fn,
                    already_claimed_episodes=already_claimed or None,
                )
                if library_summary and _callable_accepts_kwarg(api.gemini_matcher.match_track, "already_in_library"):
                    track_kwargs["already_in_library"] = library_summary
                match = await api.gemini_matcher.match_track(**track_kwargs)
                classified = api._resolve_ai_match_classification(match, ai_season_hint, api.settings.exclude_extras)
                if not canonical_eps and match.media_type == "tv" and match.show_title and len(match.show_title.strip()) >= 3:
                    canonical_eps = await api.metadata_fetcher.get_canonical_episodes(match.show_title.strip(), None)
                    canonical_eps = _filter_catalog_for_season_override(canonical_eps, season_override)
                resolved_season = classified["season"]
                if season_override is not None and classified["media_type"] != "movie" and classified["episode"] is not None:
                    resolved_season = season_override
                old_data = _snapshot_track(track, include_media=False)
                new_data = {
                    "show": match.show_title,
                    "season": resolved_season,
                    "episode": classified["episode"],
                    "title": match.episode_title,
                    "second_episode": match.second_episode,
                    "second_title": match.second_title,
                    "media_type": classified["media_type"],
                    "year": classified["year"],
                    "status": classified["status"],
                    "confidence": match.confidence,
                    "reasoning": match.reasoning,
                }
                _snap_candidate_to_canonical(new_data, canonical_eps, season_hint)
                changed_fields = compute_track_changes(old_data, new_data)
                if changed_fields:
                    changes.append(_build_change_entry(track, track_id, disc_label, old_data, new_data, changed_fields))

                ai_snapshot = build_ai_match_snapshot(
                    canonical_show=new_data["show"],
                    canonical_season=new_data["season"],
                    canonical_episode=new_data["episode"],
                    canonical_title=new_data["title"],
                    second_episode=new_data["second_episode"],
                    second_title=new_data["second_title"],
                    media_type=new_data["media_type"],
                    year=new_data["year"],
                    confidence=new_data["confidence"],
                    reasoning=new_data["reasoning"],
                    status=new_data["status"],
                )
                await api.job_store.update_track(
                    track_id,
                    canonical_show=new_data["show"],
                    canonical_season=new_data["season"],
                    canonical_episode=new_data["episode"],
                    canonical_title=new_data["title"],
                    second_episode=new_data["second_episode"],
                    second_title=new_data["second_title"],
                    media_type=new_data["media_type"],
                    year=new_data["year"],
                    confidence=new_data["confidence"],
                    reasoning=new_data["reasoning"],
                    thumbnail_path=str(thumb_path) if thumb_path.exists() else None,
                    ai_matched=1,
                    ai_match_snapshot=ai_snapshot,
                    status=new_data["status"],
                )
                ep_str = _format_ep_log_tag(
                    is_movie=classified["is_movie"],
                    season=new_data["season"],
                    episode=new_data["episode"],
                    second_episode=new_data["second_episode"],
                    year=classified["year"],
                    is_play_all=classified["is_play_all"],
                )
                await api.emit_log(
                    f"Gemini re-matched Track {track['track_index']+1}: {new_data['show']} {ep_str} - '{new_data['title']}' ({match.confidence * 100:.0f}%)",
                    "ai",
                )
            except Exception as e:
                ai_error = str(e) or type(e).__name__
                await api.emit_log(
                    f"Gemini matching error for Track {track['track_index']+1}: {ai_error}. Existing assignment preserved.",
                    "warning",
                )
    else:
        # Deterministic DVD catalog match (0 API calls, free local)
        if canonical_eps:
            sibling_tracks = await api.job_store.get_tracks_for_job(track["job_id"])
            non_playall_siblings = [
                t for t in sibling_tracks
                if "Play All Compilation" not in (t.get("canonical_title") or "")
            ]
            cat_matches = api.metadata_fetcher.map_disc_tracks_deterministically(
                show_hint, season_hint or 1, disc_num, non_playall_siblings, canonical_eps, raw_label=track.get("disc_label")
            )
            this_match = next((m for m in cat_matches if m["track_id"] == track_id), None)
            if this_match and this_match.get("confidence", 0) >= 0.90:
                new_data = await _apply_catalog_match(
                    track, this_match, disc_label, changes, preserve_active_status=False
                )
                ep_str = f"S{this_match['canonical_season']:02d}E{this_match['canonical_episode']:02d}" if this_match["canonical_episode"] else "Extra"
                await api.emit_log(
                    f"Catalog matched Track {track['track_index']+1}: {this_match['canonical_show']} {ep_str} - '{this_match['canonical_title']}' ({this_match['confidence']*100:.0f}%)",
                    "info",
                )

    return await _finalize_reidentify(
        mode=mode,
        total_checked=1,
        changes=changes,
        ai_error=ai_error,
        summary_extra={"error": ai_error},
    )


async def reidentify_disc_tracks(
    disc_label: Optional[str] = None,
    job_id: Optional[str] = None,
    use_ai: bool = False,
    only_unmatched: Optional[bool] = None,
    season_override: Optional[int] = None,
) -> dict:
    """
    Re-identifies all staged tracks on a specific disc (by disc_label or job_id).
    When use_ai=True, batches all tracks of this disc via Gemini AI.
    When use_ai=False, uses deterministic local catalog matching (0 API calls).
    """
    api = _api()
    mode = "ai" if use_ai else "deterministic"
    async with api.job_store.get_connection() as db:
        if job_id:
            query = """
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.status NOT IN ('archived', 'split', 'superseded', 'exported', 'rejected') AND j.id = ?
                ORDER BY t.track_index ASC
            """
            params = (job_id,)
        else:
            query = """
                SELECT t.*, j.disc_label, j.disc_type
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.status NOT IN ('archived', 'split', 'superseded', 'exported', 'rejected') AND j.disc_label = ?
                ORDER BY t.track_index ASC
            """
            params = (disc_label or "",)

        async with db.execute(query, params) as cursor:
            rows = await cursor.fetchall()
            tracks = _exclude_split_parent_tracks([dict(r) for r in rows])

    if tracks and not disc_label:
        disc_label = tracks[0].get("disc_label") or "Unknown"
    elif not disc_label:
        disc_label = "Unknown"

    if not tracks:
        await api.emit_log(f"No staged tracks found for disc '{disc_label}'.", "info")
        return await _finalize_reidentify(
            mode=mode,
            total_checked=0,
            changes=[],
            summary_extra={"disc_label": disc_label},
            broadcast_staging=False,
        )

    show_hint, season_hint, disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
    ai_season_hint = (
        season_override
        if season_override is not None
        else (season_hint if _has_explicit_season_in_label(disc_label) else None)
    )
    if season_override is not None:
        season_hint = season_override
    show_hint, canonical_eps = await _resolve_canonical_episodes_for_disc(show_hint, tracks)
    effective_catalog_season = season_override if season_override is not None else (ai_season_hint if use_ai else None)
    canonical_eps = _filter_catalog_for_season_override(canonical_eps, effective_catalog_season)
    eff_job_id = job_id or (tracks[0].get("job_id") if tracks else None)

    changes: list[dict] = []
    for t in tracks:
        await _ensure_track_thumbnail(t)

    # Check declarative Box Set Profile first (100% verified physical DVD ground truth)
    boxset_matches = None
    if getattr(api.metadata_fetcher, "boxset_registry", None):
        saved_fp = api.drive_manager.get_fingerprint_for_job(eff_job_id)
        boxset_matches = api.metadata_fetcher.boxset_registry.map_tracks(
            show_hint=show_hint,
            raw_label=disc_label,
            season=season_hint,
            disc_number=disc_num,
            tracks=_prepare_boxset_reidentify_tracks(tracks),
            disc_fingerprint=saved_fp,
        )

    ai_error = None
    if not boxset_matches and use_ai:
        if not api.settings.gemini_api_key:
            ai_error = "Gemini API key is not configured"
            await api.emit_log(
                f"Gemini API key is not configured; cannot perform on-demand AI matching for '{disc_label}'.",
                "warning",
            )
        else:
            all_candidate_tracks = [t for t in tracks if not _is_skipped_playall_or_unlinked_dup(t)]
            ai_eval_tracks, initial_claimed, eff_show_hint = _select_disc_ai_eval_tracks(
                all_candidate_tracks,
                show_hint,
                ai_season_hint,
                canonical_eps=canonical_eps,
                only_unmatched=only_unmatched,
            )
            if only_unmatched is True and not ai_eval_tracks:
                await api.emit_log(
                    f"Skipping Gemini AI match for '{disc_label}': all {len(all_candidate_tracks)} track(s) have already been AI matched.",
                    "ai",
                )
            else:
                total_eval = max(len(ai_eval_tracks), 1)
                await _emit_reidentify_progress({
                    "is_active": True,
                    "scope": "disc",
                    "mode": "ai",
                    "job_id": eff_job_id,
                    "disc_label": disc_label,
                    "current": 0,
                    "total": total_eval,
                    "percentage": 5.0,
                    "current_disc_label": disc_label,
                    "is_complete": False,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })

                skip_note = (
                    f" (resuming after {len(initial_claimed)} already-identified episode(s))"
                    if initial_claimed
                    else ""
                )
                await api.emit_log(
                    f"Querying Gemini AI per track (up to 5 frames + dialogue) for {len(ai_eval_tracks)} tracks from '{disc_label}'{skip_note}...",
                    "ai",
                )
                batch_inputs = await _prepare_ai_batch_inputs(ai_eval_tracks)

                async def _on_disc_track_progress(done_idx: int, total_cnt: int, _res_item):
                    await _emit_reidentify_progress({
                        "is_active": True,
                        "scope": "disc",
                        "mode": "ai",
                        "job_id": eff_job_id,
                        "disc_label": disc_label,
                        "current": done_idx,
                        "total": max(total_cnt, 1),
                        "percentage": round((done_idx / max(total_cnt, 1)) * 100, 1),
                        "current_disc_label": disc_label,
                        "is_complete": False,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })

                try:
                    show_names = [eff_show_hint, show_hint] + [
                        str(t.get("canonical_show") or "") for t in tracks if t.get("canonical_show")
                    ]
                    owned_eps, library_summary = await _load_owned_library_context(
                        show_names,
                        canonical_eps,
                        exclude_job_id=eff_job_id,
                    )
                    match_kwargs = dict(
                        show_hint=eff_show_hint,
                        season_hint=ai_season_hint,
                        tracks=batch_inputs,
                        canonical_episodes=canonical_eps,
                        progress_callback=_on_disc_track_progress,
                    )
                    if initial_claimed:
                        match_kwargs["initial_claimed_episodes"] = initial_claimed
                    if library_summary and _callable_accepts_kwarg(api.gemini_matcher.match_tracks_batch, "already_in_library"):
                        match_kwargs["already_in_library"] = library_summary
                    if not canonical_eps and _callable_accepts_kwarg(api.gemini_matcher.match_tracks_batch, "catalog_resolver"):
                        match_kwargs["catalog_resolver"] = _make_dynamic_catalog_resolver(canonical_eps)
                    model_name = getattr(api.gemini_matcher, "model_name", None) or getattr(api.settings, "gemini_model", "gemini")
                    await api.emit_log(
                        f"AI batch match ({model_name}): analyzing {len(batch_inputs)} track(s) for '{disc_label}'...",
                        "ai",
                    )
                    ai_results = await api.gemini_matcher.match_tracks_batch(**match_kwargs)
                    ai_results, effective_season_hint = await _run_disc_season_coherence_pass(
                        disc_label=disc_label,
                        show_hint=eff_show_hint,
                        ai_eval_tracks=ai_eval_tracks,
                        batch_inputs=batch_inputs,
                        ai_results=ai_results,
                        canonical_eps=canonical_eps,
                        owned_eps=owned_eps,
                        library_summary=library_summary,
                        season_hint=ai_season_hint,
                    )
                    ai_results = await _run_disc_collision_reconciliation_pass(
                        disc_label=disc_label,
                        show_hint=eff_show_hint,
                        ai_eval_tracks=ai_eval_tracks,
                        batch_inputs=batch_inputs,
                        ai_results=ai_results,
                        canonical_eps=canonical_eps,
                        library_summary=library_summary,
                        season_hint=effective_season_hint,
                        owned_eps=owned_eps,
                    )
                    forced_s = season_override if season_override is not None else (
                        effective_season_hint if effective_season_hint != ai_season_hint else None
                    )
                    await _apply_validated_ai_results(
                        ai_eval_tracks,
                        ai_results,
                        effective_season_hint,
                        changes,
                        canonical_episodes=_filter_catalog_for_season_override(canonical_eps, forced_s),
                        fallback_first_track=True,
                        disc_label_override=disc_label,
                        log_verb="Gemini batch matched Track",
                        forced_season=forced_s,
                    )
                except Exception as e:
                    logger.warning("Gemini batch re-identification failed for %s: %s", disc_label, str(e) or type(e).__name__)
                    ai_error = str(e) or type(e).__name__
                    await api.emit_log(
                        f"Gemini batch matching failed for {disc_label}: {ai_error}. Existing assignments preserved.",
                        "warning",
                    )
    else:
        await _emit_reidentify_progress({
            "is_active": True,
            "scope": "disc",
            "mode": "deterministic",
            "job_id": eff_job_id,
            "disc_label": disc_label,
            "current": 0,
            "total": max(len(tracks), 1),
            "percentage": 15.0,
            "current_disc_label": disc_label,
            "is_complete": False,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        if boxset_matches:
            await api.emit_log(
                f"Using verified Box Set Profile for '{disc_label}' ({len(boxset_matches)} tracks, 100% confidence, physical DVD order)...",
                "info",
            )
            cat_matches = boxset_matches
        else:
            await api.emit_log(f"Starting deterministic catalog matching for {len(tracks)} tracks from '{disc_label}'...", "info")
            non_playall_tracks = [
                t for t in tracks
                if not _is_skipped_playall_or_unlinked_dup(t)
            ]
            cat_matches = api.metadata_fetcher.map_disc_tracks_deterministically(
                show_hint, season_hint or 1, disc_num, non_playall_tracks, canonical_eps, raw_label=disc_label
            )
        cat_map = {m["track_id"]: m for m in cat_matches}

        for t in tracks:
            if _is_skipped_playall_or_unlinked_dup(t):
                continue
            cm = cat_map.get(t["id"])
            if cm and cm.get("confidence", 0) >= 0.90:
                await _apply_catalog_match(t, cm, disc_label, changes, preserve_active_status=True)

    if ai_error:
        await api.emit_log(
            f"Re-identification halted due to AI error. Preserved existing assignments for '{disc_label}'.",
            "warning",
        )
    elif changes:
        await api.emit_log(
            f"Re-identification complete for '{disc_label}': {len(changes)} track(s) updated.",
            "ai" if use_ai else "info",
        )
    else:
        await api.emit_log(
            f"Re-identification complete for '{disc_label}': all {len(tracks)} tracks verified accurate (0 changes needed).",
            "ai" if use_ai else "info",
        )

    return await _finalize_reidentify(
        mode=mode,
        total_checked=len(tracks),
        changes=changes,
        ai_error=ai_error,
        progress_extra={"scope": "disc", "job_id": eff_job_id, "disc_label": disc_label},
        summary_extra={"error": ai_error, "disc_label": disc_label},
    )


async def reidentify_all_staged_tracks(
    use_ai: bool = False,
    only_unmatched: Optional[bool] = None,
) -> dict:
    api = _api()
    mode = "ai" if use_ai else "deterministic"
    tracks = await api.job_store.get_staged_tracks()
    if not tracks:
        await api.emit_log("No tracks in staging queue to re-identify.", "info")
        return await _finalize_reidentify(
            mode=mode,
            total_checked=0,
            changes=[],
            broadcast_staging=False,
        )

    if use_ai:
        await api.emit_log(f"Starting on-demand Gemini AI batch matching for {len(tracks)} staged tracks...", "ai")
    else:
        await api.emit_log(f"Starting deterministic catalog re-identification for {len(tracks)} staged tracks...", "info")

    changes: list[dict] = []
    by_job: dict[str, list[dict]] = {}
    for t in tracks:
        by_job.setdefault(t["job_id"], []).append(t)

    # Fetch all active tracks for each job (excluding split/archived/superseded/exported/rejected and split marathon parents)
    all_eval_tracks = []
    for jid, job_staged in list(by_job.items()):
        disc_label = job_staged[0].get("disc_label") or "Unknown"
        job_all = await api.job_store.get_tracks_for_job(jid)
        source_tracks = job_all if job_all else job_staged
        for tr in source_tracks:
            tr["disc_label"] = tr.get("disc_label") or disc_label if not job_all else disc_label
        active_tracks = _exclude_split_parent_tracks(source_tracks)
        if active_tracks:
            by_job[jid] = active_tracks
            all_eval_tracks.extend(active_tracks)
        else:
            del by_job[jid]
    tracks = all_eval_tracks

    # 1. Partition discs: BoxSet-profiled discs vs remaining discs
    boxset_matches_all = {}
    remaining_by_job = {}

    for jid, job_tracks in by_job.items():
        disc_label = job_tracks[0].get("disc_label") or "Unknown"
        show_hint, season_hint, disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
        b_matches = None
        if getattr(api.metadata_fetcher, "boxset_registry", None):
            saved_fp = api.drive_manager.get_fingerprint_for_job(jid)
            b_matches = api.metadata_fetcher.boxset_registry.map_tracks(
                show_hint=show_hint,
                raw_label=disc_label,
                season=season_hint,
                disc_number=disc_num,
                tracks=_prepare_boxset_reidentify_tracks(job_tracks),
                disc_fingerprint=saved_fp,
            )
        if b_matches:
            await api.emit_log(
                f"Using verified Box Set Profile for '{disc_label}' ({len(b_matches)} tracks, 100% confidence, physical DVD order)...",
                "info",
            )
            for m in b_matches:
                boxset_matches_all[m["track_id"]] = (m, disc_label)
        else:
            remaining_by_job[jid] = job_tracks

    # 2. Apply BoxSet matches immediately
    rem_eval_tracks_by_job = {}
    for jid, jt in remaining_by_job.items():
        candidates_jt = [t for t in jt if not _is_skipped_playall_or_unlinked_dup(t)]
        if use_ai:
            d_label = jt[0].get("disc_label") or "Unknown"
            s_hint, sea_hint, _ = api.metadata_fetcher.clean_disc_title(d_label)
            eval_subset, _, _ = _select_disc_ai_eval_tracks(
                candidates_jt, s_hint, sea_hint, only_unmatched=only_unmatched
            )
            rem_eval_tracks_by_job[jid] = eval_subset
        else:
            rem_eval_tracks_by_job[jid] = candidates_jt
    total_tracks_goal = (
        sum(len(v) for v in rem_eval_tracks_by_job.values()) + len(boxset_matches_all)
        if use_ai
        else len(tracks)
    )
    completed_tracks_count = len(boxset_matches_all)
    await _emit_reidentify_progress({
        "is_active": True,
        "scope": "all",
        "mode": mode,
        "job_id": None,
        "disc_label": None,
        "current": completed_tracks_count,
        "total": max(total_tracks_goal, 1),
        "percentage": round((completed_tracks_count / max(total_tracks_goal, 1)) * 100, 1) if boxset_matches_all else 5.0,
        "current_disc_label": "Box Set Profile Matching" if boxset_matches_all else "Starting...",
        "is_complete": False,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })

    for tid, (cm, disc_label) in boxset_matches_all.items():
        t = next((x for x in tracks if x["id"] == tid), None)
        if not t:
            continue
        await _ensure_track_thumbnail(t)
        await _apply_catalog_match(t, cm, disc_label, changes, preserve_active_status=False)

    # 3. Handle remaining non-boxset discs
    ai_error = None
    if remaining_by_job:
        if use_ai:
            if not api.settings.gemini_api_key:
                ai_error = "Gemini API key is not configured"
                await api.emit_log("Gemini API key is not configured; cannot perform on-demand AI matching.", "warning")
            else:
                total_rem_tracks = sum(len(v) for v in rem_eval_tracks_by_job.values())
                if total_rem_tracks == 0 and only_unmatched is True:
                    await api.emit_log(
                        "All staged tracks have already been AI matched (0 new tracks to analyze).",
                        "ai",
                    )
                else:
                    await api.emit_log(
                        f"Querying Gemini AI per track (up to 5 frames + dialogue) for {total_rem_tracks} tracks across {len([v for v in rem_eval_tracks_by_job.values() if v])} disc(s)...",
                        "ai",
                    )

                    for _disc_idx, (jid, job_tracks) in enumerate(remaining_by_job.items()):
                        disc_label = job_tracks[0].get("disc_label") or "Unknown"
                        show_hint, season_hint, _disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
                        ai_season_hint = season_hint if _has_explicit_season_in_label(disc_label) else None
                        show_hint, canonical_eps = await _resolve_canonical_episodes_for_disc(show_hint, job_tracks)
                        canonical_eps = _filter_catalog_for_season_override(canonical_eps, ai_season_hint)
                        all_disc_candidates = [t for t in job_tracks if not _is_skipped_playall_or_unlinked_dup(t)]
                        ai_eval_tracks, initial_claimed, eff_show_hint = _select_disc_ai_eval_tracks(
                            all_disc_candidates,
                            show_hint,
                            ai_season_hint,
                            canonical_eps=canonical_eps,
                            only_unmatched=only_unmatched,
                        )
                        if only_unmatched is True and not ai_eval_tracks:
                            await api.emit_log(
                                f"Skipping '{disc_label}' (all tracks already AI matched).",
                                "ai",
                            )
                            continue
                        disc_start_count = completed_tracks_count
                        await _emit_reidentify_progress({
                            "is_active": True,
                            "scope": "all",
                            "mode": "ai",
                            "job_id": None,
                            "disc_label": None,
                            "current": completed_tracks_count,
                            "total": max(total_tracks_goal, 1),
                            "percentage": max(5.0, round((completed_tracks_count / max(total_tracks_goal, 1)) * 100, 1)),
                            "current_disc_label": disc_label,
                            "is_complete": False,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        })
                        batch_inputs = await _prepare_ai_batch_inputs(ai_eval_tracks)

                        async def _on_all_track_progress(_done_idx: int, _disc_total: int, _res_item):
                            nonlocal completed_tracks_count
                            completed_tracks_count += 1
                            await _emit_reidentify_progress({
                                "is_active": True,
                                "scope": "all",
                                "mode": "ai",
                                "job_id": None,
                                "disc_label": None,
                                "current": completed_tracks_count,
                                "total": max(total_tracks_goal, 1),
                                "percentage": round((completed_tracks_count / max(total_tracks_goal, 1)) * 100, 1),
                                "current_disc_label": disc_label,
                                "is_complete": False,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            })

                        try:
                            show_names = [eff_show_hint, show_hint] + [
                                str(t.get("canonical_show") or "") for t in job_tracks if t.get("canonical_show")
                            ]
                            owned_eps, library_summary = await _load_owned_library_context(
                                show_names,
                                canonical_eps,
                                exclude_job_id=jid,
                            )
                            match_kwargs = dict(
                                show_hint=eff_show_hint,
                                season_hint=ai_season_hint,
                                tracks=batch_inputs,
                                canonical_episodes=canonical_eps,
                                progress_callback=_on_all_track_progress,
                            )
                            if initial_claimed:
                                match_kwargs["initial_claimed_episodes"] = initial_claimed
                            if library_summary and _callable_accepts_kwarg(api.gemini_matcher.match_tracks_batch, "already_in_library"):
                                match_kwargs["already_in_library"] = library_summary
                            if not canonical_eps and _callable_accepts_kwarg(api.gemini_matcher.match_tracks_batch, "catalog_resolver"):
                                match_kwargs["catalog_resolver"] = _make_dynamic_catalog_resolver(canonical_eps)
                            model_name = getattr(api.gemini_matcher, "model_name", None) or getattr(api.settings, "gemini_model", "gemini")
                            await api.emit_log(
                                f"AI batch match ({model_name}): analyzing {len(batch_inputs)} track(s) for '{disc_label}'...",
                                "ai",
                            )
                            ai_results = await api.gemini_matcher.match_tracks_batch(**match_kwargs)
                            ai_results, effective_season_hint = await _run_disc_season_coherence_pass(
                                disc_label=disc_label,
                                show_hint=eff_show_hint,
                                ai_eval_tracks=ai_eval_tracks,
                                batch_inputs=batch_inputs,
                                ai_results=ai_results,
                                canonical_eps=canonical_eps,
                                owned_eps=owned_eps,
                                library_summary=library_summary,
                                season_hint=ai_season_hint,
                            )
                            ai_results = await _run_disc_collision_reconciliation_pass(
                                disc_label=disc_label,
                                show_hint=eff_show_hint,
                                ai_eval_tracks=ai_eval_tracks,
                                batch_inputs=batch_inputs,
                                ai_results=ai_results,
                                canonical_eps=canonical_eps,
                                library_summary=library_summary,
                                season_hint=effective_season_hint,
                                owned_eps=owned_eps,
                            )
                            forced_s = effective_season_hint if effective_season_hint != ai_season_hint else None
                            await _apply_validated_ai_results(
                                ai_eval_tracks,
                                ai_results,
                                effective_season_hint,
                                changes,
                                canonical_episodes=_filter_catalog_for_season_override(canonical_eps, forced_s),
                                fallback_first_track=False,
                                disc_label_override=None,
                                log_verb="Gemini matched Track",
                                forced_season=forced_s,
                            )
                        except Exception as e:
                            logger.warning(
                                "Gemini batch re-identification failed for %s: %s",
                                disc_label, str(e) or type(e).__name__,
                            )
                            ai_error = str(e) or type(e).__name__
                            await api.emit_log(
                                f"Gemini batch matching failed for {disc_label}: {ai_error}. Existing assignments preserved.",
                                "warning",
                            )
                        disc_end_target = disc_start_count + len(ai_eval_tracks)
                        if completed_tracks_count < disc_end_target:
                            completed_tracks_count = disc_end_target
                        await _emit_reidentify_progress({
                            "is_active": True,
                            "scope": "all",
                            "mode": "ai",
                            "job_id": None,
                            "disc_label": None,
                            "current": completed_tracks_count,
                            "total": max(total_tracks_goal, 1),
                            "percentage": round((completed_tracks_count / max(total_tracks_goal, 1)) * 100, 1),
                        })
        else:
            # Deterministic TVMaze catalog matching across remaining non-boxset staged discs (0 API calls, free local)
            for _jid, job_tracks in remaining_by_job.items():
                disc_label = job_tracks[0].get("disc_label") or "Unknown"
                show_hint, season_hint, disc_num = api.metadata_fetcher.clean_disc_title(disc_label)
                show_hint, canonical_eps = await _resolve_canonical_episodes_for_disc(show_hint, job_tracks)

                non_playall_job_tracks = [
                    t for t in job_tracks
                    if not _is_skipped_playall_or_unlinked_dup(t)
                ]
                cat_matches = api.metadata_fetcher.map_disc_tracks_deterministically(
                    show_hint, season_hint or 1, disc_num, non_playall_job_tracks, canonical_eps, raw_label=disc_label
                )
                cat_map = {m["track_id"]: m for m in cat_matches}

                for t in job_tracks:
                    if _is_skipped_playall_or_unlinked_dup(t):
                        continue
                    await _ensure_track_thumbnail(t)
                    cm = cat_map.get(t["id"])
                    if cm and cm.get("confidence", 0) >= 0.90:
                        await _apply_catalog_match(t, cm, disc_label, changes, preserve_active_status=True)

    if ai_error:
        await api.emit_log(
            f"Re-identification halted due to AI error. Preserved all {len(tracks)} existing track assignments.",
            "warning",
        )
    elif changes:
        await api.emit_log(
            f"Re-identification complete: {len(changes)} track(s) updated across {len(tracks)} staged tracks.",
            "ai" if use_ai else "info",
        )
    else:
        await api.emit_log(
            f"Re-identification complete: all {len(tracks)} staged tracks verified accurate (0 changes needed).",
            "ai" if use_ai else "info",
        )

    return await _finalize_reidentify(
        mode=mode,
        total_checked=len(tracks),
        changes=changes,
        ai_error=ai_error,
        progress_extra={"scope": "all", "job_id": None, "disc_label": None},
        summary_extra={"error": ai_error},
    )


async def revert_tracks_to_ai_match(
    track_id: Optional[str] = None,
    job_id: Optional[str] = None,
    disc_label: Optional[str] = None,
) -> dict:
    """Restores tracks overwritten by Catalog Match or manual edits back to their saved Gemini AI match."""
    api = _api()
    base_select = """
        SELECT t.*, j.disc_label, j.disc_type
        FROM tracks t
        JOIN jobs j ON t.job_id = j.id
        WHERE t.ai_match_snapshot IS NOT NULL
          AND t.ai_match_snapshot != ''
    """
    params: tuple[Any, ...] = ()
    if track_id:
        query = base_select + " AND t.id = ? AND t.status IN ('identified', 'staged', 'ignored')"
        params = (track_id,)
    elif job_id:
        query = base_select + " AND t.job_id = ? AND t.status IN ('identified', 'staged', 'ignored')"
        params = (job_id,)
    elif disc_label:
        query = base_select + " AND j.disc_label = ? AND t.status IN ('identified', 'staged', 'ignored')"
        params = (disc_label,)
    else:
        query = (
            base_select
            + """ AND (
                t.status IN ('identified', 'staged')
                OR (
                    t.status = 'ignored'
                    AND t.job_id IN (
                        SELECT DISTINCT job_id FROM tracks WHERE status IN ('identified', 'staged')
                    )
                )
            )"""
        )
    query += " ORDER BY t.track_index ASC"

    async with api.job_store.get_connection() as db:
        async with db.execute(query, params) as cur:
            candidates = [dict(r) for r in await cur.fetchall()]

    changes: list[dict] = []
    reverted_count = 0
    for t in candidates:
        snap = parse_ai_match_snapshot(t.get("ai_match_snapshot"))
        if snap is None or not track_differs_from_ai_snapshot(t):
            continue

        tid = t["id"]
        target_status = snap.get("status") or "staged"
        old_data = _snapshot_track(t, include_media=True)
        new_data = {
            "show": snap.get("canonical_show"),
            "season": snap.get("canonical_season"),
            "episode": snap.get("canonical_episode"),
            "title": snap.get("canonical_title"),
            "second_episode": snap.get("second_episode"),
            "second_title": snap.get("second_title"),
            "media_type": (snap.get("media_type") or "tv").lower(),
            "year": snap.get("year"),
            "status": target_status,
            "confidence": float(snap.get("confidence") or 0.0),
            "reasoning": snap.get("reasoning") or "",
        }
        changed_fields = compute_track_changes(old_data, new_data)
        if changed_fields:
            changes.append(
                _build_change_entry(t, tid, t.get("disc_label") or "Unknown", old_data, new_data, changed_fields)
            )

        await api.job_store.update_track(
            tid,
            canonical_show=new_data["show"],
            canonical_season=new_data["season"],
            canonical_episode=new_data["episode"],
            canonical_title=new_data["title"],
            second_episode=new_data["second_episode"],
            second_title=new_data["second_title"],
            media_type=new_data["media_type"],
            year=new_data["year"],
            confidence=new_data["confidence"],
            reasoning=new_data["reasoning"],
            status=target_status,
            ai_matched=1,
        )
        reverted_count += 1

    staged = await api.job_store.get_staged_tracks()
    await api.broadcast_ws("staging_update", [TrackResponse(**tr).model_dump() for tr in staged])

    if reverted_count > 0:
        await api.emit_log(
            f"Reverted {reverted_count} track(s) back to their saved Gemini AI match.",
            "ai",
        )

    return {
        "status": "reverted",
        "mode": "revert_ai",
        "reverted_count": reverted_count,
        "total_checked": len(candidates),
        "changes": changes,
    }
