import logging
from pathlib import Path
import statistics
from typing import Any, Optional

from backend.intelligence.library_scanner import norm_series_key, scan_library_episodes_for_show

logger = logging.getLogger("agrm.title_history")

_STATUS_PRIORITY = {
    "exported": 4,
    "staged": 3,
    "identified": 3,
    "transcoding": 2,
    "ripped": 2,
    "ignored": 1,
}


def _dur_within_tolerance(dur_a: int, dur_b: int) -> bool:
    if dur_a <= 0 or dur_b <= 0:
        return False
    tol = max(15, int(0.05 * max(dur_a, dur_b, 1)))
    return abs(dur_a - dur_b) <= tol


def _extract_filename_key(title: dict) -> str:
    return (title.get("filename") or "").strip().lower()


def _extract_source_key(title: dict) -> str:
    return (title.get("source_file") or "").strip().lower()


def _track_matches_title_by_name(tr: dict, fname_key: str, src_key: str) -> Optional[int]:
    """Returns match rank (0=exact filename, 1=exact source_file, 2=suffix filename) or None."""
    tr_raw = (tr.get("raw_filename") or "").strip().lower()
    tr_src = (tr.get("source_file") or "").strip().lower()
    if fname_key and tr_raw == fname_key:
        return 0
    if src_key and tr_src and tr_src == src_key:
        return 1
    if fname_key and tr_raw and (tr_raw.endswith("-" + fname_key) or tr_raw.endswith("_" + fname_key)):
        return 2
    return None


def _pick_best_base_job(jobs: list[dict], tracks_by_job: dict[str, list[dict]], titles: list[dict]) -> Optional[str]:
    valid_jobs = [j for j in jobs if tracks_by_job.get(j["id"])]
    if not valid_jobs:
        return None

    title_count = len(titles)
    title_fnames = {_extract_filename_key(t) for t in titles if _extract_filename_key(t)}
    title_srcs = {_extract_source_key(t) for t in titles if _extract_source_key(t)}
    title_durs = sorted(int(t.get("duration_seconds") or 0) for t in titles if int(t.get("duration_seconds") or 0) > 0)

    candidates = [
        j for j in valid_jobs
        if len(tracks_by_job[j["id"]]) >= max(2, title_count - 2)
        and abs(len(tracks_by_job[j["id"]]) - title_count) <= 3
    ]
    if not candidates:
        candidates = valid_jobs

    def _score_job(job: dict) -> tuple[int, int, float, str]:
        jtracks = tracks_by_job[job["id"]]
        name_hits = 0
        for tr in jtracks:
            tr_raw = (tr.get("raw_filename") or "").strip().lower()
            tr_src = (tr.get("source_file") or "").strip().lower()
            if tr_raw in title_fnames or (tr_src and tr_src in title_srcs):
                name_hits += 1
            elif tr_raw and any(tr_raw.endswith("-" + fn) or tr_raw.endswith("_" + fn) for fn in title_fnames):
                name_hits += 1

        len_diff = abs(len(jtracks) - title_count)
        tr_durs = sorted(int(tr.get("duration_seconds") or 0) for tr in jtracks if int(tr.get("duration_seconds") or 0) > 0)
        if title_durs and tr_durs:
            n = min(len(title_durs), len(tr_durs))
            avg_dur_diff = sum(abs(a - b) for a, b in zip(title_durs[:n], tr_durs[:n])) / n
        else:
            avg_dur_diff = 9999.0

        # Higher score is better: more name hits, smaller length delta, smaller duration delta, newest started_at
        return (name_hits, -len_diff, -avg_dur_diff, job.get("started_at") or "")

    best_job = max(candidates, key=_score_job)
    return best_job["id"]


