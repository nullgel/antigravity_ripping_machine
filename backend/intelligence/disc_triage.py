"""Deterministic safety guardrails around Pre-Transcode AI Disc Triage."""

from dataclasses import dataclass, field
import re
import statistics
from typing import Optional

from backend.intelligence.gemini_matcher import DiscTriageResult, TrackTriageDecision

_ENGLISH_MASTER_MPLS_RE = re.compile(r"^0*800\.mpls$", re.IGNORECASE)
_MPLS_NUMBER_RE = re.compile(r"^0*(\d+)\.mpls$", re.IGNORECASE)
_DISNEY_BRANCH_MPLS_RE = re.compile(r"^0*80\d\.mpls$", re.IGNORECASE)
_MULTI_FEATURE_TITLE_RE = re.compile(
    r"(?:\b(?:double|triple|quadruple)\s+feature\b|\b[2-9]\s*-?\s*(?:movie|film)\b|\btwo\s*-?\s*(?:movie|film)\b|\s[/+]\s)",
    re.IGNORECASE,
)


@dataclass
class TriagePlan:
    triage: Optional[DiscTriageResult] = None
    is_movie_disc: bool = False
    bypass_play_all: bool = False
    title_override: Optional[str] = None
    year_override: Optional[int] = None
    season_override: Optional[int] = None
    is_animated_override: Optional[bool] = None
    animation_style_override: Optional[str] = None
    confidence: float = 0.0
    skipped_extra_indices: set[int] = field(default_factory=set)
    ai_play_all_indices: set[int] = field(default_factory=set)
    track_decisions: dict[int, TrackTriageDecision] = field(default_factory=dict)
    duplicate_movie_indices: set[int] = field(default_factory=set)
    duplicate_movie_reasons: dict[int, str] = field(default_factory=dict)
    ambiguous_movie_clusters: list[list[int]] = field(default_factory=list)


def _is_english_master_mpls(source_file: Optional[str]) -> bool:
    return bool(source_file and _ENGLISH_MASTER_MPLS_RE.match(source_file.strip()))


def _mpls_number(source_file: Optional[str]) -> Optional[int]:
    if not source_file:
        return None
    m = _MPLS_NUMBER_RE.match(source_file.strip())
    return int(m.group(1)) if m else None


def _is_disney_branch_mpls(source_file: Optional[str]) -> bool:
    return bool(source_file and _DISNEY_BRANCH_MPLS_RE.match(source_file.strip()))


def _resolution_tier(track: dict) -> Optional[str]:
    h = int(track.get("video_height") or 0)
    w = int(track.get("video_width") or 0)
    if h >= 720 or w >= 1280:
        return "hd"
    if h > 0 or w > 0:
        return "sd"
    return None


def _tiers_compatible(tier_a: Optional[str], tier_b: Optional[str]) -> bool:
    return tier_a is None or tier_b is None or tier_a == tier_b


