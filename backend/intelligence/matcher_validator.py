import logging
import hashlib
from pathlib import Path
from typing import Optional

logger = logging.getLogger("agrm.matcher_validator")


def deduplicate_and_validate_disc_tracks(
    tracks: list[dict],
    results: list[dict],
    exclude_extras: bool = True
) -> list[dict]:
    """
    Applies single-disc sanity checks and deduplication across AI and catalog match results:
    1. Thumbnail Hash Collision Detection:
       If multiple tracks with status='staged' share byte-for-byte identical thumbnail MD5 hashes,
       keeps the primary track staged and demotes duplicate/alternate cuts to status='ignored'.
    2. Duplicate Episode Collision Deduplication:
       If multiple tracks on the same disc are assigned the exact same (season, episode),
       keeps the primary broadcast cut staged, and demotes alternate/extended versions
       (e.g. Producer's Cuts, alternate syndication cuts) to status='ignored'.
    3. Multi-Episode Compilation Deduplication:
       If a track is identified as a 2-episode compilation (e.g. S06E01-E02) and the disc
       ALSO contains individual staged tracks for both episodes, demotes the compilation
       track to status='ignored' so individual episodes prevail for Plex library indexing.
    4. Short Duration Clip Check:
       If an individual TV episode track has runtime < 5 minutes (300s),
       classifies it as a Special Feature / short clip.
    """
    if not results:
        return results

    # Index original tracks by track_id
    tracks_by_id = {t.get("id") or t.get("track_id"): t for t in tracks}

    # Pass 1: Short Duration Clip Check & Initial Normalization
    for r in results:
        tid = r.get("track_id")
        t_orig = tracks_by_id.get(tid, {})
        dur = t_orig.get("duration_seconds", 0)
        is_movie = r.get("media_type") == "movie"

        if not is_movie and r.get("episode") is not None and 0 < dur < 300:
            logger.info("Demoting tiny track %s (%ds) from episode assignment to Special Feature", tid, dur)
            r["status"] = "ignored" if exclude_extras else "staged"
            r["episode"] = None
            r["second_episode"] = None
            r["second_title"] = None
            r["title"] = "Special Feature (Short Clip)"
            r["reasoning"] = f"Track duration ({dur}s) is too short for a full broadcast episode; classified as Special Feature clip."

    # Pass 2: Thumbnail MD5 Hash Collision Check
    def _midbody_scrub_frames_differ(
        primary_tid: Optional[str],
        primary_thumb_path: Optional[str],
        curr_tid: Optional[str],
        curr_thumb_path: Optional[str],
    ) -> bool:
        if not primary_tid or not curr_tid or not primary_thumb_path or not curr_thumb_path:
            return False
        p_dir = Path(primary_thumb_path).parent
        c_dir = Path(curr_thumb_path).parent
        for idx in (5, 10, 15):
            p_scrub = p_dir / f"{primary_tid}_{idx}.jpg"
            c_scrub = c_dir / f"{curr_tid}_{idx}.jpg"
            if p_scrub.exists() and c_scrub.exists():
                try:
                    if hashlib.md5(p_scrub.read_bytes()).hexdigest() != hashlib.md5(c_scrub.read_bytes()).hexdigest():
                        return True
                except Exception:
                    continue
        return False

    thumb_md5_map = {}
    for r in results:
        if r.get("status") != "staged":
            continue
        tid = r.get("track_id")
        t_orig = tracks_by_id.get(tid, {})
        t_idx = t_orig.get("track_index", 0)
        thumb_path = t_orig.get("thumbnail_path")
        if not thumb_path and tid:
            try:
                from backend.config import load_settings
                stg_dir = load_settings().staging_dir
                def_path = stg_dir / "thumbnails" / f"{tid}.jpg"
                if def_path.exists():
                    thumb_path = str(def_path)
            except Exception:
                pass
        if not thumb_path:
            continue
        tp = Path(thumb_path)
        if not tp.exists():
            continue

        try:
            h = hashlib.md5(tp.read_bytes()).hexdigest()
        except Exception:
            continue

        if h in thumb_md5_map:
            primary_r, primary_idx, primary_thumb = thumb_md5_map[h]
            if _midbody_scrub_frames_differ(primary_r.get("track_id"), primary_thumb, tid, str(tp)):
                logger.info(
                    "Primary thumbnail matched between Track #%d (%s) and Track #%d (%s), but mid-body scrub frames differ; keeping both staged.",
                    primary_idx, primary_r.get("track_id"), t_idx, tid,
                )
                continue
            logger.warning(
                "Thumbnail collision detected between Track #%d (%s) and Track #%d (%s). Demoting duplicate cut.",
                primary_idx, primary_r.get("track_id"), t_idx, tid
            )
            r["status"] = "ignored" if exclude_extras else "staged"
            r["episode"] = None
            r["second_episode"] = None
            r["second_title"] = None
            r["title"] = "Duplicate / Alternate Cut"
            r["reasoning"] = f"Excluded duplicate cut: identical thumbnail image to Track #{primary_idx}." if exclude_extras else f"Alternate cut sharing thumbnail image with Track #{primary_idx}."
        else:
            thumb_md5_map[h] = (r, t_idx, str(tp))

    # Pass 3: Multi-Episode Compilation Deduplication
    # If Track A is staged as double episode E1-E2, but the disc ALSO has separate staged tracks for E1 and E2
    for r in results:
        if r.get("status") != "staged":
            continue
        sec_e = r.get("second_episode")
        if not sec_e:
            continue

        s = r.get("season", 1)
        e1 = r.get("episode")
        e2 = sec_e
        tid = r.get("track_id")
        t_orig = tracks_by_id.get(tid, {})
        t_idx = t_orig.get("track_index", 0)

        has_separate_e1 = any(
            x.get("status") == "staged" and x.get("season") == s and x.get("episode") == e1 and not x.get("second_episode")
            for x in results
        )
        has_separate_e2 = any(
            x.get("status") == "staged" and x.get("season") == s and x.get("episode") == e2 and not x.get("second_episode")
            for x in results
        )

        if has_separate_e1 and has_separate_e2:
            logger.info(
                "Demoting 2-episode compilation Track #%d (S%02dE%02d-E%02d) because separate staged tracks exist for both episodes.",
                t_idx, s, e1, e2
            )
            r["status"] = "ignored" if exclude_extras else "staged"
            r["episode"] = None
            r["second_episode"] = None
            r["second_title"] = None
            r["title"] = f"Play All Compilation (Episodes {e1}-{e2})"
            r["reasoning"] = f"Excluded 2-episode compilation cut: individual episodes {e1} and {e2} are already staged as separate tracks on this disc." if exclude_extras else f"2-episode compilation cut (Episodes {e1}-{e2})."

    # Pass 4: Duplicate Episode Collision Deduplication on the Same Disc
    def _demote_collision(target_r: dict, kept_idx: int, s: int, e: int, dur_sec: int, kind: str) -> None:
        base_title = target_r.get("title") or f"Episode {e}"
        target_r["status"] = "ignored" if exclude_extras else "staged"
        target_r["episode"] = None
        target_r["second_episode"] = None
        target_r["second_title"] = None
        if kind == "producer":
            target_r["title"] = base_title if "Producer's Cut" in base_title else f"{base_title} (Producer's Cut / Alternate Version)"
            target_r["reasoning"] = (
                f"Excluded alternate/extended cut ({round(dur_sec/60,1)}m) for S{s:02d}E{e:02d}; standard broadcast cut assigned to Track #{kept_idx}."
                if exclude_extras
                else f"Alternate/extended cut ({round(dur_sec/60,1)}m) for S{s:02d}E{e:02d}; standard broadcast cut assigned to Track #{kept_idx}."
            )
        elif kind == "segment":
            target_r["title"] = f"{base_title} (Single-Segment Cut)"
            target_r["reasoning"] = (
                f"Excluded standalone ~11m segment cut ({round(dur_sec/60,1)}m) for S{s:02d}E{e:02d}; full paired episode assigned to Track #{kept_idx}."
                if exclude_extras
                else f"Standalone segment cut ({round(dur_sec/60,1)}m) for S{s:02d}E{e:02d}; full paired episode assigned to Track #{kept_idx}."
            )
        else:
            target_r["title"] = f"{base_title} (Duplicate Cut)"
            target_r["reasoning"] = (
                f"Excluded duplicate cut for S{s:02d}E{e:02d}: already assigned to Track #{kept_idx}."
                if exclude_extras
                else f"Duplicate cut for S{s:02d}E{e:02d}: assigned to Track #{kept_idx}."
            )

    def _is_full_vs_half_segment(longer_dur: int, shorter_dur: int) -> bool:
        return longer_dur >= 1150 and 0 < shorter_dur < 850 and longer_dur >= shorter_dur * 1.6

    ep_map = {}
    for r in results:
        if r.get("status") != "staged":
            continue
        if r.get("media_type") == "movie" or r.get("episode") is None:
            continue

        tid = r.get("track_id")
        t_orig = tracks_by_id.get(tid, {})
        t_idx = t_orig.get("track_index", 0)
        dur = t_orig.get("duration_seconds", 0)
        s = r.get("season", 1)
        e = r.get("episode")
        key = (s, e)

        if key in ep_map:
            primary_r, primary_idx, primary_dur = ep_map[key]
            if _is_full_vs_half_segment(dur, primary_dur):
                logger.info(
                    "Track #%d (%ds) is a full paired episode vs single-segment Track #%d (%ds) for S%02dE%02d. Keeping Track #%d.",
                    t_idx, dur, primary_idx, primary_dur, s, e, t_idx,
                )
                _demote_collision(primary_r, t_idx, s, e, primary_dur, "segment")
                ep_map[key] = (r, t_idx, dur)
            elif _is_full_vs_half_segment(primary_dur, dur):
                logger.info(
                    "Primary Track #%d (%ds) is a full paired episode vs single-segment Track #%d (%ds) for S%02dE%02d. Demoting segment cut.",
                    primary_idx, primary_dur, t_idx, dur, s, e,
                )
                _demote_collision(r, primary_idx, s, e, dur, "segment")
            elif dur > primary_dur + 180:
                logger.info(
                    "Track #%d (%ds) is longer than primary Track #%d (%ds) for S%02dE%02d. Marking Track #%d as Producer's Cut.",
                    t_idx, dur, primary_idx, primary_dur, s, e, t_idx,
                )
                _demote_collision(r, primary_idx, s, e, dur, "producer")
            elif primary_dur > dur + 180:
                logger.info(
                    "Primary Track #%d (%ds) is longer than Track #%d (%ds) for S%02dE%02d. Swapping primary.",
                    primary_idx, primary_dur, t_idx, dur, s, e,
                )
                _demote_collision(primary_r, t_idx, s, e, primary_dur, "producer")
                ep_map[key] = (r, t_idx, dur)
            else:
                logger.warning(
                    "Duplicate episode collision for S%02dE%02d between Track #%d and Track #%d. Keeping both staged for user review.",
                    s, e, primary_idx, t_idx,
                )
                note_r = (
                    f"Duplicate episode match for S{s:02d}E{e:02d} "
                    f"(also matched by Track #{primary_idx + 1}) — review both copies in Staging and discard the unwanted one."
                )
                r["reasoning"] = f"{r['reasoning']} | {note_r}" if r.get("reasoning") else note_r
                note_p = (
                    f"Duplicate episode match for S{s:02d}E{e:02d} "
                    f"(also matched by Track #{t_idx + 1}) — review both copies in Staging and discard the unwanted one."
                )
                if note_p not in (primary_r.get("reasoning") or ""):
                    primary_r["reasoning"] = f"{primary_r['reasoning']} | {note_p}" if primary_r.get("reasoning") else note_p
        else:
            ep_map[key] = (r, t_idx, dur)

    return results