def _format_track_label(tr: dict) -> Optional[str]:
    media_type = (tr.get("media_type") or "tv").lower()
    show = (tr.get("canonical_show") or "").strip()
    title = (tr.get("canonical_title") or "").strip()
    if media_type == "movie":
        year = tr.get("year")
        year_str = f" ({year})" if year else ""
        if title and title.lower() not in {show.lower(), "movie"}:
            return f"{show or 'Movie'}{year_str} — {title}"
        return f"{show or title or 'Movie'}{year_str}"

    ep = tr.get("canonical_episode")
    if ep is None:
        return title or "Special Feature"
    season = int(tr.get("canonical_season") or 1)
    second_ep = tr.get("second_episode")
    ep_code = f"S{season:02d}E{int(ep):02d}"
    if second_ep is not None:
        ep_code += f"-E{int(second_ep):02d}"
    return f'{ep_code} "{title}"' if title else ep_code


def _is_followup_job_for_disc(
    jtracks: list[dict],
    base_tracks: list[dict],
    titles: list[dict],
) -> bool:
    """Returns True when `jtracks` looks like a selective/follow-up rip for the scanned disc rather than a sibling disc."""
    if not jtracks:
        return False

    scanned_play_all_durs = [int(t.get("duration_seconds") or 0) for t in titles if t.get("is_play_all")]
    j_long_durs = [
        int(tr.get("duration_seconds") or 0)
        for tr in jtracks
        if int(tr.get("duration_seconds") or 0) >= 2400
        or "play all" in (tr.get("canonical_title") or "").lower()
    ]
    if scanned_play_all_durs and j_long_durs:
        pa_dur = max(scanned_play_all_durs)
        j_pa_dur = max(j_long_durs)
        if not _dur_within_tolerance(pa_dur, j_pa_dur):
            return False

    # If a job has ~full disc size (with its own non-matching track set), don't mix sibling full-disc jobs
    if len(jtracks) >= max(3, len(titles) - 2) and abs(len(jtracks) - len(base_tracks)) <= 2:
        base_durs = sorted(int(tr.get("duration_seconds") or 0) for tr in base_tracks if int(tr.get("duration_seconds") or 0) > 0)
        j_durs = sorted(int(tr.get("duration_seconds") or 0) for tr in jtracks if int(tr.get("duration_seconds") or 0) > 0)
        if base_durs and j_durs and len(base_durs) != len(j_durs):
            return False

    return True


def _resolve_best_track_for_title(
    t: dict,
    pos: int,
    base_tracks: list[dict],
    followup_tracks: list[dict],
    allow_pos_fallback: bool,
) -> Optional[dict]:
    fname_key = _extract_filename_key(t)
    src_key = _extract_source_key(t)
    t_index = int(t.get("index") or 0)
    t_dur = int(t.get("duration_seconds") or 0)

    named_matches: list[tuple[int, int, int, str, dict]] = []
    for source_tier, pool in ((1, base_tracks), (0, followup_tracks)):
        for tr in pool:
            rank = _track_matches_title_by_name(tr, fname_key, src_key)
            if rank is None:
                continue
            tr_dur = int(tr.get("duration_seconds") or 0)
            if source_tier == 0 and t_dur > 0 and tr_dur > 0 and not _dur_within_tolerance(tr_dur, t_dur):
                continue
            prio = _STATUS_PRIORITY.get((tr.get("status") or "").lower(), 0)
            named_matches.append((prio, source_tier, -rank, tr.get("created_at") or "", tr))

    if named_matches:
        named_matches.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
        return named_matches[0][4]

    if not allow_pos_fallback:
        return None

    pos_matches: list[tuple[int, int, int, dict]] = []
    for tr in base_tracks:
        tr_idx = tr.get("track_index")
        tr_dur = int(tr.get("duration_seconds") or 0)
        if tr_idx is None or not _dur_within_tolerance(tr_dur, t_dur):
            continue
        if tr_idx == pos:
            idx_rank = 0
        elif tr_idx == t_index:
            idx_rank = 1
        elif tr_idx == t_index - 1:
            idx_rank = 2
        else:
            continue
        prio = _STATUS_PRIORITY.get((tr.get("status") or "").lower(), 0)
        pos_matches.append((prio, -idx_rank, -abs(tr_dur - t_dur), tr))

    if pos_matches:
        pos_matches.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return pos_matches[0][3]

    return None


