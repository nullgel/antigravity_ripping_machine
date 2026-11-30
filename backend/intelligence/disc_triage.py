"""Deterministic safety guardrails around Pre-Transcode AI Disc Triage."""

from dataclasses import dataclass, field
import statistics
from typing import Optional

from backend.intelligence.gemini_matcher import DiscTriageResult, TrackTriageDecision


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


def build_triage_plan(
    triage: Optional[DiscTriageResult],
    track_durations: list[dict],
    exclude_extras: bool = True,
    skip_play_all_tracks: bool = True,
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
                if dur >= 3600:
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