def pick_deterministic_movie_winner(cluster_tracks: list[dict]) -> tuple[dict, str]:
    """Selects the most likely English theatrical main-feature track from a duplicate movie cluster."""
    masters = [t for t in cluster_tracks if _is_english_master_mpls(t.get("source_file"))]
    if masters:
        winner = min(masters, key=lambda t: int(t.get("track_index") or 0))
        return winner, f"English master playlist {winner.get('source_file')}"

    durs = [int(t.get("duration_seconds") or 0) for t in cluster_tracks]
    max_dur = max(durs, default=0)
    longer_count = sum(1 for d in durs if abs(d - max_dur) <= 3)

    def _is_unique_shorter_credits(t: dict) -> bool:
        dur = int(t.get("duration_seconds") or 0)
        return longer_count >= 2 and 5 <= (max_dur - dur) <= 120

    def _size_of(t: dict) -> int:
        return int(t.get("video_bytes") or t.get("raw_size_bytes") or 0)

    def _has_eng_surround(t: dict) -> bool:
        if "has_english_surround" in t:
            return bool(t.get("has_english_surround"))
        return int(t.get("max_audio_channels") or 0) >= 6

    has_audio_signal = any(
        int(t.get("max_audio_channels") or 0) > 0
        or bool(t.get("has_lossless_audio"))
        or bool(t.get("has_english_surround"))
        for t in cluster_tracks
    )
    any_eng_surround = any(_has_eng_surround(t) for t in cluster_tracks)
    any_lossless = any(bool(t.get("has_lossless_audio")) for t in cluster_tracks)
    max_size = max((_size_of(t) for t in cluster_tracks), default=0)

    def _audio_rank(t: dict) -> tuple[int, int, int, int]:
        if not has_audio_signal:
            return (0, 0, 0, 0)
        no_eng_surround = (0 if _has_eng_surround(t) else 1) if any_eng_surround else 0
        no_lossless = (0 if t.get("has_lossless_audio") else 1) if any_lossless else 0
        neg_max_ch = -int(t.get("max_audio_channels") or 0)
        neg_audio_cnt = -int(t.get("audio_track_count") or 0)
        return (no_eng_surround, no_lossless, neg_max_ch, neg_audio_cnt)

    def _small_video_penalty(t: dict) -> int:
        sz = _size_of(t)
        if max_size > 0 and sz > 0 and ((max_size - sz) / max_size) >= 0.10:
            return 1
        return 0

    def _sort_key(t: dict) -> tuple:
        no_eng_surround, no_lossless, neg_max_ch, neg_audio_cnt = _audio_rank(t)
        src = str(t.get("source_file") or "")
        is_not_mpls = 0 if src.lower().endswith(".mpls") else 1
        ch = t.get("chapter_count")
        un_chaptered = 0 if (isinstance(ch, int) and not isinstance(ch, bool) and ch >= 5) else 1
        mpls_num = _mpls_number(src)
        mpls_rank = mpls_num if mpls_num is not None else 999999
        shorter_rank = 0 if _is_unique_shorter_credits(t) else 1
        return (
            no_eng_surround,
            no_lossless,
            neg_max_ch,
            neg_audio_cnt,
            _small_video_penalty(t),
            is_not_mpls,
            un_chaptered,
            mpls_rank,
            shorter_rank,
            int(t.get("track_index") or 0),
        )

    winner = min(cluster_tracks, key=_sort_key)
    others = [t for t in cluster_tracks if t is not winner]
    w_audio = _audio_rank(winner)
    if has_audio_signal and any(w_audio < _audio_rank(o) for o in others):
        audio_label = str(winner.get("audio_summary") or "").strip() or f"{int(winner.get('max_audio_channels') or 0)}ch"
        return winner, f"Primary audio priority ({audio_label})"
    w_small = _small_video_penalty(winner)
    if w_small == 0 and any(_small_video_penalty(o) == 1 for o in others):
        return winner, "Higher video bitrate/size main-feature priority"
    src = str(winner.get("source_file") or "")
    if _mpls_number(src) is not None:
        return winner, f"Playlist order priority ({src})"
    if _is_unique_shorter_credits(winner):
        return winner, "Shortest theatrical-credit cut among localized duplicates"
    return winner, "Lowest track index fallback"


