import json
from datetime import datetime, timezone
from typing import Any, Optional


def build_ai_match_snapshot(
    *,
    canonical_show: Optional[str],
    canonical_season: Optional[int],
    canonical_episode: Optional[int],
    canonical_title: Optional[str],
    second_episode: Optional[int] = None,
    second_title: Optional[str] = None,
    media_type: Optional[str] = "tv",
    year: Optional[int] = None,
    confidence: Optional[float] = 0.0,
    reasoning: Optional[str] = None,
    status: str = "staged",
    matched_at: Optional[str] = None,
) -> str:
    """Serializes a Gemini AI track assignment into a compact JSON snapshot."""
    payload = {
        "canonical_show": canonical_show,
        "canonical_season": canonical_season,
        "canonical_episode": canonical_episode,
        "canonical_title": canonical_title,
        "second_episode": second_episode,
        "second_title": second_title,
        "media_type": (media_type or "tv").lower(),
        "year": year,
        "confidence": float(confidence) if confidence is not None else 0.0,
        "reasoning": reasoning,
        "status": status or "staged",
        "matched_at": matched_at or datetime.now(timezone.utc).isoformat(),
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def parse_ai_match_snapshot(raw: Any) -> Optional[dict]:
    """Safely parses a stored AI match snapshot JSON string or dict."""
    if not raw:
        return None
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return None
    else:
        return None

    if not isinstance(data, dict) or "canonical_title" not in data:
        return None
    return data


def track_differs_from_ai_snapshot(track: dict) -> bool:
    """Returns True when a track has a saved AI snapshot that differs from current fields."""
    snap = parse_ai_match_snapshot(track.get("ai_match_snapshot"))
    if snap is None:
        return False
    if not bool(track.get("ai_matched")):
        return True

    current_media = (track.get("media_type") or "tv").lower()
    snap_media = (snap.get("media_type") or "tv").lower()
    current_tuple = (
        track.get("canonical_show"),
        track.get("canonical_season"),
        track.get("canonical_episode"),
        track.get("canonical_title"),
        track.get("second_episode"),
        track.get("second_title"),
        current_media,
        track.get("year"),
        track.get("status"),
    )
    snap_tuple = (
        snap.get("canonical_show"),
        snap.get("canonical_season"),
        snap.get("canonical_episode"),
        snap.get("canonical_title"),
        snap.get("second_episode"),
        snap.get("second_title"),
        snap_media,
        snap.get("year"),
        snap.get("status"),
    )
    return current_tuple != snap_tuple


def format_ai_snapshot_summary(snap: Optional[dict]) -> Optional[str]:
    """Returns a concise human-readable summary of a saved AI snapshot for UI tooltips."""
    if not snap:
        return None
    media_type = (snap.get("media_type") or "tv").lower()
    show = (snap.get("canonical_show") or "").strip()
    title = (snap.get("canonical_title") or "").strip()
    year = snap.get("year")

    if media_type == "movie":
        year_str = f" ({year})" if year else ""
        base = f"{show or 'Movie'}{year_str}"
        if title and title.lower() not in {(show or "").lower(), "movie"}:
            return f"{base} — {title}"
        return base

    ep = snap.get("canonical_episode")
    if ep is None:
        return f"Extra — {title or 'Special Feature'}"

    season = snap.get("canonical_season") or 1
    second_ep = snap.get("second_episode")
    ep_tag = f"S{int(season):02d}E{int(ep):02d}"
    if second_ep is not None:
        ep_tag += f"-E{int(second_ep):02d}"
    return f"{ep_tag} — {title}" if title else ep_tag
