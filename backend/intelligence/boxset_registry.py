import json
import logging
import os
import re
import statistics
from pathlib import Path
from typing import Optional

logger = logging.getLogger("agrm.boxset_registry")


class BoxSetRegistry:
    """
    Manages declarative Box Set Disc Profiles for deterministic 1:1 mapping of
    commercial physical DVD box sets (e.g. Star Trek, Parks and Rec).
    Decoupled from core scraping heuristics to eliminate brittle offsets.
    """

    def __init__(self, data_dirs: Optional[list[Path]] = None):
        if data_dirs is None:
            base_dir = Path(__file__).parent.parent
            data_dirs = [
                base_dir / "data" / "boxsets",
                Path(os.getenv("AGRM_CONFIG_DIR", "/config")) / "boxsets",
                base_dir.parent / "config" / "boxsets"
            ]
        self.data_dirs = data_dirs
        self.profiles: list[dict] = []
        self.load_profiles()

    def load_profiles(self) -> None:
        """Loads all JSON box set profiles from configured search directories."""
        self.profiles = []
        seen_names = set()
        for d in self.data_dirs:
            if not d.exists() or not d.is_dir():
                continue
            for json_file in sorted(d.glob("*.json")):
                try:
                    with open(json_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    series_name = data.get("series_name")
                    if series_name and series_name not in seen_names:
                        self.profiles.append(data)
                        seen_names.add(series_name)
                        logger.debug("Loaded box set profile for '%s' from %s", series_name, json_file)
                except Exception as e:
                    logger.warning("Failed to load box set profile %s: %s", json_file, e)

    def match_disc(
        self,
        show_hint: str,
        raw_label: str,
        season: Optional[int] = None,
        disc_number: Optional[int] = None,
        disc_fingerprint: Optional[str] = None,
        _retry: bool = True
    ) -> Optional[tuple[dict, int, int]]:
        """
        Attempts to match a hardware fingerprint, volume label, or show hint against registered box set profiles.
        Returns (profile, season, disc_number) if matched, else None.
        """
        clean_hint = re.sub(r'[^A-Z0-9]', '', (show_hint or "").upper())
        clean_lbl = (raw_label or "").strip()
        clean_fp = (disc_fingerprint or "").strip().upper()

        if clean_fp:
            for profile in self.profiles:
                fp_overrides = profile.get("fingerprint_overrides") or {}
                override = next(
                    (ov for fp_key, ov in fp_overrides.items() if fp_key.strip().upper() == clean_fp),
                    None,
                )
                if isinstance(override, dict) and override.get("season") is not None and override.get("disc") is not None:
                    ov_s = int(override["season"])
                    ov_d = int(override["disc"])
                    seasons = profile.get("seasons", {})
                    if str(ov_s) in seasons and str(ov_d) in seasons[str(ov_s)]:
                        logger.info(
                            "Matched physical fingerprint override '%s' -> '%s' S%02d D%02d",
                            clean_fp, profile.get("series_name", ""), ov_s, ov_d
                        )
                        return profile, ov_s, ov_d

        for profile in self.profiles:
            series_name = profile.get("series_name", "")
            aliases = [re.sub(r'[^A-Z0-9]', '', a.upper()) for a in profile.get("aliases", [])]
            aliases.append(re.sub(r'[^A-Z0-9]', '', series_name.upper()))

            is_show_match = clean_hint and any(clean_hint == a or clean_hint.startswith(a) or a.startswith(clean_hint) for a in aliases)

            matched_s = season
            matched_d = disc_number

            # Check label patterns if season or disc unknown, or to confirm
            if clean_lbl:
                for pat in profile.get("label_patterns", []):
                    m = re.search(pat, clean_lbl, re.IGNORECASE)
                    if m:
                        groups = m.groups()
                        if len(groups) == 2:
                            matched_s = int(groups[0])
                            matched_d = int(groups[1])
                            is_show_match = True
                            break
                        elif len(groups) == 1:
                            # Single digit pattern like STNGD3, STNG4, NEXTGEN, or NEXTGEN2 (Season 1)
                            try:
                                matched_d = int(groups[0]) if groups[0] else 1
                                matched_s = 1
                            except ValueError:
                                matched_s = 1
                                matched_d = 1
                            is_show_match = True
                            break
                        else:
                            matched_s = matched_s or 1
                            matched_d = matched_d or 1
                            is_show_match = True
                            break

            if is_show_match and matched_s is not None and matched_d is not None:
                s_str = str(matched_s)
                d_str = str(matched_d)
                seasons = profile.get("seasons", {})
                if s_str in seasons and d_str in seasons[s_str]:
                    return profile, matched_s, matched_d
                # Cross-season/volume fallback: if disc number is unique to another season/volume of this show
                for alt_s, alt_discs in seasons.items():
                    if d_str in alt_discs:
                        try:
                            alt_s_int = int(alt_s)
                        except ValueError:
                            alt_s_int = matched_s
                        logger.info(
                            "Disc %s found under season/volume %s (label had %s) for '%s'",
                            d_str, alt_s, s_str, profile.get("series_name")
                        )
                        return profile, alt_s_int, matched_d

        if _retry:
            self.load_profiles()
            return self.match_disc(
                show_hint, raw_label, season, disc_number,
                disc_fingerprint=disc_fingerprint, _retry=False
            )

        return None

    def has_fingerprint_override(self, disc_fingerprint: Optional[str]) -> bool:
        """Returns True if any registered box set declares an override for disc_fingerprint."""
        clean_fp = (disc_fingerprint or "").strip().upper()
        if not clean_fp:
            return False
        for profile in self.profiles:
            fp_overrides = profile.get("fingerprint_overrides") or {}
            if any(k.strip().upper() == clean_fp for k in fp_overrides):
                return True
        return False

    def find_disc_by_fingerprint(
        self,
        show_hint: str,
        raw_label: str,
        tracks: list[dict],
        season: Optional[int] = None,
        disc_number: Optional[int] = None
    ) -> Optional[tuple[dict, int, int]]:
        """
        Resolves generic volume labels (e.g. PARKS_AND_RECREATION or DISC) to exact
        box set profile discs via track index structure and duration signatures.
        """
        if not tracks:
            return None

        clean_hint = re.sub(r'[^A-Z0-9]', '', (show_hint or "").upper())
        clean_lbl = re.sub(r'[^A-Z0-9]', '', (raw_label or "").upper())

        # 1. Identify candidate profiles
        candidate_profiles = []
        for profile in self.profiles:
            series_name = profile.get("series_name", "")
            aliases = [re.sub(r'[^A-Z0-9]', '', a.upper()) for a in profile.get("aliases", [])]
            aliases.append(re.sub(r'[^A-Z0-9]', '', series_name.upper()))

            if (clean_hint and any(clean_hint in a or a in clean_hint for a in aliases)) or \
               (clean_lbl and any(clean_lbl in a or a in clean_lbl for a in aliases)):
                candidate_profiles.append(profile)

        # If no profile matched label or hint, do not guess blindly across unrelated box sets
        # just because track indices happen to be a subset of another show's disc.
        if not candidate_profiles:
            return None

        rip_indices = [t.get("track_index") for t in tracks if t.get("track_index") is not None]
        rip_set = set(rip_indices)

        candidates = []
        for profile in candidate_profiles:
            seasons = profile.get("seasons", {})
            for s_str, discs in seasons.items():
                try:
                    s_val = int(s_str)
                except ValueError:
                    continue
                if season is not None and s_val != season:
                    continue

                for d_str, p_tracks in discs.items():
                    try:
                        d_val = int(d_str)
                    except ValueError:
                        continue
                    if disc_number is not None and d_val != disc_number:
                        continue

                    score = 0
                    p_indices = [t["index"] for t in p_tracks if "index" in t]
                    p_set = set(p_indices)

                    # Strategy A: Explicit track index matching
                    if p_indices and rip_indices:
                        if p_indices == sorted(rip_indices):
                            # Exact sequence & index match
                            score = 100
                        elif p_set == rip_set:
                            # Exact index set match
                            score = 95
                        elif p_set.issubset(rip_set) and len(p_set) >= 2:
                            # Subset match (rip has extra/bonus/unprofiled tracks)
                            score = 85 + (len(p_set) / max(len(rip_set), 1)) * 9
                        elif len(p_set.intersection(rip_set)) >= 3:
                            inter = len(p_set.intersection(rip_set))
                            if inter / len(p_set) >= 0.8:
                                score = 75 + (inter / max(len(p_set), len(rip_set))) * 10

                    # Strategy B: Duration signature matching (e.g. multi-part or feature episodes)
                    has_min_dur = any("min_duration" in t for t in p_tracks)
                    if has_min_dur and len(tracks) == len(p_tracks):
                        dur_match = True
                        for pt, rt in zip(p_tracks, tracks):
                            min_dur = pt.get("min_duration")
                            rt_dur = rt.get("duration_seconds", 0)
                            if min_dur and rt_dur < min_dur:
                                dur_match = False
                                break
                            if not min_dur and rt_dur > 4200:
                                dur_match = False
                                break
                        if dur_match:
                            score = max(score, 90)

                    # Strategy C: Unique track count signature within known season for an identified show
                    if season is not None and len(candidate_profiles) == 1 and len(tracks) == len(p_tracks) and len(tracks) > 0:
                        other_discs_same_count = sum(
                            1 for od_str, od_tracks in discs.items()
                            if od_str != d_str and len(od_tracks) == len(tracks)
                        )
                        if other_discs_same_count == 0:
                            score = max(score, 82)

                    if score >= 80:
                        candidates.append((score, profile, s_val, d_val))

        candidates.sort(key=lambda x: x[0], reverse=True)
        if not candidates:
            return None

        top_score, top_profile, top_s, top_d = candidates[0]
        # Ensure unambiguous winner if multiple candidates exist
        if len(candidates) == 1 or top_score > candidates[1][0]:
            logger.info(
                "Fingerprint matched generic label '%s' (hint: '%s') to %s S%02d Disc %02d (score: %.1f)",
                raw_label, show_hint, top_profile.get("series_name"), top_s, top_d, top_score
            )
            return top_profile, top_s, top_d

        logger.debug(
            "Fingerprint matching ambiguous for '%s' between %d discs (top score: %.1f)",
            raw_label, len(candidates), top_score
        )
        return None

    def map_tracks(
        self,
        show_hint: str,
        raw_label: str,
        season: Optional[int],
        disc_number: Optional[int],
        tracks: list[dict],
        disc_fingerprint: Optional[str] = None
    ) -> Optional[list[dict]]:
        """
        Applies verified box set track profile to tracks list.
        Returns mapped results dictionary list with confidence=1.0 if matched, else None.
        """
        match = self.match_disc(show_hint, raw_label, season, disc_number, disc_fingerprint=disc_fingerprint)
        if not match:
            # Fallback to track structure fingerprinting for generic volume labels
            match = self.find_disc_by_fingerprint(
                show_hint=show_hint,
                raw_label=raw_label,
                tracks=tracks,
                season=season,
                disc_number=disc_number
            )
        if not match:
            return None

        profile, s_num, d_num = match
        profile_tracks = profile.get("seasons", {}).get(str(s_num), {}).get(str(d_num), [])
        series_name = profile["series_name"]

        mapped_results = []
        # Sort tracks by track index or filename to ensure consistent ordering
        sorted_tracks = sorted(tracks, key=lambda t: t.get("track_index", 0))

        has_explicit_indices = any("index" in s for s in profile_tracks)

        for idx, track in enumerate(sorted_tracks):
            track_id = track.get("id") or f"t{idx+1:02d}"
            dur = track.get("duration_seconds", 0)
            t_idx = track.get("track_index")

            # Match spec by track_index if available to prevent misalignments when titles are skipped
            spec = None
            if t_idx is not None:
                spec = next((s for s in profile_tracks if s.get("index") == t_idx), None)
            if spec is None and not has_explicit_indices and idx < len(profile_tracks):
                spec = profile_tracks[idx]

            if spec is not None:
                ep = spec.get("episode")
                ep_season = spec.get("season", s_num)
                title = spec.get("title", f"Episode {ep}")
                sec_ep = spec.get("second_episode")
                sec_title = spec.get("second_title")
                is_extra = spec.get("is_extra", False) or (ep is None)

                # If track runtime is tiny (< 300s) on an expected full episode, flag as extra
                if dur > 0 and dur < 300 and not is_extra:
                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": series_name,
                        "canonical_season": ep_season,
                        "canonical_episode": None,
                        "canonical_title": f"Special Feature (Short Clip)",
                        "is_multi_segment": False,
                        "second_episode": None,
                        "second_title": None,
                        "confidence": 0.99,
                        "reasoning": f"Track duration ({dur}s) is too short for episode S{ep_season:02d}E{ep:02d}; classified as Special Feature",
                        "is_extra": True
                    })
                    continue

                mapped_results.append({
                    "track_id": track_id,
                    "canonical_show": series_name,
                    "canonical_season": ep_season,
                    "canonical_episode": ep,
                    "canonical_title": title,
                    "is_multi_segment": bool(sec_ep),
                    "second_episode": sec_ep,
                    "second_title": sec_title,
                    "confidence": 1.0,
                    "reasoning": f"Verified Box Set Profile: {series_name} S{ep_season:02d} Disc {d_num:02d} Track {t_idx if t_idx is not None else idx+1}",
                    "is_extra": is_extra
                })
            else:
                # Additional track beyond profile episode count or unprofiled track index
                if has_explicit_indices:
                    title = "Duplicate / Alternate Cut"
                    reasoning = f"Track #{t_idx if t_idx is not None else idx+1} is not in the verified boxset profile for Disc {d_num:02d} (unprofiled duplicate cut)"
                else:
                    title = f"Special Feature {idx + 1}"
                    reasoning = f"Bonus / extra track beyond episode track count on {series_name} S{s_num:02d} Disc {d_num:02d}"

                mapped_results.append({
                    "track_id": track_id,
                    "canonical_show": series_name,
                    "canonical_season": s_num,
                    "canonical_episode": None,
                    "canonical_title": title,
                    "is_multi_segment": False,
                    "second_episode": None,
                    "second_title": None,
                    "confidence": 0.99,
                    "reasoning": reasoning,
                    "is_extra": True
                })

        # Sanity-check durations so an alternate pressing with a leading warning reel
        # or shifted track layout cannot silently mislabel an entire disc off by one.
        track_dur_by_id = {
            (t.get("id") or f"t{i+1:02d}"): (t.get("duration_seconds") or 0)
            for i, t in enumerate(sorted_tracks)
        }
        single_ep_durs = [
            track_dur_by_id.get(m["track_id"], 0)
            for m in mapped_results
            if not m.get("is_extra")
            and not m.get("second_episode")
            and track_dur_by_id.get(m["track_id"], 0) > 0
        ]
        if len(single_ep_durs) >= 3:
            median_dur = statistics.median(single_ep_durs)
            if median_dur >= 400:
                for m in mapped_results:
                    if m.get("is_extra") or m.get("second_episode"):
                        continue
                    dur = track_dur_by_id.get(m["track_id"], 0)
                    if dur > 0 and dur < median_dur * 0.60 and (median_dur - dur) >= 180:
                        logger.warning(
                            "Rejecting box set profile '%s' S%02d D%02d: track %s duration %ds "
                            "is a severe outlier vs median episode runtime %.0fs (possible shifted pressing).",
                            series_name, s_num, d_num, m["track_id"], dur, median_dur,
                        )
                        return None
                has_short_ep_override = any(
                    m.get("is_extra") and "too short for episode" in (m.get("reasoning") or "").lower()
                    for m in mapped_results
                )
                has_full_trailing_extra = any(
                    m.get("is_extra") and track_dur_by_id.get(m["track_id"], 0) >= median_dur * 0.85
                    for m in mapped_results
                )
                if has_short_ep_override and has_full_trailing_extra:
                    logger.warning(
                        "Rejecting box set profile '%s' S%02d D%02d: short-clip episode override "
                        "with full-length extra track detected (possible shifted pressing).",
                        series_name, s_num, d_num,
                    )
                    return None

        logger.info(
            "Successfully mapped %d tracks using box set profile for '%s' S%02d D%02d",
            len(mapped_results), series_name, s_num, d_num
        )
        return mapped_results

    def get_chapter_splits(
        self,
        show_hint: str,
        raw_label: str,
        season: Optional[int] = None,
        disc_number: Optional[int] = None,
        disc_fingerprint: Optional[str] = None,
        episode: Optional[int] = None
    ) -> Optional[list[dict]]:
        """
        Returns list of chapter-split episode specifications if this disc is configured
        for lossless chapter splitting (e.g. single marathon track discs).
        """
        match = self.match_disc(show_hint, raw_label, season, disc_number, disc_fingerprint=disc_fingerprint)
        if not match:
            return None
        profile, s_num, d_num = match
        seasons_map = profile.get("seasons", {})
        profile_tracks = seasons_map.get(str(s_num), {}).get(str(d_num), [])

        if episode is not None:
            def _matches_episode(tracks_list: list[dict], vol_s: int) -> bool:
                return any(
                    t.get("episode") == episode
                    and (season is None or t.get("season", vol_s) == season)
                    for t in tracks_list
                )

            if not _matches_episode(profile_tracks, s_num):
                for cand_s_key, cand_discs in seasons_map.items():
                    try:
                        cand_s = int(cand_s_key)
                    except ValueError:
                        cand_s = s_num
                    for cand_tracks in cand_discs.values():
                        if _matches_episode(cand_tracks, cand_s) and any(
                            "chapters" in t or "chapter_range" in t for t in cand_tracks
                        ):
                            profile_tracks = cand_tracks
                            break

        splits = [t for t in profile_tracks if "chapters" in t or "chapter_range" in t]
        if splits:
            return splits
        return None