def detect_movie_duplicate_tracks(
    track_durations: list[dict],
    skipped_extra_indices: set[int],
) -> tuple[set[int], dict[int, str], list[list[int]]]:
    """
    Detects redundant seamless-branching localized playlists and unchaptered partial segments on movie discs.
    Returns (duplicate_indices, duplicate_reasons, ambiguous_clusters).
    """
    candidates = [t for t in track_durations if t["track_index"] not in skipped_extra_indices]
    if len(candidates) < 2:
        return set(), {}, []

    def _ch_int(t: dict) -> Optional[int]:
        ch = t.get("chapter_count")
        if isinstance(ch, int) and not isinstance(ch, bool):
            return ch
        return None

    chaptered_features = [
        t for t in candidates
        if (int(t.get("duration_seconds") or 0) >= 3600) and (_ch_int(t) is not None and _ch_int(t) >= 5)
    ]

    dup_indices: set[int] = set()
    dup_reasons: dict[int, str] = {}

    # Pass 1: Unchaptered / partial feature segments (e.g. shared .m2ts middle segment alongside full .mpls feature)
    if chaptered_features:
        chaptered_set = {t["track_index"] for t in chaptered_features}
        for t in candidates:
            tidx = t["track_index"]
            if tidx in chaptered_set:
                continue
            dur = int(t.get("duration_seconds") or 0)
            if dur < 1800:
                continue
            t_segs = {str(s) for s in (t.get("segment_map") or []) if s}
            t_src = str(t.get("source_file") or "")
            t_tier = _resolution_tier(t)
            t_ch = _ch_int(t)

            seg_match = False
            if t_segs:
                for m in chaptered_features:
                    m_segs = {str(s) for s in (m.get("segment_map") or []) if s}
                    if m_segs and t_segs < m_segs:
                        seg_match = True
                        break
            if seg_match:
                dup_indices.add(tidx)
                dup_reasons[tidx] = "Partial feature segment (MakeMKV segments subset of main feature)"
                continue

            if t_src.lower().endswith(".m2ts") and any(
                str(m.get("source_file") or "").lower().endswith(".mpls")
                and 0.50 * int(m.get("duration_seconds") or 0) <= dur <= int(m.get("duration_seconds") or 0)
                for m in chaptered_features
            ):
                dup_indices.add(tidx)
                dup_reasons[tidx] = "Raw .m2ts feature segment duplicated by full .mpls playlist"
                continue

            matched_chaptered = next(
                (
                    m for m in chaptered_features
                    if _tiers_compatible(t_tier, _resolution_tier(m))
                    and 0.55 * int(m.get("duration_seconds") or 0) <= dur <= 1.02 * int(m.get("duration_seconds") or 0)
                ),
                None,
            )
            if t_ch == 0 and matched_chaptered is not None:
                m_dur = int(matched_chaptered.get("duration_seconds") or 0)
                dup_indices.add(tidx)
                if dur >= 0.98 * m_dur:
                    dup_reasons[tidx] = "Unchaptered raw stream duplicate of chaptered main feature"
                else:
                    dup_reasons[tidx] = "Unchaptered partial stream segment duplicated by chaptered main feature"

    # Pass 2: Localized seamless-branching movie clusters
    remaining = [
        t for t in candidates
        if t["track_index"] not in dup_indices and int(t.get("duration_seconds") or 0) >= 3600
    ]
    ambiguous_clusters: list[list[int]] = []

    if len(remaining) >= 2:
        n = len(remaining)
        adj: list[set[int]] = [set() for _ in range(n)]
        for i in range(n):
            a = remaining[i]
            a_dur = int(a.get("duration_seconds") or 0)
            a_tier = _resolution_tier(a)
            a_segs = {str(s) for s in (a.get("segment_map") or []) if s}
            a_src = a.get("source_file")
            a_ch = _ch_int(a)
            for j in range(i + 1, n):
                b = remaining[j]
                if not _tiers_compatible(a_tier, _resolution_tier(b)):
                    continue
                b_dur = int(b.get("duration_seconds") or 0)
                b_segs = {str(s) for s in (b.get("segment_map") or []) if s}
                b_src = b.get("source_file")
                b_ch = _ch_int(b)

                linked = False
                if a_segs and b_segs:
                    min_len = min(len(a_segs), len(b_segs))
                    if min_len > 0 and (len(a_segs & b_segs) / min_len) >= 0.50 and abs(a_dur - b_dur) <= 180:
                        linked = True
                if not linked and _is_disney_branch_mpls(a_src) and _is_disney_branch_mpls(b_src) and abs(a_dur - b_dur) <= 180:
                    linked = True
                if (
                    not linked
                    and a_ch is not None
                    and b_ch is not None
                    and a_ch >= 5
                    and b_ch >= 5
                    and abs(a_ch - b_ch) <= 1
                    and abs(a_dur - b_dur) <= 120
                ):
                    linked = True

                if linked:
                    adj[i].add(j)
                    adj[j].add(i)

        visited: set[int] = set()
        for start in range(n):
            if start in visited:
                continue
            stack = [start]
            comp_idxs: list[int] = []
            visited.add(start)
            while stack:
                cur = stack.pop()
                comp_idxs.append(cur)
                for nxt in adj[cur]:
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            if len(comp_idxs) < 2:
                continue

            cluster = [remaining[k] for k in comp_idxs]
            if any(_is_english_master_mpls(t.get("source_file")) for t in cluster):
                winner, _reason = pick_deterministic_movie_winner(cluster)
                w_name = winner.get("raw_filename") or f"track #{winner['track_index'] + 1}"
                w_src = winner.get("source_file") or "00800.mpls"
                for t in cluster:
                    if t["track_index"] != winner["track_index"]:
                        dup_indices.add(t["track_index"])
                        dup_reasons[t["track_index"]] = f"Localized alternate playlist of main feature ({w_name} / {w_src})"
            elif 2 <= len(cluster) <= 6:
                ambiguous_clusters.append(sorted(int(t["track_index"]) for t in cluster))

    if len(dup_indices) >= len(candidates):
        dup_indices.clear()
        dup_reasons.clear()

    return dup_indices, dup_reasons, ambiguous_clusters