_EXTRA_KEYWORDS = (
    "deleted scene",
    "special feature",
    "bonus",
    "featurette",
    "behind the scenes",
    "storyboard",
    "animatic",
    "commentary",
    "trailer",
    "gag reel",
    "outtake",
    "blooper",
)


def _is_known_extra_track(tr: dict, t_dur: int, median_ep_dur: float) -> bool:
    """Returns True when an ignored track is a bonus extra (short runtime or explicit extra label), not a skipped episode/duplicate."""
    tr_title = (tr.get("canonical_title") or "").strip()
    tr_reason = (tr.get("reasoning") or "").strip()
    combined = f"{tr_title} {tr_reason}".lower()
    if "duplicate" in combined:
        return False
    if tr.get("canonical_episode") is not None:
        return False
    if median_ep_dur > 0 and 0 < t_dur < median_ep_dur * 0.65:
        return True
    return any(kw in combined for kw in _EXTRA_KEYWORDS)


def _dp_align_segment(
    titles: list[dict],
    title_positions: list[int],
    tracks: list[dict],
) -> list[tuple[int, dict]]:
    """Order-preserving 1-to-1 duration alignment DP between unmatched title positions and tracks."""
    m = len(title_positions)
    n = len(tracks)
    if not m or not n:
        return []

    def _pair_score(pos: int, tr: dict) -> tuple[int, int, int, int]:
        t = titles[pos]
        t_index = int(t.get("index") or 0)
        tr_idx = int(tr.get("track_index") if tr.get("track_index") is not None else -1)
        t_dur = int(t.get("duration_seconds") or 0)
        tr_dur = int(tr.get("duration_seconds") or 0)
        prio = _STATUS_PRIORITY.get((tr.get("status") or "").lower(), 0)
        if tr_idx in (pos, t_index, t_index - 1):
            shift_pen = 0
        elif tr_idx >= 0:
            shift_pen = min(abs(tr_idx - pos), abs(tr_idx - (t_index - 1)))
        else:
            shift_pen = 1
        return (1, prio, -shift_pen, -abs(tr_dur - t_dur))

    def _add(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        return (a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3])

    zero = (0, 0, 0, 0)
    dp: list[list[tuple[int, int, int, int]]] = [[zero] * (n + 1) for _ in range(m + 1)]
    choice: list[list[int]] = [[0] * (n + 1) for _ in range(m + 1)]  # 1=skip title, 2=skip track, 3=match

    for i in range(1, m + 1):
        pos = title_positions[i - 1]
        t_dur = int(titles[pos].get("duration_seconds") or 0)
        for j in range(1, n + 1):
            tr = tracks[j - 1]
            tr_dur = int(tr.get("duration_seconds") or 0)

            best = dp[i - 1][j]
            best_c = 1
            if dp[i][j - 1] > best:
                best = dp[i][j - 1]
                best_c = 2
            if _dur_within_tolerance(tr_dur, t_dur):
                cand = _add(dp[i - 1][j - 1], _pair_score(pos, tr))
                if cand > best:
                    best = cand
                    best_c = 3
            dp[i][j] = best
            choice[i][j] = best_c

    pairs: list[tuple[int, dict]] = []
    i, j = m, n
    while i > 0 and j > 0:
        c = choice[i][j]
        if c == 3:
            pairs.append((title_positions[i - 1], tracks[j - 1]))
            i -= 1
            j -= 1
        elif c == 1:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs


