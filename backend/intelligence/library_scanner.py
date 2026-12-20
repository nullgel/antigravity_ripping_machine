import logging
import os
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger("agrm.library_scanner")

_SERIES_YEAR_RE = re.compile(r'\s*\(\d{4}\)\s*$')
_LIB_EP_RE = re.compile(r'[Ss](\d{1,2})[Ee](\d{1,3})(?:[-Ee]+(\d{1,3}))?')


def norm_series_key(name: str) -> str:
    """Normalizes a series title for matching across staging, DB exports, and Plex folders."""
    cleaned = _SERIES_YEAR_RE.sub("", (name or "").strip()).lower()
    if cleaned.startswith("the "):
        cleaned = cleaned[4:]
    return re.sub(r'[^a-z0-9]', '', cleaned)


def scan_library_episodes_for_show(media_dir: Path, show_keys: set[str]) -> set[tuple[int, int]]:
    """Scans `<media_dir>/Television/<Show>` for existing Plex episode files as `(season, ep)`."""
    found: set[tuple[int, int]] = set()
    try:
        tv_root = Path(media_dir) / "Television"
        if not tv_root.is_dir():
            return found
        for child in tv_root.iterdir():
            if not child.is_dir() or norm_series_key(child.name) not in show_keys:
                continue
            for _root_path, _dirs, files in os.walk(child):
                for fname in files:
                    if not fname.lower().endswith((".mkv", ".mp4")):
                        continue
                    m = _LIB_EP_RE.search(fname)
                    if not m:
                        continue
                    season = int(m.group(1))
                    ep1 = int(m.group(2))
                    found.add((season, ep1))
                    if m.group(3):
                        ep2 = int(m.group(3))
                        if ep1 < ep2 and (ep2 - ep1) <= 4:
                            for e_num in range(ep1 + 1, ep2 + 1):
                                found.add((season, e_num))
    except Exception as exc:
        logger.debug("Library TV scan skipped for %s: %s", show_keys, exc)
    return found


async def get_owned_episodes_for_show(
    job_store,
    media_dir: Path,
    show_names: list[str],
    *,
    exclude_job_id: Optional[str] = None,
    include_staged: bool = True,
) -> set[tuple[int, int]]:
    """Collects exported, on-disk library, and confidently-staged `(season, episode)` pairs for a TV show."""
    match_keys = {norm_series_key(s) for s in show_names if norm_series_key(s)}
    if not match_keys:
        return set()

    owned: set[tuple[int, int]] = set()
    if job_store is not None:
        try:
            async with job_store.get_connection() as db:
                if include_staged:
                    query = """
                        SELECT canonical_show, canonical_season, canonical_episode, second_episode
                        FROM tracks
                        WHERE COALESCE(LOWER(media_type), 'tv') != 'movie'
                          AND canonical_episode IS NOT NULL
                          AND (
                              status = 'exported'
                              OR (
                                  status IN ('staged', 'identified')
                                  AND (? IS NULL OR job_id != ?)
                                  AND (COALESCE(ai_matched, 0) = 1 OR COALESCE(confidence, 0) >= 0.85)
                              )
                          )
                    """
                    params: tuple = (exclude_job_id, exclude_job_id)
                else:
                    query = """
                        SELECT canonical_show, canonical_season, canonical_episode, second_episode
                        FROM tracks
                        WHERE status = 'exported'
                          AND COALESCE(LOWER(media_type), 'tv') != 'movie'
                          AND canonical_episode IS NOT NULL
                    """
                    params = ()

                async with db.execute(query, params) as cursor:
                    rows = await cursor.fetchall()
                    for row in rows:
                        s_key = norm_series_key(row["canonical_show"] or "")
                        if s_key not in match_keys:
                            continue
                        season = row["canonical_season"] or 1
                        owned.add((season, row["canonical_episode"]))
                        if row["second_episode"] is not None:
                            owned.add((season, row["second_episode"]))
        except Exception as exc:
            logger.debug("DB exported/staged TV query skipped for %s: %s", match_keys, exc)

    if media_dir:
        owned |= scan_library_episodes_for_show(media_dir, match_keys)
    return owned


def format_library_episodes_summary(
    owned_eps: set[tuple[int, int]],
    canonical_episodes: Optional[list[dict]] = None,
) -> list[str]:
    """Formats owned `(season, episode)` pairs into compact prompt lines grouped by season."""
    if not owned_eps:
        return []

    by_season: dict[int, list[int]] = {}
    for s_num, e_num in owned_eps:
        by_season.setdefault(int(s_num), []).append(int(e_num))

    canon_counts: dict[int, int] = {}
    for ep in (canonical_episodes or []):
        s_val = ep.get("season")
        if s_val is not None:
            canon_counts[int(s_val)] = canon_counts.get(int(s_val), 0) + 1

    lines: list[str] = []
    for s_num in sorted(by_season):
        eps = sorted(set(by_season[s_num]))
        total_in_season = canon_counts.get(s_num, 0)
        if total_in_season > 0 and len(eps) >= total_in_season:
            lines.append(
                f"Season {s_num:02d} (all {total_in_season} episodes owned: "
                f"S{s_num:02d}E{eps[0]:02d}-S{s_num:02d}E{eps[-1]:02d})"
            )
        elif len(eps) > 20:
            lines.append(
                f"Season {s_num:02d} ({len(eps)} episodes owned, including "
                f"S{s_num:02d}E{eps[0]:02d}-S{s_num:02d}E{eps[-1]:02d})"
            )
        else:
            joined = ", ".join(f"S{s_num:02d}E{e_num:02d}" for e_num in eps)
            lines.append(f"Season {s_num:02d}: {joined}")
    return lines