def _is_corroborated_long_movie_extra(
    track: dict,
    decision: Optional[TrackTriageDecision],
    triage: DiscTriageResult,
    main_features: list[dict],
    max_dur: int,
    max_size: int,
) -> bool:
    """
    Allows a >=60m track on a single-movie disc (e.g. an 86m making-of documentary)
    to bypass the >=3600s protection guardrail ONLY when AI is highly confident it is
    an extra AND deterministic technical signals corroborate that it is not an alternate
    cut or second feature film.
    """
    if triage.confidence < 0.90:
        return False
    if decision is None or decision.role != "extra" or decision.confidence < 0.92:
        return False
    if _MULTI_FEATURE_TITLE_RE.search((triage.canonical_title or "").strip()):
        return False

    tidx = track["track_index"]
    dur = int(track.get("duration_seconds") or 0)
    raw_size = int(track.get("raw_size_bytes") or 0)
    if (max_dur > 0 and dur == max_dur) or (max_size > 0 and raw_size == max_size):
        return False
    if _is_english_master_mpls(track.get("source_file")):
        return False

    other_mains = [m for m in main_features if m["track_index"] != tidx]
    if not other_mains:
        return False

    # Never skip a track that shares seamless-branching segments with a main feature
    t_segs = {str(s) for s in (track.get("segment_map") or []) if s}
    if t_segs:
        for m in other_mains:
            m_segs = {str(s) for s in (m.get("segment_map") or []) if s}
            if m_segs and (t_segs & m_segs):
                return False

    primary_main = max(
        other_mains,
        key=lambda m: (int(m.get("duration_seconds") or 0), int(m.get("raw_size_bytes") or 0)),
    )
    main_dur = int(primary_main.get("duration_seconds") or 0)
    main_size = int(primary_main.get("raw_size_bytes") or 0)
    if main_dur <= 0:
        return False

    # Signal 1: SD documentary/extra on an HD/4K movie disc
    if _resolution_tier(track) == "sd" and _resolution_tier(primary_main) == "hd":
        return True

    # Signal 2: Substantially shorter & smaller non-surround / non-lossless documentary
    track_has_surround = bool(
        track.get("has_english_surround") or int(track.get("max_audio_channels") or 0) >= 6
    )
    track_has_lossless = bool(track.get("has_lossless_audio"))
    if track_has_surround or track_has_lossless:
        return False

    main_has_surround = bool(
        primary_main.get("has_english_surround") or int(primary_main.get("max_audio_channels") or 0) >= 6
    )
    main_has_lossless = bool(primary_main.get("has_lossless_audio"))
    track_audio_known = bool(
        int(track.get("max_audio_channels") or 0) > 0 or track_has_lossless or track_has_surround
    )
    audio_downgrade = bool(track_audio_known and (main_has_surround or main_has_lossless))

    if audio_downgrade:
        size_ok = main_size <= 0 or raw_size <= 0 or raw_size <= 0.70 * main_size
        return dur < 0.80 * main_dur and size_ok

    # No surround/lossless audio downgrade (e.g. mono/stereo classic film or unprobed audio):
    # require stricter duration & size gap
    return (
        dur < 0.75 * main_dur
        and main_size > 0
        and 0 < raw_size <= 0.60 * main_size
    )


