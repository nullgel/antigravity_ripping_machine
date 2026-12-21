import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from backend.intelligence.library_scanner import norm_series_key

logger = logging.getLogger("agrm.disc_release_lookup")

DISC_RELEASE_TTL_SECONDS = 30 * 24 * 3600  # 30 days

_HOME_MEDIA_HEADING_RE = re.compile(
    r"home\s+media|home\s+video|dvd|blu-?ray|physical\s+release|video\s+release",
    re.IGNORECASE,
)
_TEMPLATE_LINK_RE = re.compile(
    r"\{\{\s*(?:Main|See also|Further)\s*\|\s*([^}]+)\}\}",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^(={2,4})\s*(.*?)\s*\1\s*$", re.MULTILINE)
_HOME_LINK_KEYWORD_RE = re.compile(r"home\s+(?:video|media)|dvd|blu-?ray", re.IGNORECASE)


def disc_release_state_key(show_title: str) -> str:
    return f"disc_release:{norm_series_key(show_title)}"


def _normalize_int_list(raw: Any) -> list[int]:
    if not raw or not isinstance(raw, (list, tuple, set)):
        return []
    out: set[int] = set()
    for val in raw:
        try:
            num = int(val)
        except (TypeError, ValueError):
            continue
        if num >= 1:
            out.add(num)
    return sorted(out)


def _normalize_record(show_title: str, record: Optional[dict]) -> dict:
    src = dict(record) if isinstance(record, dict) else {}
    return {
        "show_title": str(src.get("show_title") or show_title).strip(),
        "year": src.get("year"),
        "auto_unreleased_seasons": _normalize_int_list(src.get("auto_unreleased_seasons")),
        "auto_released_seasons": _normalize_int_list(src.get("auto_released_seasons")),
        "auto_notes": str(src.get("auto_notes") or "").strip(),
        "auto_source": str(src.get("auto_source") or "").strip(),
        "auto_confidence": (
            float(src["auto_confidence"])
            if src.get("auto_confidence") is not None
            else None
        ),
        "auto_checked_at": src.get("auto_checked_at") or None,
        "wiki_pages": [str(p) for p in (src.get("wiki_pages") or []) if p],
        "manual_excluded_seasons": _normalize_int_list(src.get("manual_excluded_seasons")),
        "manual_included_seasons": _normalize_int_list(src.get("manual_included_seasons")),
    }


async def load_disc_release_record(job_store: Any, show_title: str) -> Optional[dict]:
    """Loads persisted disc-release availability data for a show from system_state."""
    key = disc_release_state_key(show_title)
    if not key or key.endswith(":"):
        return None
    raw = await job_store.get_system_state(key)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        logger.warning("Corrupt disc_release JSON for key=%s; ignoring", key)
        return None
    if not isinstance(parsed, dict):
        return None
    return _normalize_record(show_title, parsed)


async def save_disc_release_record(job_store: Any, show_title: str, record: dict) -> dict:
    """Normalizes and persists disc-release availability data for a show in system_state."""
    normalized = _normalize_record(show_title, record)
    key = disc_release_state_key(show_title)
    await job_store.set_system_state(key, json.dumps(normalized))
    return normalized


def is_disc_release_record_fresh(
    record: Optional[dict],
    ttl_seconds: int = DISC_RELEASE_TTL_SECONDS,
) -> bool:
    """Returns True if the auto-lookup timestamp is present and within ttl_seconds."""
    if not isinstance(record, dict):
        return False
    checked_at = record.get("auto_checked_at")
    if not checked_at or not isinstance(checked_at, str):
        return False
    try:
        ts = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        return age < ttl_seconds
    except ValueError:
        return False


def compute_effective_unreleased_seasons(
    record: Optional[dict],
    all_seasons: list[int],
    covered_seasons: set[int],
) -> set[int]:
    """
    Computes the effective set of seasons excluded as not released on physical disc.
    Auto-detected exclusions never hide seasons the user already owns or has staged,
    while explicit manual overrides always win.
    """
    valid = set(all_seasons)
    if not record or not valid:
        return set()
    auto_unreleased = set(_normalize_int_list(record.get("auto_unreleased_seasons")))
    manual_excluded = set(_normalize_int_list(record.get("manual_excluded_seasons")))
    manual_included = set(_normalize_int_list(record.get("manual_included_seasons")))
    return (((auto_unreleased - set(covered_seasons)) | manual_excluded) - manual_included) & valid


def apply_manual_override(
    existing: Optional[dict],
    show_title: str,
    season: Optional[int] = None,
    on_disc: Optional[bool] = None,
    reset: bool = False,
) -> dict:
    """Applies a manual per-season override (or resets all overrides) while preserving auto_* fields."""
    rec = _normalize_record(show_title, existing)
    if reset:
        rec["manual_excluded_seasons"] = []
        rec["manual_included_seasons"] = []
        return rec

    if season is None or int(season) < 1 or on_disc is None:
        raise ValueError("Both season (>= 1) and on_disc (bool) are required unless reset=True.")

    s_num = int(season)
    excluded = set(rec["manual_excluded_seasons"])
    included = set(rec["manual_included_seasons"])
    if on_disc:
        included.add(s_num)
        excluded.discard(s_num)
    else:
        excluded.add(s_num)
        included.discard(s_num)
    rec["manual_excluded_seasons"] = sorted(excluded)
    rec["manual_included_seasons"] = sorted(included)
    return rec


def merge_auto_lookup_result(existing: Optional[dict], show_title: str, auto_result: dict) -> dict:
    """Merges freshly fetched auto_* disc-release metadata while preserving manual overrides."""
    rec = _normalize_record(show_title, existing)
    for field in (
        "year",
        "auto_unreleased_seasons",
        "auto_released_seasons",
        "auto_notes",
        "auto_source",
        "auto_confidence",
        "auto_checked_at",
        "wiki_pages",
    ):
        if field in auto_result and auto_result[field] is not None:
            rec[field] = auto_result[field]
    return _normalize_record(show_title, rec)


def _strip_wiki_noise(text: str) -> str:
    cleaned = re.sub(r"<!--.*?-->", "", text or "", flags=re.DOTALL)
    cleaned = re.sub(r"<ref\b[^>]*/>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<ref\b[^>]*>.*?</ref>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_followup_titles(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _TEMPLATE_LINK_RE.finditer(text or ""):
        raw_args = match.group(1)
        for part in raw_args.split("|"):
            title = part.strip()
            if not title or "=" in title:
                continue
            if _HOME_LINK_KEYWORD_RE.search(title) and title not in seen:
                seen.add(title)
                found.append(title)
    return found


def _extract_home_media_excerpts(wikitext: str, page_title: str) -> tuple[str, list[str]]:
    """Extracts Home Media / Home Video sections and linked release subpages from wikitext."""
    if not wikitext:
        return "", []
    cleaned = _strip_wiki_noise(wikitext)
    page_l = (page_title or "").lower()
    if "home video" in page_l or "home media" in page_l:
        followups = _extract_followup_titles(cleaned)
        return cleaned[:10000], followups

    matches = list(_HEADING_RE.finditer(cleaned))
    if not matches:
        return "", _extract_followup_titles(cleaned)

    excerpts: list[str] = []
    followups: list[str] = _extract_followup_titles(cleaned)
    seen_followups = set(followups)

    idx = 0
    while idx < len(matches):
        m = matches[idx]
        level = len(m.group(1))
        heading = m.group(2).strip()
        if _HOME_MEDIA_HEADING_RE.search(heading):
            sec_start = m.start()
            sec_end = len(cleaned)
            j = idx + 1
            while j < len(matches):
                if len(matches[j].group(1)) <= level:
                    sec_end = matches[j].start()
                    break
                j += 1
            section_text = cleaned[sec_start:sec_end].strip()
            excerpts.append(section_text)
            for link in _extract_followup_titles(section_text):
                if link not in seen_followups:
                    seen_followups.add(link)
                    followups.append(link)
            idx = j
        else:
            idx += 1

    combined = "\n\n".join(excerpts)[:10000]
    return combined, followups


async def fetch_wikipedia_home_media_context(
    metadata_fetcher: Any,
    show_title: str,
) -> tuple[str, list[str]]:
    """Fetches Wikipedia Home Media / Home Video excerpts for a TV series."""
    if not metadata_fetcher or not hasattr(metadata_fetcher, "_fetch_wikipedia_wikitexts"):
        return "", []
    title = (show_title or "").strip()
    if not title:
        return "", []

    candidates = [
        f"List of {title} home video releases",
        f"{title} home media",
        f"{title} (TV series)",
        title,
        f"List of {title} episodes",
    ]
    fetched = await metadata_fetcher._fetch_wikipedia_wikitexts(candidates)
    if not isinstance(fetched, dict) or not fetched:
        return "", []

    fetched_titles: list[str] = []
    primary_excerpts: list[str] = []
    extra_followups: list[str] = []
    already_seen = {t.lower() for t in fetched.keys() if t}

    for p_title, wikitext in fetched.items():
        if p_title:
            fetched_titles.append(p_title)
        excerpt, followups = _extract_home_media_excerpts(wikitext, p_title)
        if excerpt:
            primary_excerpts.append(f"=== Wikipedia: {p_title} ===\n{excerpt}")
        for f_title in followups:
            if f_title.lower() not in already_seen and f_title not in extra_followups:
                extra_followups.append(f_title)

    followup_excerpts: list[str] = []
    if extra_followups:
        to_fetch = extra_followups[:3]
        sub_fetched = await metadata_fetcher._fetch_wikipedia_wikitexts(to_fetch)
        if isinstance(sub_fetched, dict):
            for p_title, wikitext in sub_fetched.items():
                if p_title and p_title not in fetched_titles:
                    fetched_titles.append(p_title)
                excerpt, _ = _extract_home_media_excerpts(wikitext, p_title)
                if excerpt:
                    followup_excerpts.append(f"=== Wikipedia: {p_title} ===\n{excerpt}")

    all_excerpts = followup_excerpts + primary_excerpts
    combined_text = "\n\n".join(all_excerpts)[:14000]
    return combined_text, fetched_titles


def _strip_json_fences(raw_text: str) -> str:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


async def lookup_disc_release_availability(
    metadata_fetcher: Any,
    gemini_matcher: Any,
    show_title: str,
    year: Optional[int],
    season_numbers: list[int],
) -> Optional[dict]:
    """
    Uses Wikipedia Home Media excerpts + Gemini to determine which seasons of a TV show
    have never been officially released as physical optical disc sets (DVD/Blu-ray/4K).
    """
    clean_seasons = sorted({int(s) for s in (season_numbers or []) if s is not None and int(s) >= 1})
    if not clean_seasons or not gemini_matcher:
        return None
    has_modern = getattr(gemini_matcher, "client", None) is not None
    has_legacy = hasattr(gemini_matcher, "legacy_model") and gemini_matcher.legacy_model is not None
    if not (has_modern or has_legacy):
        return None

    wiki_text = ""
    wiki_pages: list[str] = []
    try:
        wiki_text, wiki_pages = await fetch_wikipedia_home_media_context(metadata_fetcher, show_title)
    except Exception as wiki_err:
        logger.warning("Wikipedia home media fetch failed for '%s': %s", show_title, wiki_err)

    year_label = f" ({year})" if year else ""
    seasons_str = ", ".join(str(s) for s in clean_seasons)
    wiki_block = (
        f"Wikipedia Home Media Excerpts:\n{wiki_text}\n"
        if wiki_text
        else "Wikipedia Home Media Excerpts: (none found — use reliable knowledge cautiously)\n"
    )
    prompt = f"""Determine which seasons of the TV series "{show_title}"{year_label} have officially been released on physical optical disc (DVD, Blu-ray, or 4K UHD) as complete season or volume sets vs. which have NEVER been released on disc.

Catalog seasons to evaluate: [{seasons_str}]

Rules:
- Mark a season in "unreleased_seasons" ONLY if it has NEVER been officially released on DVD, Blu-ray, or 4K UHD in ANY region (Region 1/2/4/etc.).
- If a season was only released internationally (e.g., Region 4 Australia DVD only), keep it in "released_seasons" and mention that briefly in "notes".
- Streaming-only or digital-only seasons belong in "unreleased_seasons".
- Be conservative: if you are unsure whether a season had a physical release, leave it out of "unreleased_seasons" and lower "confidence".
- Only include season numbers from [{seasons_str}].

{wiki_block}
Return strict JSON only:
{{
  "released_seasons": [<int>],
  "unreleased_seasons": [<int>],
  "confidence": <float 0.0 to 1.0>,
  "notes": "<one concise sentence explaining physical disc availability>"
}}"""

    try:
        if has_modern:
            res = await asyncio.wait_for(
                asyncio.to_thread(
                    gemini_matcher.client.models.generate_content,
                    model=gemini_matcher.model_name,
                    contents=[prompt],
                    config={
                        "response_mime_type": "application/json",
                        "thinking_config": {"thinking_budget": 1024},
                    },
                ),
                timeout=25.0,
            )
        else:
            res = await asyncio.wait_for(
                asyncio.to_thread(gemini_matcher.legacy_model.generate_content, [prompt]),
                timeout=25.0,
            )
    except Exception as ai_err:
        logger.warning("Gemini disc-release lookup failed for '%s': %s", show_title, ai_err)
        return None

    raw_text = (getattr(res, "text", None) or "").strip()
    if not raw_text:
        return None

    strip_fn = getattr(gemini_matcher, "_strip_markdown_json_fences", _strip_json_fences)
    try:
        parsed = json.loads(strip_fn(raw_text))
    except Exception as parse_err:
        logger.warning("Failed to parse Gemini disc-release JSON for '%s': %s", show_title, parse_err)
        return None

    if isinstance(parsed, list):
        parsed = parsed[0] if parsed else {}
    if not isinstance(parsed, dict):
        return None

    valid_set = set(clean_seasons)
    released = sorted(set(_normalize_int_list(parsed.get("released_seasons"))) & valid_set)
    unreleased = sorted((set(_normalize_int_list(parsed.get("unreleased_seasons"))) & valid_set) - set(released))
    try:
        confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.0) or 0.0)))
    except (TypeError, ValueError):
        confidence = 0.0
    notes = str(parsed.get("notes") or "").strip()

    has_wiki = bool(wiki_text)
    source = "wikipedia+gemini" if has_wiki else "gemini"
    min_confidence = 0.80 if has_wiki else 0.90
    if confidence < min_confidence:
        logger.info(
            "Disc-release lookup for '%s' below confidence threshold (%.2f < %.2f, source=%s); keeping all seasons active",
            show_title,
            confidence,
            min_confidence,
            source,
        )
        unreleased = []

    return {
        "show_title": show_title,
        "year": year,
        "auto_unreleased_seasons": unreleased,
        "auto_released_seasons": released,
        "auto_notes": notes,
        "auto_source": source,
        "auto_confidence": confidence,
        "auto_checked_at": datetime.now(timezone.utc).isoformat(),
        "wiki_pages": wiki_pages,
    }