def _align_tracks_positionally(
    titles: list[dict],
    base_tracks: list[dict],
    matched_tracks: list[Optional[dict]],
) -> None:
    """
    Fills unmatched non-Play-All `titles` using `base_tracks` when filenames don't match (e.g. HandBrake/lsdvd scan):
      1. Episode-offset locking when a prior single-season TV rip has an interior episode gap.
      2. Order-preserving 1-to-1 duration alignment (DP) within each unlocked segment.
    """
    used_track_ids = {id(tr) for tr in matched_tracks if tr is not None}
    sorted_tracks = sorted(
        (tr for tr in base_tracks if id(tr) not in used_track_ids),
        key=lambda tr: int(tr.get("track_index") if tr.get("track_index") is not None else 0),
    )
    if not sorted_tracks:
        return

    unmatched_positions = [
        pos for pos, t in enumerate(titles)
        if matched_tracks[pos] is None and not t.get("is_play_all")
    ]
    if not unmatched_positions:
        return

    locked_anchors: list[tuple[int, int]] = []  # (title_pos, track_index)

    # Stage 1: Episode-offset locking for prior TV rips with an interior episode gap (e.g. E21, E22, E23, E25)
    ep_tracks = [
        tr for tr in sorted_tracks
        if (tr.get("status") or "").lower() in ("staged", "identified", "exported")
        and (tr.get("media_type") or "tv").lower() != "movie"
        and tr.get("canonical_episode") is not None
        and tr.get("second_episode") is None
        and int(tr.get("duration_seconds") or 0) > 0
    ]
    show_seasons = {
        ((tr.get("canonical_show") or "").strip().lower(), int(tr.get("canonical_season") or 1))
        for tr in ep_tracks
    }
    if len(ep_tracks) >= 2 and len(show_seasons) == 1:
        ep_nums = [int(tr["canonical_episode"]) for tr in ep_tracks]
        is_strictly_inc = all(a < b for a, b in zip(ep_nums, ep_nums[1:]))
        span = ep_nums[-1] - ep_nums[0] + 1
        if is_strictly_inc and span > len(ep_tracks):
            ep_median_dur = int(round(statistics.median(int(tr["duration_seconds"]) for tr in ep_tracks)))
            ep_title_positions = [
                pos for pos in unmatched_positions
                if _dur_within_tolerance(int(titles[pos].get("duration_seconds") or 0), ep_median_dur)
            ]
            if len(ep_title_positions) >= span:
                e0 = ep_nums[0]
                best_score: Optional[tuple[int, int]] = None
                best_mapping: Optional[list[tuple[int, dict]]] = None
                for start_idx in range(0, len(ep_title_positions) - span + 1):
                    valid = True
                    dur_diff_sum = 0
                    mapping: list[tuple[int, dict]] = []
                    for tr, ep_num in zip(ep_tracks, ep_nums):
                        cand_pos = ep_title_positions[start_idx + (ep_num - e0)]
                        tr_dur = int(tr.get("duration_seconds") or 0)
                        t_dur = int(titles[cand_pos].get("duration_seconds") or 0)
                        if not _dur_within_tolerance(tr_dur, t_dur):
                            valid = False
                            break
                        dur_diff_sum += abs(tr_dur - t_dur)
                        mapping.append((cand_pos, tr))
                    if valid:
                        score = (abs(start_idx), dur_diff_sum)
                        if best_score is None or score < best_score:
                            best_score = score
                            best_mapping = mapping

                if best_mapping:
                    for pos, tr in best_mapping:
                        matched_tracks[pos] = tr
                        used_track_ids.add(id(tr))
                        locked_anchors.append(
                            (pos, int(tr.get("track_index") if tr.get("track_index") is not None else -1))
                        )
                    locked_anchors.sort(key=lambda item: item[0])

    # Stage 2: Order-preserving 1-to-1 duration alignment (DP) in each unlocked segment
    remaining_positions = [
        pos for pos in unmatched_positions
        if matched_tracks[pos] is None
    ]
    remaining_tracks = [
        tr for tr in sorted_tracks
        if id(tr) not in used_track_ids
    ]
    if not remaining_positions or not remaining_tracks:
        return

    if not locked_anchors:
        for pos, tr in _dp_align_segment(titles, remaining_positions, remaining_tracks):
            matched_tracks[pos] = tr
        return

    boundaries: list[tuple[Optional[int], Optional[int], Optional[int], Optional[int]]] = []
    prev_pos: Optional[int] = None
    prev_tr_idx: Optional[int] = None
    for a_pos, a_tr_idx in locked_anchors:
        boundaries.append((prev_pos, a_pos, prev_tr_idx, a_tr_idx))
        prev_pos = a_pos
        prev_tr_idx = a_tr_idx
    boundaries.append((prev_pos, None, prev_tr_idx, None))

    for lo_pos, hi_pos, lo_tr, hi_tr in boundaries:
        seg_positions = [
            pos for pos in remaining_positions
            if (lo_pos is None or pos > lo_pos) and (hi_pos is None or pos < hi_pos)
        ]
        seg_tracks = [
            tr for tr in remaining_tracks
            if (lo_tr is None or int(tr.get("track_index") if tr.get("track_index") is not None else -1) > lo_tr)
            and (hi_tr is None or int(tr.get("track_index") if tr.get("track_index") is not None else -1) < hi_tr)
        ]
        for pos, tr in _dp_align_segment(titles, seg_positions, seg_tracks):
            matched_tracks[pos] = tr


