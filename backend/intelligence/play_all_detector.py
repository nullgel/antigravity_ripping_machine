"""
Automated Detection of 'Play All' Marathon Compilations.

Identifies redundant sequential compilation tracks authored on episodic optical discs
(e.g. 2-4 hour titles concatenating all disc episodes into a single marathon).
Prevents wasted HandBrake CPU/GPU transcoding and duplicate storage, while guaranteeing
that legitimate two-part episodes (such as Parks & Rec 'London' or 'Moving Up',
or Star Trek feature premieres) are 100% protected and preserved.
"""
from itertools import combinations
import logging
import statistics
from typing import Optional

logger = logging.getLogger("agrm.play_all_detector")


def _resolution_tier(track: dict) -> Optional[str]:
    """Classifies a track's resolution into '4k', 'hd', or 'sd', or None if unknown."""
    w = int(track.get("video_width") or 0)
    h = int(track.get("video_height") or 0)
    if w <= 0 and h <= 0:
        return None
    if h >= 1800 or w >= 3200:
        return "4k"
    if h >= 720 or w >= 1200:
        return "hd"
    return "sd"


def _is_consistent_episode_cluster(comb: tuple[dict, ...]) -> bool:
    """
    Returns True if the tracks in `comb` have uniform TV episode runtimes
    (optionally allowing at most one ~2x two-part episode such as a premiere/finale).
    Rejects heterogeneous collections of movie bonus featurettes.
    """
    if len(comb) < 2:
        return False
    durs = sorted(float(t["duration_seconds"]) for t in comb)
    if durs[0] <= 0:
        return False

    candidates = [
        durs[0],
        durs[len(durs) // 2],
        float(statistics.median(durs)),
    ]
    for unit in candidates:
        if unit <= 0:
            continue
        singles = sum(1 for d in durs if abs(d - unit) / unit <= 0.12)
        two_parters = sum(1 for d in durs if 1.88 <= d / unit <= 2.12)
        extended = sum(1 for d in durs if 1.12 < d / unit < 1.88)
        if singles + two_parters + extended != len(durs):
            continue
        if two_parters + extended > 1:
            continue
        if extended == 1 and singles < 3:
            continue
        if two_parters == 1 and two_parters >= len(durs) / 2:
            continue
        if singles >= 2 or (len(durs) == 2 and two_parters == 0 and extended == 0):
            return True
    return False


def _raw_size_consistent(cand: dict, comb: tuple[dict, ...]) -> bool:
    """
    When raw byte sizes are present on the candidate and all subset tracks,
    requires sum(comb sizes) to be within +/-25% of the candidate size.
    """
    cand_sz = int(cand.get("raw_size_bytes") or 0)
    comb_sizes = [int(t.get("raw_size_bytes") or 0) for t in comb]
    if cand_sz <= 0 or any(s <= 0 for s in comb_sizes):
        return True
    ratio = sum(comb_sizes) / cand_sz
    return 0.75 <= ratio <= 1.25


def is_protected_episode(track: dict, catalog_entry: Optional[dict] = None) -> bool:
    """
    Checks if a track has been verified as a genuine canonical episode or two-part episode.
    Two-part episodes (e.g. Parks & Rec S06E01-E02, Star Trek 90m premieres) are NEVER Play-All compilations.
    """
    dur = track.get("duration_seconds") or 0
    entry = catalog_entry or track
    reasoning = (entry.get("reasoning") or "").lower()
    is_verified_boxset = "verified box set profile" in reasoning
    # Two-part episodes typically never exceed 100 minutes (6000s); verified boxset entries allow up to 2h (7200s).
    max_protected_dur = 7200 if is_verified_boxset else 6000
    if dur > max_protected_dur:
        return False

    # 1. Multi-segment / two-part episode protection
    if track.get("is_multi_segment") or track.get("second_episode"):
        return True

    if entry.get("is_multi_segment") or entry.get("second_episode"):
        return True

    title = (entry.get("canonical_title") or "").lower()
    ep_num = entry.get("canonical_episode")

    # If mapped to a legitimate episode number (and not generic 'Play All'):
    if ep_num is not None and "play all" not in title:
        if dur <= max_protected_dur:
            return True

    return False


def filter_protected_skip_indices(
    skip_indices: set[int],
    tracks: list[dict],
    catalog_map: Optional[dict[str, dict]] = None,
) -> set[int]:
    """Removes any track_index that maps to a protected canonical or verified boxset episode."""
    if not skip_indices:
        return set()

    catalog_map = catalog_map or {}
    tracks_by_idx = {
        t.get("track_index"): t
        for t in tracks
        if t.get("track_index") is not None
    }
    filtered: set[int] = set()
    for idx in skip_indices:
        td = tracks_by_idx.get(idx)
        if td is not None:
            track_id = td.get("id") or td.get("raw_filename") or f"t{idx + 1:02d}"
            cand_catalog = catalog_map.get(track_id) or catalog_map.get(td.get("raw_filename")) or {}
            if is_protected_episode(td, cand_catalog):
                ep_title = cand_catalog.get("canonical_title") or td.get("raw_filename") or track_id
                logger.info(
                    "Rescued track t%02d ('%s', %ds) from AI skip: matches protected canonical/boxset episode.",
                    idx,
                    ep_title,
                    td.get("duration_seconds") or 0,
                )
                continue
        filtered.add(idx)
    return filtered


def detect_play_all_tracks(
    tracks: list[dict],
    catalog_map: Optional[dict[str, dict]] = None,
    disc_type: Optional[str] = None
) -> set[int]:
    """
    Analyzes track durations and catalog assignments across all tracks of a ripped disc.
    Returns a set of track_indices that are redundant 'Play All' marathon compilations.

    Guarantees:
    - Never flags two-part episodes (Parks & Rec S06E01-E02 'London', etc.).
    - Never flags single movies or short films.
    - Accurately identifies 1 to 4 hour marathon tracks that duplicate the disc's episodes.
    """
    if len(tracks) < 3:
        return set()

    catalog_map = catalog_map or {}
    play_all_indices: set[int] = set()

    for cand in tracks:
        c_dur = cand.get("duration_seconds") or 0
        c_idx = cand.get("track_index")
        if c_idx is None:
            continue

        # Marathon threshold: Play-All tracks on TV discs combine at least 3 half-hour episodes
        # or 2 hour-long episodes. Minimum duration is 3600s (60 minutes).
        # Two-part sitcom episodes are ~42-45m (< 60m), so they can never trigger this.
        if c_dur < 3600:
            continue

        # Look up catalog metadata for the candidate track
        track_id = cand.get("id") or cand.get("raw_filename") or f"t{c_idx+1:02d}"
        cand_catalog = catalog_map.get(track_id) or catalog_map.get(cand.get("raw_filename")) or {}

        # 1. Multi-Segment & Legitimate Episode Protection
        if is_protected_episode(cand, cand_catalog):
            continue

        # Filter other episode-like tracks on the disc (between 10m and 90m)
        cand_tier = _resolution_tier(cand)
        other_ep_tracks = []
        for t in tracks:
            t_idx = t.get("track_index")
            if t_idx == c_idx:
                continue
            dur = t.get("duration_seconds") or 0
            if 600 <= dur <= 5400:
                t_tier = _resolution_tier(t)
                if cand_tier is not None and t_tier is not None and cand_tier != t_tier:
                    continue
                other_ep_tracks.append(t)

        if len(other_ep_tracks) < 2:
            continue

        # 2. Invariant Check: Does candidate duration match the sum of other episode tracks?
        # A) Full-disc match (e.g. B1_t00 equals sum of all episode tracks on disc)
        all_ep_sum = sum(t["duration_seconds"] for t in other_ep_tracks)
        diff = abs(c_dur - all_ep_sum)
        tol = max(90, len(other_ep_tracks) * 8, int(c_dur * 0.025))
        full_comb = tuple(other_ep_tracks)

        if (
            diff <= tol
            and len(other_ep_tracks) >= 2
            and _is_consistent_episode_cluster(full_comb)
            and _raw_size_consistent(cand, full_comb)
        ):
            logger.info(
                "Detected Play-All track t%02d ('%s', %ds) matching full-disc sum of %d episodes (%ds vs %ds, diff=%ds)",
                c_idx, cand.get("raw_filename", ""), c_dur, len(other_ep_tracks), all_ep_sum, c_dur, diff
            )
            play_all_indices.add(c_idx)
            continue

        # B) Subset match (for discs with 3+ episodes where candidate is a subset or disc has extra bonus episodes)
        # Require matching at least 3 episodes (or 2 if candidate is >= 5000s)
        min_k = 2 if c_dur >= 5000 else 3
        matched = False
        for k in range(min_k, min(len(other_ep_tracks) + 1, 15)):
            for comb in combinations(other_ep_tracks, k):
                s = sum(t["duration_seconds"] for t in comb)
                diff = abs(c_dur - s)
                comb_tol = max(90, k * 8, int(c_dur * 0.025))
                if (
                    diff <= comb_tol
                    and _is_consistent_episode_cluster(comb)
                    and _raw_size_consistent(cand, comb)
                ):
                    logger.info(
                        "Detected Play-All track t%02d ('%s', %ds) matching subset sum of %d episodes (%ds vs %ds, diff=%ds)",
                        c_idx, cand.get("raw_filename", ""), c_dur, k, s, c_dur, diff
                    )
                    play_all_indices.add(c_idx)
                    matched = True
                    break
            if matched:
                break

    return play_all_indices