def build_triage_plan(
    triage: Optional[DiscTriageResult],
    track_durations: list[dict],
    exclude_extras: bool = True,
    skip_play_all_tracks: bool = True,
    dedupe_movie_branches: bool = True,
) -> TriagePlan:
    """Builds a safe pre-transcode execution plan from AI disc triage output."""
    if triage is None or not track_durations or triage.confidence < 0.80:
        return TriagePlan(triage=triage)

    decisions_by_idx = {d.track_index: d for d in triage.tracks}
    tracks_by_idx = {t["track_index"]: t for t in track_durations}
    is_movie = triage.media_type == "movie"
    title_override = (triage.canonical_title or "").strip() or None

    style_val = getattr(triage, "animation_style", "unknown")
    anim_style = style_val if style_val in ("none", "2d", "3d_cgi") else None

    plan = TriagePlan(
        triage=triage,
        is_movie_disc=is_movie,
        bypass_play_all=is_movie,
        title_override=title_override,
        year_override=triage.year,
        season_override=None if is_movie else triage.season,
        is_animated_override=triage.is_animated,
        animation_style_override=anim_style,
        confidence=triage.confidence,
        track_decisions=decisions_by_idx,
    )

    if is_movie:
        if exclude_extras and triage.confidence >= 0.85:
            max_dur = max((t.get("duration_seconds") or 0) for t in track_durations)
            max_size = max((t.get("raw_size_bytes") or 0) for t in track_durations)
            confirmed_main_features = [
                t for t in track_durations
                if (
                    (dec := decisions_by_idx.get(t["track_index"])) is not None
                    and dec.role == "main_feature"
                    and dec.confidence >= 0.90
                    and ((t.get("duration_seconds") or 0) >= 3600 or (max_dur > 0 and (t.get("duration_seconds") or 0) == max_dur))
                )
            ]

            protected: set[int] = set()
            for t in track_durations:
                tidx = t["track_index"]
                dur = t.get("duration_seconds") or 0
                raw_size = t.get("raw_size_bytes") or 0
                dec = decisions_by_idx.get(tidx)

                if max_dur > 0 and dur == max_dur:
                    protected.add(tidx)
                if max_size > 0 and raw_size == max_size:
                    protected.add(tidx)
                if dur >= 3600 and not _is_corroborated_long_movie_extra(
                    t, dec, triage, confirmed_main_features, max_dur, max_size
                ):
                    protected.add(tidx)
                if dec and dec.role == "main_feature":
                    protected.add(tidx)

            for tidx in tracks_by_idx:
                dec = decisions_by_idx.get(tidx)
                if (
                    dec
                    and dec.role == "extra"
                    and dec.confidence >= 0.90
                    and tidx not in protected
                ):
                    plan.skipped_extra_indices.add(tidx)

            if len(plan.skipped_extra_indices) >= len(track_durations):
                plan.skipped_extra_indices.clear()

        if dedupe_movie_branches:
            dup_indices, dup_reasons, ambiguous = detect_movie_duplicate_tracks(
                track_durations,
                plan.skipped_extra_indices,
            )
            plan.duplicate_movie_indices = dup_indices
            plan.duplicate_movie_reasons = dup_reasons
            plan.ambiguous_movie_clusters = ambiguous

        return plan

    if triage.media_type == "tv":
        explicit_episodes = [
            t for t in track_durations
            if decisions_by_idx.get(t["track_index"]) is not None
            and decisions_by_idx[t["track_index"]].role == "episode"
        ]
        if explicit_episodes:
            episode_tracks = explicit_episodes
        else:
            episode_tracks = [
                t for t in track_durations
                if (
                    decisions_by_idx.get(t["track_index"]) is None
                    or decisions_by_idx[t["track_index"]].role not in ("extra", "play_all", "duplicate_cut")
                )
            ]

        ep_durs = [t["duration_seconds"] for t in episode_tracks if (t.get("duration_seconds") or 0) > 0]
        median_ep_dur = statistics.median(ep_durs) if ep_durs else 0.0

        if exclude_extras and triage.confidence >= 0.85 and len(episode_tracks) >= 1 and median_ep_dur > 0:
            for tidx, t in tracks_by_idx.items():
                dec = decisions_by_idx.get(tidx)
                dur = t.get("duration_seconds") or 0
                in_standard_band = 0.70 * median_ep_dur <= dur <= 1.30 * median_ep_dur
                in_twopart_band = 1.80 * median_ep_dur <= dur <= 2.25 * median_ep_dur
                if (
                    dec
                    and dec.role == "extra"
                    and dec.confidence >= 0.90
                    and not in_standard_band
                    and not in_twopart_band
                ):
                    plan.skipped_extra_indices.add(tidx)

            if len(plan.skipped_extra_indices) >= len(track_durations):
                plan.skipped_extra_indices.clear()

        if skip_play_all_tracks and triage.confidence >= 0.85 and len(episode_tracks) >= 2 and median_ep_dur > 0:
            for tidx, t in tracks_by_idx.items():
                dec = decisions_by_idx.get(tidx)
                dur = t.get("duration_seconds") or 0
                if (
                    dec
                    and dec.role == "play_all"
                    and dec.confidence >= 0.90
                    and dur >= 3600
                    and dur >= 1.8 * median_ep_dur
                ):
                    plan.ai_play_all_indices.add(tidx)

            if len(plan.skipped_extra_indices | plan.ai_play_all_indices) >= len(track_durations):
                plan.ai_play_all_indices.clear()
                if len(plan.skipped_extra_indices) >= len(track_durations):
                    plan.skipped_extra_indices.clear()

    return plan