async def _infer_likely_missing_episodes(api: Any, titles: list[dict], matched_tracks: list[Optional[dict]]) -> None:
    show_season_counts: dict[tuple[str, int], int] = {}
    ep_slots: list[tuple[dict, Optional[dict], Optional[int], Optional[int]]] = []

    for title, tr in zip(titles, matched_tracks):
        if title.get("is_play_all"):
            continue
        ep_val = None
        ep_end = None
        if tr and (tr.get("status") or "").lower() in ("staged", "identified", "exported"):
            if (tr.get("media_type") or "tv").lower() != "movie" and tr.get("canonical_episode") is not None:
                show_name = (tr.get("canonical_show") or "").strip()
                season_num = int(tr.get("canonical_season") or 1)
                if show_name:
                    show_season_counts[(show_name, season_num)] = show_season_counts.get((show_name, season_num), 0) + 1
                ep_val = int(tr["canonical_episode"])
                ep_end = int(tr["second_episode"]) if tr.get("second_episode") is not None else ep_val
        ep_slots.append((title, tr, ep_val, ep_end))

    if not show_season_counts or not ep_slots:
        return

    dominant_show, dominant_season = max(show_season_counts.items(), key=lambda kv: kv[1])[0]

    ep_title_map: dict[int, str] = {}
    try:
        fetcher = getattr(api, "metadata_fetcher", None)
        if fetcher and hasattr(fetcher, "get_canonical_episodes"):
            canonical_eps = await fetcher.get_canonical_episodes(dominant_show, dominant_season)
            for ep in canonical_eps or []:
                if ep.get("episode") is not None:
                    ep_title_map[int(ep["episode"])] = (ep.get("title") or "").strip()
    except Exception as exc:
        logger.debug("Likely episode metadata lookup skipped for %s S%02d: %s", dominant_show, dominant_season, exc)

    owned_eps: set[int] = set()
    try:
        async with api.job_store.get_connection() as db:
            async with db.execute(
                """
                SELECT canonical_episode, second_episode
                FROM tracks
                WHERE LOWER(COALESCE(canonical_show, '')) = LOWER(?)
                  AND canonical_season = ?
                  AND status IN ('identified', 'staged', 'exported')
                  AND canonical_episode IS NOT NULL
                """,
                (dominant_show, dominant_season),
            ) as cur:
                for row in await cur.fetchall():
                    owned_eps.add(int(row["canonical_episode"]))
                    if row["second_episode"] is not None:
                        owned_eps.add(int(row["second_episode"]))
    except Exception as exc:
        logger.debug("Owned episode query skipped in title_history: %s", exc)

    try:
        lib_dir = getattr(getattr(api, "settings", None), "media_dir", None)
        if not lib_dir:
            lib_dir = getattr(getattr(api, "file_organizer", None), "library_dir", None)
        s_key = norm_series_key(dominant_show)
        if lib_dir and s_key and Path(lib_dir).exists():
            for s_num, e_num in scan_library_episodes_for_show(Path(lib_dir), {s_key}):
                if s_num == dominant_season:
                    owned_eps.add(e_num)
    except Exception as exc:
        logger.debug("Library scan skipped in title_history: %s", exc)

    # Filter ep_slots episodes strictly matching the dominant show+season when inferring gaps
    normalized_slots: list[tuple[dict, Optional[int], Optional[int]]] = []
    for title, tr, ep_start, ep_end in ep_slots:
        if tr and ep_start is not None:
            tr_show = (tr.get("canonical_show") or "").strip().lower()
            tr_season = int(tr.get("canonical_season") or 1)
            if tr_show == dominant_show.lower() and tr_season == dominant_season:
                normalized_slots.append((title, ep_start, ep_end))
                continue
        normalized_slots.append((title, None, None))

    i = 0
    n = len(normalized_slots)
    while i < n:
        title, _ep_s, _ep_e = normalized_slots[i]
        if not title.get("is_missing"):
            i += 1
            continue

        run_start = i
        while i < n and normalized_slots[i][0].get("is_missing"):
            i += 1
        run_end = i  # exclusive
        run_len = run_end - run_start

        prev_ep: Optional[int] = None
        for back in range(run_start - 1, -1, -1):
            if normalized_slots[back][2] is not None:
                prev_ep = normalized_slots[back][2]
                break
            if normalized_slots[back][0].get("rip_status") != "extra_skipped":
                break

        next_ep: Optional[int] = None
        for fwd in range(run_end, n):
            if normalized_slots[fwd][1] is not None:
                next_ep = normalized_slots[fwd][1]
                break
            if normalized_slots[fwd][0].get("rip_status") != "extra_skipped":
                break

        inferred: Optional[list[int]] = None
        if prev_ep is not None and next_ep is not None and next_ep > prev_ep:
            if (next_ep - prev_ep - 1) == run_len:
                inferred = [prev_ep + 1 + offset for offset in range(run_len)]
        elif prev_ep is not None and next_ep is None:
            cand = [prev_ep + 1 + offset for offset in range(run_len)]
            if all(e not in owned_eps and (not ep_title_map or e in ep_title_map) for e in cand):
                inferred = cand
        elif prev_ep is None and next_ep is not None:
            cand = [next_ep - run_len + offset for offset in range(run_len)]
            if all(e >= 1 and e not in owned_eps and (not ep_title_map or e in ep_title_map) for e in cand):
                inferred = cand

        if inferred:
            for offset, ep_num in enumerate(inferred):
                target_title = normalized_slots[run_start + offset][0]
                ep_name = ep_title_map.get(ep_num)
                code = f"S{dominant_season:02d}E{ep_num:02d}"
                target_title["likely_episode"] = f'Likely {code} "{ep_name}"' if ep_name else f"Likely {code}"


async def annotate_titles_with_rip_history(api: Any, disc_label: Optional[str], titles: list[dict]) -> dict:
    """Annotates scanned disc titles with prior rip status, missing markers, and likely episode hints."""
    for t in titles:
        t["is_missing"] = False
        t["rip_status"] = "play_all" if t.get("is_play_all") else None
        t["matched_label"] = None
        t["likely_episode"] = None
        t["status_reason"] = None

    if not disc_label or not titles:
        return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

    job_store = getattr(api, "job_store", None)
    if job_store is None:
        return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

    try:
        async with job_store.get_connection() as db:
            async with db.execute(
                """
                SELECT id, disc_label, status, started_at, finished_at
                FROM jobs
                WHERE disc_label = ?
                  AND status NOT IN ('archived', 'cleared')
                ORDER BY started_at DESC
                """,
                (disc_label,),
            ) as cur:
                jobs = [dict(r) for r in await cur.fetchall()]

            if not jobs:
                return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

            job_ids = [j["id"] for j in jobs]
            placeholders = ",".join("?" * len(job_ids))
            async with db.execute(
                f"SELECT * FROM tracks WHERE job_id IN ({placeholders}) ORDER BY track_index ASC",
                tuple(job_ids),
            ) as cur:
                all_tracks = [dict(r) for r in await cur.fetchall()]
    except Exception as exc:
        logger.debug("Prior rip history query skipped for %s: %s", disc_label, exc)
        return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

    if not all_tracks:
        return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

    tracks_by_job: dict[str, list[dict]] = {}
    for tr in all_tracks:
        tracks_by_job.setdefault(tr["job_id"], []).append(tr)

    base_job_id = _pick_best_base_job(jobs, tracks_by_job, titles)
    if not base_job_id:
        return {"has_prior_rip": False, "missing_count": 0, "prior_job_id": None}

    base_tracks = tracks_by_job.get(base_job_id, [])
    scanned_name_keys = {_extract_filename_key(t) for t in titles if _extract_filename_key(t)}
    followup_tracks = [
        tr
        for jid, jtracks in tracks_by_job.items()
        if jid != base_job_id and _is_followup_job_for_disc(jtracks, base_tracks, titles)
        for tr in jtracks
        if any(
            _track_matches_title_by_name(tr, _extract_filename_key(t), _extract_source_key(t)) is not None
            for t in titles
        )
    ]

    has_any_filename_match = any(
        _track_matches_title_by_name(tr, _extract_filename_key(t), _extract_source_key(t)) is not None
        for t in titles
        for tr in base_tracks
    )
    allow_pos_fallback = (not scanned_name_keys) or (not has_any_filename_match)

    matched_tracks: list[Optional[dict]] = [
        _resolve_best_track_for_title(t, pos, base_tracks, followup_tracks, False)
        for pos, t in enumerate(titles)
    ]
    if allow_pos_fallback:
        _align_tracks_positionally(titles, base_tracks, matched_tracks)

    ep_durations = [
        int(tr.get("duration_seconds") or 0)
        for tr in matched_tracks
        if tr
        and (tr.get("status") or "").lower() in ("staged", "identified", "exported")
        and tr.get("canonical_episode") is not None
        and int(tr.get("duration_seconds") or 0) > 0
    ]
    if not ep_durations:
        ep_durations = [
            int(t.get("duration_seconds") or 0)
            for t in titles
            if not t.get("is_play_all") and int(t.get("duration_seconds") or 0) > 0
        ]
    median_ep_dur = float(statistics.median(ep_durations)) if ep_durations else 0.0

    for title, tr in zip(titles, matched_tracks):
        t_dur = int(title.get("duration_seconds") or 0)
        if title.get("is_play_all"):
            title["rip_status"] = "play_all"
            title["is_missing"] = False
            continue

        if tr is None:
            if median_ep_dur > 0 and 0 < t_dur < median_ep_dur * 0.65:
                title["rip_status"] = "extra_skipped"
                title["is_missing"] = False
                title["status_reason"] = "Short bonus track (not ripped)"
            else:
                title["rip_status"] = "missing"
                title["is_missing"] = True
                title["status_reason"] = "Not in staging or Plex"
            continue

        st = (tr.get("status") or "").lower()
        if st == "exported":
            title["rip_status"] = "in_plex"
            title["is_missing"] = False
            title["matched_label"] = _format_track_label(tr)
        elif st in ("staged", "identified"):
            title["rip_status"] = "staged"
            title["is_missing"] = False
            title["matched_label"] = _format_track_label(tr)
        elif st in ("ripped", "transcoding"):
            title["rip_status"] = "in_progress"
            title["is_missing"] = False
            title["matched_label"] = _format_track_label(tr)
        elif st == "ignored":
            tr_title = (tr.get("canonical_title") or "").strip()
            if _is_known_extra_track(tr, t_dur, median_ep_dur):
                title["rip_status"] = "extra_skipped"
                title["is_missing"] = False
                title["status_reason"] = f"Previously skipped extra ({tr_title or 'Special Feature'})"
            else:
                title["rip_status"] = "missing"
                title["is_missing"] = True
                title["status_reason"] = f"Previously skipped ({tr_title})" if tr_title else "Previously skipped"
        else:
            title["rip_status"] = "missing"
            title["is_missing"] = True
            title["status_reason"] = f"Previous track status: {st or 'unknown'}"

    await _infer_likely_missing_episodes(api, titles, matched_tracks)

    missing_count = sum(1 for t in titles if t.get("is_missing"))
    return {
        "has_prior_rip": True,
        "missing_count": missing_count,
        "prior_job_id": base_job_id,
    }
