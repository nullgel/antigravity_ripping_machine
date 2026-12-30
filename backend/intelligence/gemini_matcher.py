import asyncio
import inspect
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Literal, Optional
from pydantic import BaseModel, Field

logger = logging.getLogger("agrm.gemini_matcher")


class TrackTriageDecision(BaseModel):
    track_index: int
    role: Literal["main_feature", "episode", "extra", "play_all", "duplicate_cut", "unknown"] = "unknown"
    title: str = ""
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    reasoning: str = ""

    model_config = {"extra": "allow"}


class DiscTriageResult(BaseModel):
    media_type: Literal["movie", "tv", "unknown"] = "unknown"
    canonical_title: str = ""
    year: Optional[int] = None
    season: Optional[int] = None
    is_animated: Optional[bool] = None
    animation_style: Literal["none", "2d", "3d_cgi", "unknown"] = "unknown"
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    reasoning: str = ""
    tracks: list[TrackTriageDecision] = Field(default_factory=list)

    model_config = {"extra": "allow"}


class IdentificationResult(BaseModel):
    track_id: Optional[str] = None
    show_title: str
    season: Optional[int] = None
    episode: Optional[int] = None
    episode_title: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    is_multi_segment: bool = False
    second_episode: Optional[int] = None
    second_title: Optional[str] = None
    media_type: str = "tv"
    year: Optional[int] = None
    reasoning: str = ""

    model_config = {"extra": "allow"}


class GeminiMatcher:
    def __init__(self, api_key: str, model_name: str = "gemini-flash-latest"):
        self.api_key = api_key
        self.model_name = model_name
        self.client = None

        if self.api_key:
            try:
                from google import genai
                self.client = genai.Client(api_key=self.api_key)
                logger.info("Initialized Google GenAI client with model: %s", self.model_name)
            except Exception as e:
                logger.warning("Failed to initialize google-genai, trying google.generativeai: %s", e)
                try:
                    import google.generativeai as legacy_genai
                    legacy_genai.configure(api_key=self.api_key)
                    self.legacy_model = legacy_genai.GenerativeModel(self.model_name)
                    logger.info("Initialized legacy google-generativeai client.")
                except Exception as e2:
                    logger.error("Could not initialize any Gemini client: %s", e2)

    @staticmethod
    def _load_image_parts(image_paths: Optional[list[Path]], max_images: int = 5) -> list[dict]:
        """Reads up to `max_images` existing image files into `{mime_type, data}` dicts."""
        parts: list[dict] = []
        for img_path in (image_paths or [])[:max_images]:
            p = Path(img_path)
            if p.exists():
                mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
                with open(p, "rb") as f:
                    parts.append({"mime_type": mime, "data": f.read()})
        return parts

    @staticmethod
    def _sanitize_raw_filename_for_prompt(raw_filename: Optional[str]) -> str:
        """Masks synthetic pre-match `SxxEyy` split filenames so Gemini won't treat guesses as ground truth."""
        if not raw_filename:
            return "Unknown"
        if re.search(r'(?:^|[_\-\s])s\d{1,2}e\d{1,3}(?:e\d{1,3})?(?=\.[a-z0-9]+$|$)', raw_filename, re.IGNORECASE):
            return "Split segment (pre-match placeholder filename omitted)"
        return raw_filename

    @staticmethod
    def _format_canonical_episodes(canonical_episodes: list[dict], season_hint: Optional[int]) -> str:
        """Formats canonical episode catalog without dropping late seasons on >120 episode series."""
        if not canonical_episodes:
            return "No official episode list available. Use your internal knowledge of this series or movie."

        capped = canonical_episodes[:1000]
        use_compact = len(capped) > 120
        lines = []
        for ep in capped:
            s_num = ep.get("season") or 0
            e_num = ep.get("episode") or 0
            title = ep.get("title") or ""
            runtime = ep.get("runtime") or 0
            if not use_compact or (season_hint is not None and ep.get("season") == season_hint):
                clean_summary = re.sub(r'<[^>]+>', '', ep.get("summary") or "").strip()
                if clean_summary:
                    lines.append(f"S{s_num:02d}E{e_num:02d}: '{title}' (Runtime: {runtime}m) - Summary: {clean_summary[:260]}")
                else:
                    lines.append(f"S{s_num:02d}E{e_num:02d}: '{title}' (Runtime: {runtime}m)")
            else:
                lines.append(f"S{s_num:02d}E{e_num:02d}: '{title}' ({runtime}m)")
        return "\n".join(lines)

    async def match_track(
        self,
        show_hint: str,
        season_hint: Optional[int],
        track_index: int,
        duration_seconds: int,
        subtitles_sample: str,
        title_card_images: list[Path],
        canonical_episodes: list[dict],
        raw_filename: Optional[str] = None,
        already_claimed_episodes: Optional[list[str]] = None,
        already_in_library: Optional[list[str]] = None,
        collision_context: Optional[str] = None,
    ) -> IdentificationResult:
        """
        Uses Gemini Vision + Text Multimodal capabilities to identify the exact episode or movie.
        """
        # If no Gemini API key configured, fail cleanly without corrupting track assignments
        if not self.api_key or (not self.client and not hasattr(self, "legacy_model")):
            raise ValueError("Gemini API key is not configured.")

        # Prepare episode options list
        canon_text = self._format_canonical_episodes(canonical_episodes, season_hint)
        safe_raw_filename = self._sanitize_raw_filename_for_prompt(raw_filename)

        claimed_block = ""
        if already_claimed_episodes:
            claimed_lines = "\n".join(f"- {item}" for item in already_claimed_episodes)
            claimed_block = (
                "\nEPISODES ALREADY CLAIMED BY SIBLING TRACKS ON THIS DISC "
                "(claimed items use the same 1-based Track #N numbering as Disc Track Position above — "
                "ONLY reuse a claimed episode if attached frames, title cards, or subtitle dialogue UNMISTAKABLY prove "
                "this track depicts the EXACT SAME episode cut/story as that sibling track. "
                "NEVER select an already-claimed episode based on track index/position alone — "
                "if the scenes, title card, or plot depict a DIFFERENT story, DO NOT reuse the claimed episode; "
                "select the distinct unclaimed episode from the catalog that matches this track, "
                "using neighboring Track # positions as a tiebreaker when clues are sparse):\n"
                f"{claimed_lines}\n"
            )

        library_block = ""
        if already_in_library:
            lib_lines = "\n".join(f"- {item}" for item in already_in_library)
            library_block = (
                "\nEPISODES ALREADY IN USER'S PLEX LIBRARY (NEGATIVE PRIOR):\n"
                f"{lib_lines}\n"
                "The user has ALREADY ripped and exported the episodes/seasons listed above to their Plex library. "
                "Unless the attached video frames, title cards, or subtitle dialogue UNMISTAKABLY prove this track is a re-rip "
                "of one of those episodes, strongly prefer matching to an UNOWNED season/episode from the catalog.\n"
            )

        collision_block = ""
        if collision_context:
            collision_block = f"\nDUPLICATE COLLISION RE-CHECK:\n{collision_context.strip()}\n"

        prompt = f"""
You are an expert media library identifier for Plex. Your job is to identify the EXACT title, media type, and episode/movie corresponding to a ripped video track.

CONTEXT:
- Likely Title / Series: {show_hint}
- Season Hint: {season_hint if season_hint else 'Unknown (or Movie)'}
- Raw MKV Filename: {safe_raw_filename}
- Disc Track Position: Track #{track_index + 1} (0-based index {track_index})
- Duration: {duration_seconds // 60} minutes ({duration_seconds}s)

CANONICAL EPISODES (IF TV SERIES):
{canon_text}
{claimed_block}{library_block}{collision_block}
SUBTITLE DIALOGUE SAMPLE:
\"\"\"
{(subtitles_sample or '')[:4000] if subtitles_sample else "No text subtitles available."}
\"\"\"

INSTRUCTIONS:
1. Carefully inspect the attached video frame images, character dialogue, and duration. Look for title cards, opening credit text, scene clues, and distinctive character dialogue lines.
   - IMPORTANT RECAP GUARD: Multi-part episodes often open with a 30-60s "Previously on..." recap of the prior part. Rely on later main-body frames (2-7m+) and post-opening dialogue rather than opening recap lines.
   - IMPORTANT FILENAME GUARD: Never trust SxxEyy numbers from filenames — split segments and DVD rips often carry arbitrary pre-match placeholder numbers. Rely strictly on title cards, opening credits, visual scenes, and subtitle dialogue.
   - NO-SUBTITLE / LOW-CLUE GUARD: If subtitles are unavailable, examine the early title-card frames carefully for episode title text and distinctive visual props/settings rather than guessing by process of elimination.
   - DVD TRACK ORDER TIEBREAKER: Commercial TV DVDs usually (though not always) store episodes in consecutive order on each disc. Never override clear dialogue or title-card evidence with track order, but use neighboring claimed tracks as a tiebreaker if a track's plot clues are sparse or ambiguous. Note: Track #1 on a multi-disc set is simply the first track on THIS disc (e.g., E07 or E08 on Disc 2), NOT necessarily Episode 1 of the season.
2. Determine whether this track is a Feature Film / Standalone Movie ('media_type': 'movie') or a Television Series Episode ('media_type': 'tv').
   - Standalone Movies (e.g. Close Encounters, Star Wars, Matrix, films):
     * Set "media_type": "movie"
     * Set "show_title": "<Full Movie Title>"
     * Set "episode_title": "<Full Movie Title>"
     * Set "year": <Release Year as integer, e.g. 1977>
     * Set "season": null, "episode": null
   - Television Episodes:
     * Set "media_type": "tv"
     * Set "show_title": "<Canonical Series Name>"
     * Set "season": <Season Number>
     * Set "episode": <Episode Number>
     * Set "episode_title": "<Canonical Episode Title>"
     * Set "year": <Series Premiere Year as integer, or null. DO NOT set the season or episode air year.>
   - Two-Segment / Split-Episode Cartoons (e.g. 11-minute segments combined in one ~22m track):
     * Set "is_multi_segment": true, "episode": <first ep>, "episode_title": "<first title>", "second_episode": <second ep>, "second_title": "<second title>".
   - Bonus Features / Extras (behind the scenes, deleted scenes, gag reel, trailer):
     * Set "episode": null, "second_episode": null, "episode_title": "Special Feature <N>" (or descriptive name like "Deleted Scenes").
   - "Play All" Compilation Tracks (duration > 70 minutes on a multi-episode TV disc containing all episodes back-to-back):
     * Set "episode": null, "second_episode": null, "episode_title": "Play All Compilation".
3. Set confidence high (0.95 to 1.0) if dialogue, credits, or frames confirm the title.
4. Output ONLY valid JSON matching this schema:
{{
  "media_type": "tv" | "movie",
  "show_title": "{show_hint}",
  "year": <int or null>,
  "season": <int or null>,
  "episode": <int or null>,
  "episode_title": "<string>",
  "confidence": <float 0.0 to 1.0>,
  "is_multi_segment": <bool>,
  "second_episode": <int or null>,
  "second_title": <string or null>,
  "reasoning": "<explain how title card, credits, raw filename, or dialogue confirms this match>"
}}
"""
        try:
            # Prepare up to 6 title-card/scene frames
            image_parts = self._load_image_parts(title_card_images, max_images=6)

            if self.client:
                # google-genai SDK
                contents = [prompt]
                for img in image_parts:
                    from google.genai import types
                    contents.append(types.Part.from_bytes(data=img["data"], mime_type=img["mime_type"]))

                # Retry primary model once before falling back if API hangs, errors, or returns empty/invalid JSON
                models_to_try = [self.model_name, self.model_name]
                alt_model = "gemini-3.8-flash" if "3.8" not in self.model_name else "gemini-3.6-flash"
                if alt_model not in models_to_try:
                    models_to_try.append(alt_model)

                last_err = None
                result = None
                for mod in models_to_try:
                    try:
                        res = await asyncio.wait_for(
                            asyncio.to_thread(
                                self.client.models.generate_content,
                                model=mod,
                                contents=contents,
                                config={
                                    "response_mime_type": "application/json",
                                    "thinking_config": {"thinking_budget": 2048},
                                },
                            ),
                            timeout=45.0,
                        )
                        response_text = (getattr(res, "text", None) or "").strip()
                        if not response_text:
                            raise ValueError("Empty response text returned from Gemini")
                        result = self._parse_identification_result(response_text)
                        break
                    except Exception as err:
                        err_msg = (
                            f"Gemini request timed out after 45s ({mod})"
                            if isinstance(err, asyncio.TimeoutError)
                            else (str(err) or type(err).__name__)
                        )
                        last_err = RuntimeError(err_msg) if isinstance(err, asyncio.TimeoutError) else err
                        logger.warning("Gemini model %s failed: %s, trying fallback...", mod, err_msg)
                        await asyncio.sleep(1.0)
                else:
                    raise last_err or RuntimeError("All Gemini models failed")
            elif hasattr(self, "legacy_model"):
                # legacy google.generativeai
                contents = [prompt]
                for img in image_parts:
                    contents.append({"mime_type": img["mime_type"], "data": img["data"]})
                res = await asyncio.wait_for(
                    asyncio.to_thread(self.legacy_model.generate_content, contents),
                    timeout=45.0,
                )
                response_text = (getattr(res, "text", None) or "").strip()
                if not response_text:
                    raise ValueError("Empty response text returned from Gemini")
                result = self._parse_identification_result(response_text)
            else:
                raise ValueError("Gemini API key is not configured.")

            has_multi_seasons = len({ep.get("season") for ep in (canonical_episodes or []) if ep.get("season")}) > 1
            if (
                result.media_type != "movie"
                and season_hint is not None
                and result.season is not None
                and result.season != season_hint
                and not has_multi_seasons
                and result.confidence < 0.90
            ):
                logger.warning(
                    "Clamping Gemini season %d to disc season_hint %d for track_index %d to maintain single-volume disc integrity",
                    result.season, season_hint, track_index,
                )
                result.season = season_hint

            logger.info("Gemini match: S%02dE%02d '%s' (Confidence: %.2f) - %s",
                        result.season or 0, result.episode or 0, result.episode_title, result.confidence, result.reasoning)
            return result

        except Exception as e:
            logger.error("Gemini episode matching failed: %s", str(e) or type(e).__name__)
            raise

    @staticmethod
    def _strip_markdown_json_fences(response_text: str) -> str:
        """Strips optional outer markdown code fences from a JSON model response."""
        cleaned_json = response_text.strip()
        if cleaned_json.startswith("```"):
            cleaned_json = cleaned_json.split("\n", 1)[1]
            if cleaned_json.endswith("```"):
                cleaned_json = cleaned_json.rsplit("```", 1)[0]
        return cleaned_json.strip()

    @staticmethod
    def _parse_disc_triage_result(response_text: str) -> DiscTriageResult:
        """Strips optional markdown fences and defensively normalizes DiscTriageResult JSON."""
        data = json.loads(GeminiMatcher._strip_markdown_json_fences(response_text))
        if isinstance(data, list):
            if not data:
                raise ValueError("Empty list returned from Gemini")
            data = data[0]

        raw_media = str(data.get("media_type") or "unknown").strip().lower()
        if raw_media in ("film", "feature", "movie"):
            data["media_type"] = "movie"
        elif raw_media in ("television", "series", "tv"):
            data["media_type"] = "tv"
        else:
            data["media_type"] = "unknown"

        try:
            conf_val = float(data.get("confidence", 0.0) or 0.0)
        except (TypeError, ValueError):
            conf_val = 0.0
        data["confidence"] = max(0.0, min(1.0, conf_val))

        role_aliases = {
            "main_feature": "main_feature",
            "feature": "main_feature",
            "movie": "main_feature",
            "main feature": "main_feature",
            "feature_film": "main_feature",
            "main": "main_feature",
            "episode": "episode",
            "tv_episode": "episode",
            "ep": "episode",
            "extra": "extra",
            "bonus": "extra",
            "featurette": "extra",
            "special_feature": "extra",
            "special feature": "extra",
            "bonus_feature": "extra",
            "behind_the_scenes": "extra",
            "deleted_scene": "extra",
            "deleted_scenes": "extra",
            "trailer": "extra",
            "interview": "extra",
            "commentary": "extra",
            "play_all": "play_all",
            "play all": "play_all",
            "compilation": "play_all",
            "marathon": "play_all",
            "duplicate_cut": "duplicate_cut",
            "duplicate": "duplicate_cut",
            "alternate_cut": "duplicate_cut",
            "alternate": "duplicate_cut",
        }
        norm_tracks = []
        for item in data.get("tracks") or []:
            if not isinstance(item, dict):
                continue
            raw_role = str(item.get("role") or "unknown").strip().lower()
            item["role"] = role_aliases.get(raw_role, "unknown")
            try:
                t_conf = float(item.get("confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                t_conf = 0.0
            item["confidence"] = max(0.0, min(1.0, t_conf))
            norm_tracks.append(item)
        style_aliases = {
            "none": "none",
            "live": "none",
            "live_action": "none",
            "live-action": "none",
            "live action": "none",
            "2d": "2d",
            "cel": "2d",
            "anime": "2d",
            "cartoon": "2d",
            "hand_drawn": "2d",
            "hand-drawn": "2d",
            "traditional": "2d",
            "3d": "3d_cgi",
            "cgi": "3d_cgi",
            "3d_cgi": "3d_cgi",
            "3d-cgi": "3d_cgi",
            "3d cgi": "3d_cgi",
            "pixar": "3d_cgi",
            "dreamworks": "3d_cgi",
        }
        raw_style = str(data.get("animation_style") or "unknown").strip().lower()
        norm_style = style_aliases.get(raw_style, "unknown")
        is_anim_val = data.get("is_animated")
        if norm_style in ("2d", "3d_cgi") and is_anim_val is None:
            data["is_animated"] = True
        elif norm_style == "none" and is_anim_val is None:
            data["is_animated"] = False
        elif norm_style == "unknown" and is_anim_val is False:
            norm_style = "none"
        data["animation_style"] = norm_style

        data["tracks"] = norm_tracks

        return DiscTriageResult(**data)

    @staticmethod
    def _describe_empty_gemini_response(res: Any) -> tuple[str, bool]:
        """Returns (message, is_safety_block) explaining why Gemini returned empty text."""
        reasons: list[str] = []
        pf = getattr(res, "prompt_feedback", None)
        block_reason = getattr(pf, "block_reason", None) if pf is not None else None
        if block_reason:
            reasons.append(f"block_reason={getattr(block_reason, 'name', block_reason)}")
        candidates = getattr(res, "candidates", None) or []
        if candidates:
            finish_reason = getattr(candidates[0], "finish_reason", None)
            if finish_reason:
                reasons.append(f"finish_reason={getattr(finish_reason, 'name', finish_reason)}")
        detail = f" ({', '.join(reasons)})" if reasons else ""
        detail_upper = detail.upper()
        is_safety = any(
            tok in detail_upper
            for tok in ("SAFETY", "PROHIBITED_CONTENT", "IMAGE_SAFETY", "BLOCKLIST")
        )
        return f"Empty response text returned from Gemini{detail}", is_safety

    async def triage_disc(
        self,
        disc_label: str,
        disc_type: str,
        tracks: list[dict],
        sample_images: Optional[list[Path]] = None,
        subtitles_sample: str = "",
    ) -> DiscTriageResult:
        """
        Performs a fast multimodal (metadata + optional keyframes/subtitles) Gemini disc triage pass
        right after ripping to classify Movie vs. TV, visual animation style (none / 2d / 3d_cgi),
        and bonus extras or Play-All tracks before transcoding starts.
        """
        if not self.api_key or (not self.client and not hasattr(self, "legacy_model")):
            raise ValueError("Gemini API key is not configured.")

        track_lines = []
        for t in tracks:
            tidx = t.get("track_index", 0)
            dur = int(t.get("duration_seconds") or 0)
            mins = dur // 60
            secs = dur % 60
            raw_fn = t.get("raw_filename") or "Unknown"
            res_str = t.get("resolution") or "unknown"
            raw_bytes = int(t.get("raw_size_bytes") or 0)
            size_str = f"{raw_bytes / (1024 * 1024):.1f} MB" if raw_bytes > 0 else "unknown"
            extra_meta = ""
            if t.get("chapter_count") is not None:
                extra_meta += f" | chapters={t.get('chapter_count')}"
            if t.get("audio_summary"):
                extra_meta += f" | audio={t.get('audio_summary')}"
            if t.get("source_file"):
                extra_meta += f" | source={t.get('source_file')}"
            track_lines.append(
                f"- track_index={tidx} | file='{raw_fn}' | duration={mins}m {secs}s ({dur}s) | resolution={res_str} | size={size_str}{extra_meta}"
            )
        tracks_block = "\n".join(track_lines) if track_lines else "- (no tracks)"

        subs_block = ""
        if subtitles_sample and subtitles_sample.strip():
            subs_block = f"""
SUBTITLE DIALOGUE SAMPLE (from primary track):
\"\"\"
{subtitles_sample.strip()[:1500]}
\"\"\"
"""

        image_parts = self._load_image_parts(sample_images, max_images=4)
        frames_note = (
            f"- Attached Preview Frames: {len(image_parts)} sample frames extracted across the main track — inspect these visually to determine live-action vs. 2D animation vs. 3D CGI, and read any title cards/characters."
            if image_parts
            else "- Attached Preview Frames: None available."
        )

        prompt = f"""
You are an optical disc analyzer for a Plex ripping pipeline. Classify this newly ripped disc using its metadata, track table, any attached preview video frames, and any subtitle sample so we choose the right transcoding profile (Live Action vs. 2D Animation vs. 3D CGI) and Movie vs. TV handling before transcoding begins.

DISC METADATA:
- Disc Volume Label: {disc_label}
- Disc Format: {disc_type}
{frames_note}
- Ripped Tracks:
{tracks_block}
{subs_block}
INSTRUCTIONS:
1. Determine "media_type": "movie", "tv", or "unknown".
   - Provide clean human-readable "canonical_title" (even if the disc volume label is generic like LOGICAL_VOLUME_ID — use the attached frames, subtitle dialogue, or volume label like "BTTF_UPB75" -> "Back to the Future", "DS9S1D1" -> "Star Trek: Deep Space Nine").
   - Provide release/premiere "year" (integer or null) and TV "season" (integer or null; MUST be null for movies).
2. Determine visual style for transcode profile selection:
   - "animation_style":
     * "none" -> Live-action film/TV (photographic real actors/sets, even if it has CGI VFX).
     * "2d" -> 2D hand-drawn cel animation, anime, or traditional 2D TV cartoons.
     * "3d_cgi" -> Fully 3D CGI animated films/shows (e.g. Pixar, DreamWorks, Illumination, Epic, Sinbad/CGI features).
     * "unknown" -> Only if you genuinely cannot tell from the images, subtitles, or title.
   - "is_animated": true if "2d" or "3d_cgi", false if "none", null if "unknown".
3. Classify every track by "track_index" into one of these exact "role" values:
   - Movie discs:
     * Full-length feature film(s), including theatrical/extended/director's cuts or a second feature film on a multi-movie/double-feature disc -> "main_feature". NEVER mark a movie feature film as "play_all".
     * Bonus extras — short featurettes, behind-the-scenes, deleted scenes, trailers, SD (480p/576p) extras on HD discs, or feature-length bonus documentaries / making-of films (e.g. a shorter 2.0 stereo documentary on a single-movie disc whose full-length main feature is already present) -> "extra".
   - TV discs:
     * Uniform-length episodes (including ~2x two-part episodes) -> "episode".
     * A single long track duplicating multiple individual episodes on the same disc -> "play_all" (ONLY when individual episodes are ALSO present; do NOT mark a single-file marathon disc with no separate episodes as "play_all").
     * Short behind-the-scenes, promos, or featurettes -> "extra".
     * Identical/duplicate title cuts -> "duplicate_cut".
   - If you are unsure about a track, use "role": "unknown" with low confidence so it is transcoded normally.
4. Set "confidence" (< 0.75 if you cannot confidently identify live-action vs. animation style or disc type).
5. Output ONLY valid JSON matching this schema:
{{
  "media_type": "movie" | "tv" | "unknown",
  "canonical_title": "<string>",
  "year": <int or null>,
  "season": <int or null>,
  "is_animated": <bool or null>,
  "animation_style": "none" | "2d" | "3d_cgi" | "unknown",
  "confidence": <float 0.0 to 1.0>,
  "reasoning": "<brief explanation referencing visual style / metadata>",
  "tracks": [
    {{
      "track_index": <int>,
      "role": "main_feature" | "episode" | "extra" | "play_all" | "duplicate_cut" | "unknown",
      "title": "<short descriptive title or empty string>",
      "confidence": <float 0.0 to 1.0>,
      "reasoning": "<brief reason>"
    }}
  ]
}}
"""
        try:
            if self.client:
                contents: list[Any] = [prompt]
                for img in image_parts:
                    from google.genai import types
                    contents.append(types.Part.from_bytes(data=img["data"], mime_type=img["mime_type"]))

                models_to_try = [self.model_name, self.model_name]
                alt_model = "gemini-3.8-flash" if "3.8" not in self.model_name else "gemini-3.6-flash"
                if alt_model not in models_to_try:
                    models_to_try.append(alt_model)

                last_err = None
                result = None
                for mod in models_to_try:
                    try:
                        res = await asyncio.wait_for(
                            asyncio.to_thread(
                                self.client.models.generate_content,
                                model=mod,
                                contents=contents,
                                config={
                                    "response_mime_type": "application/json",
                                    "thinking_config": {"thinking_budget": 1024},
                                },
                            ),
                            timeout=35.0,
                        )
                        response_text = (getattr(res, "text", None) or "").strip()
                        if not response_text:
                            msg, is_safety = self._describe_empty_gemini_response(res)
                            if is_safety:
                                raise ValueError(msg)
                            raise RuntimeError(msg)
                        result = self._parse_disc_triage_result(response_text)
                        break
                    except Exception as err:
                        err_msg = (
                            f"Gemini triage timed out after 35s ({mod})"
                            if isinstance(err, asyncio.TimeoutError)
                            else (str(err) or type(err).__name__)
                        )
                        last_err = RuntimeError(err_msg) if isinstance(err, asyncio.TimeoutError) else err
                        if isinstance(err, ValueError) and any(
                            tok in err_msg.upper()
                            for tok in ("SAFETY", "PROHIBITED_CONTENT", "IMAGE_SAFETY", "BLOCKLIST")
                        ):
                            logger.warning("Gemini triage model %s blocked by safety filter: %s", mod, err_msg)
                            raise last_err
                        logger.warning("Gemini triage model %s failed: %s, trying fallback...", mod, err_msg)
                        await asyncio.sleep(1.0)
                else:
                    raise last_err or RuntimeError("All Gemini models failed during triage")
            elif hasattr(self, "legacy_model"):
                legacy_contents: list[Any] = [prompt]
                for img in image_parts:
                    legacy_contents.append({"mime_type": img["mime_type"], "data": img["data"]})
                res = await asyncio.wait_for(
                    asyncio.to_thread(self.legacy_model.generate_content, legacy_contents),
                    timeout=35.0,
                )
                response_text = (getattr(res, "text", None) or "").strip()
                if not response_text:
                    msg, _is_safety = self._describe_empty_gemini_response(res)
                    raise ValueError(msg)
                result = self._parse_disc_triage_result(response_text)
            else:
                raise ValueError("Gemini API key is not configured.")

            logger.info(
                "Gemini disc triage for '%s': type=%s title='%s' anim=%s style=%s conf=%.2f frames=%d",
                disc_label, result.media_type, result.canonical_title,
                result.is_animated, result.animation_style, result.confidence, len(image_parts),
            )
            return result
        except Exception as e:
            logger.error("Gemini disc triage failed: %s", str(e) or type(e).__name__)
            raise

    async def select_english_feature_track(
        self,
        movie_title: str,
        candidates: list[dict],
    ) -> Optional[tuple[int, float, str]]:
        """
        Compares sample title-card / opening-credit frames from localized seamless-branching
        movie playlists and returns (track_index, confidence, reasoning) for the English release.
        """
        if not self.api_key or (not self.client and not hasattr(self, "legacy_model")):
            return None

        valid_candidates = [c for c in candidates[:6] if isinstance(c, dict) and "track_index" in c]
        if len(valid_candidates) < 2:
            return None

        candidate_media: list[tuple[dict, list[dict]]] = []
        valid_indices: set[int] = set()
        for cand in valid_candidates:
            tidx = int(cand["track_index"])
            valid_indices.add(tidx)
            img_paths = [Path(p) for p in (cand.get("image_paths") or []) if p]
            parts = self._load_image_parts(img_paths, max_images=2)
            if parts:
                candidate_media.append((cand, parts))

        if not candidate_media:
            return None

        cand_lines = []
        for idx, (cand, _) in enumerate(candidate_media, start=1):
            tidx = int(cand["track_index"])
            dur = int(cand.get("duration_seconds") or 0)
            src = cand.get("source_file") or "unknown"
            line_parts = [
                f"Candidate {idx}: track_index={tidx}",
                f"file='{cand.get('raw_filename') or tidx}'",
                f"duration={dur // 60}m {dur % 60}s ({dur}s)",
                f"source={src}",
            ]
            size_bytes = int(cand.get("video_bytes") or cand.get("raw_size_bytes") or 0)
            if size_bytes > 0:
                line_parts.append(f"size={size_bytes / (1024 ** 3):.2f} GB")
            audio_summary = str(cand.get("audio_summary") or "").strip()
            audio_cnt = int(cand.get("audio_track_count") or 0)
            if audio_summary or audio_cnt > 0:
                label = f"audio=[{audio_summary}]" if audio_summary else "audio=[]"
                if audio_cnt > 0:
                    label += f" ({audio_cnt} track(s))"
                line_parts.append(label)
            v_cnt = int(cand.get("video_stream_count") or 0)
            if v_cnt > 1:
                line_parts.append(f"video_streams={v_cnt} (possible PiP)")
            cand_lines.append("- " + " | ".join(line_parts))

        prompt = f"""
You are selecting the true English theatrical main-feature track on a multi-playlist / multi-angle Blu-ray disc for '{movie_title}'.
Studios commonly place parallel same-length playlists on the same disc:
- Studio Ghibli/anime full-length storyboard or animatic angles alongside the finished theatrical animation.
- Picture-in-Picture (PiP), behind-the-scenes overlays, video commentary, or stereo-only alternate playlists alongside the main 5.1/7.1 feature.
- Localized title-card / opening-credit playlists (e.g., English "BRAVE" vs French "REBELLE" vs Spanish "VALIENTE").

CANDIDATE TRACKS (each followed in order by its sample frame(s)):
{chr(10).join(cand_lines)}

INSTRUCTIONS (evaluate in priority order):
1. **Finished theatrical film vs bonus/alternate video**: Reject any track showing storyboard sketches, animatics, rough pencil drawings, Picture-in-Picture overlays, behind-the-scenes boxes, or video commentary. Select the clean, finished theatrical movie.
2. **English theatrical version vs localized alternate playlists**: If multiple clean theatrical tracks show different on-screen title cards or credits (e.g., English vs French/Spanish), select the **English** theatrical version.
3. **Primary surround/lossless audio & full-bitrate video**: If frames across clean theatrical tracks look visually identical, select the track with **primary surround/lossless audio** (e.g., 5.1/7.1 TrueHD, DTS-HD MA, or 5.1 AC-3/DTS over 2.0 Stereo-only or commentary-only audio) and higher bitrate/file size.
4. Only set `"selected_track_index": null` and `confidence < 0.75` if all candidates are truly indistinguishable in both frames and metadata.
5. Output ONLY valid JSON:
{{
  "selected_track_index": <int or null>,
  "confidence": <float 0.0 to 1.0>,
  "reasoning": "<brief explanation referencing the winning frame/content and/or audio/size metadata>"
}}
"""
        def _frame_label(cand_dict: dict, frame_pos: int, total_frames: int) -> str:
            tidx_val = int(cand_dict["track_index"])
            fname = cand_dict.get("raw_filename") or ""
            if total_frames >= 2:
                kind = "Opening frame" if frame_pos == 0 else "Mid-film frame"
                return f"{kind} for track_index={tidx_val} ({fname}):"
            return f"Frame for track_index={tidx_val} ({fname}):"

        try:
            if self.client:
                from google.genai import types
                contents: list[Any] = [prompt]
                for cand, imgs in candidate_media:
                    for f_pos, img in enumerate(imgs):
                        contents.append(_frame_label(cand, f_pos, len(imgs)))
                        contents.append(types.Part.from_bytes(data=img["data"], mime_type=img["mime_type"]))

                res = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.client.models.generate_content,
                        model=self.model_name,
                        contents=contents,
                        config={
                            "response_mime_type": "application/json",
                            "thinking_config": {"thinking_budget": 1024},
                        },
                    ),
                    timeout=25.0,
                )
            elif hasattr(self, "legacy_model"):
                legacy_contents: list[Any] = [prompt]
                for cand, imgs in candidate_media:
                    for f_pos, img in enumerate(imgs):
                        legacy_contents.append(_frame_label(cand, f_pos, len(imgs)))
                        legacy_contents.append({"mime_type": img["mime_type"], "data": img["data"]})
                res = await asyncio.wait_for(
                    asyncio.to_thread(self.legacy_model.generate_content, legacy_contents),
                    timeout=25.0,
                )
            else:
                return None

            response_text = (getattr(res, "text", None) or "").strip()
            if not response_text:
                return None
            data = json.loads(self._strip_markdown_json_fences(response_text))
            if isinstance(data, list):
                data = data[0] if data else {}
            sel_raw = data.get("selected_track_index")
            if sel_raw is None:
                return None
            sel_idx = int(sel_raw)
            conf = max(0.0, min(1.0, float(data.get("confidence", 0.0) or 0.0)))
            reason = str(data.get("reasoning") or "Visual title-card inspection").strip()
            if sel_idx not in valid_indices or conf < 0.75:
                return None
            return sel_idx, conf, reason
        except Exception as err:
            logger.debug("Visual English-feature selection skipped for '%s': %s", movie_title, err)
            return None

    @staticmethod
    def _parse_identification_result(response_text: str) -> IdentificationResult:
        """Strips optional markdown code fences and parses Gemini JSON into IdentificationResult."""
        data = json.loads(GeminiMatcher._strip_markdown_json_fences(response_text))
        if isinstance(data, list):
            if not data:
                raise ValueError("Empty list returned from Gemini")
            data = data[0]
        return IdentificationResult(**data)

    async def match_tracks_batch(
        self,
        show_hint: str,
        season_hint: Optional[int],
        tracks: list[dict],
        canonical_episodes: list[dict],
        progress_callback: Optional[Callable[[int, int, Optional[IdentificationResult]], Any]] = None,
        initial_claimed_episodes: Optional[list[str]] = None,
        catalog_resolver: Optional[Callable[[str], Any]] = None,
        already_in_library: Optional[list[str]] = None,
    ) -> list[IdentificationResult]:
        """
        Identifies each track individually with Gemini (attaching all title-card/scene frames and
        4,000 chars of subtitle dialogue per track) while accumulating claimed episodes for context
        and reporting per-track progress via progress_callback(done, total, result).
        """
        if not tracks:
            return []

        if not self.api_key or (not self.client and not hasattr(self, "legacy_model")):
            raise ValueError("Gemini API key is not configured.")

        results: list[IdentificationResult] = []
        already_claimed: list[str] = list(initial_claimed_episodes or [])
        active_episodes: list[dict] = list(canonical_episodes or [])
        active_show_hint: str = show_hint
        catalog_resolved_once = False
        total_tracks = len(tracks)
        last_err: Optional[Exception] = None

        for idx, t in enumerate(tracks):
            tid = t.get("track_id") or t.get("id")
            tidx = t.get("track_index", idx)
            dur = t.get("duration_seconds", 0)
            raw_fn = t.get("raw_filename") or None
            subtitles = t.get("subtitles_sample") or ""

            images = list(t.get("title_card_images") or [])
            thumb = t.get("thumbnail_path")
            if not images and thumb and Path(thumb).exists():
                images = [Path(thumb)]
            norm_images = [Path(p) for p in images if isinstance(p, (str, Path))]

            res: Optional[IdentificationResult] = None
            try:
                res = await self.match_track(
                    show_hint=active_show_hint,
                    season_hint=season_hint,
                    track_index=tidx,
                    duration_seconds=dur,
                    subtitles_sample=subtitles,
                    title_card_images=norm_images,
                    canonical_episodes=active_episodes,
                    raw_filename=raw_fn,
                    already_claimed_episodes=already_claimed,
                    already_in_library=already_in_library,
                )
                res.track_id = tid
                results.append(res)

                if (
                    not active_episodes
                    and not catalog_resolved_once
                    and catalog_resolver is not None
                    and res.media_type == "tv"
                    and res.show_title
                    and len(res.show_title.strip()) >= 3
                ):
                    catalog_resolved_once = True
                    discovered_show = res.show_title.strip()
                    try:
                        resolved = catalog_resolver(discovered_show)
                        if inspect.isawaitable(resolved):
                            resolved = await resolved
                        if resolved:
                            active_episodes = list(resolved)
                            active_show_hint = discovered_show
                            logger.info(
                                "Dynamically loaded %d canonical episode(s) for '%s' after Track #%d.",
                                len(active_episodes), active_show_hint, tidx + 1,
                            )
                    except Exception as cat_err:
                        logger.debug("Dynamic catalog lookup failed for '%s': %s", discovered_show, cat_err)

                if res.episode is not None:
                    s_num = res.season or season_hint or 1
                    ep_label = f"S{s_num:02d}E{res.episode:02d}"
                    if res.second_episode:
                        ep_label += f"-E{res.second_episode:02d}"
                    raw_reason = (res.reasoning or "").split("| Duplicate episode match")[0].strip()
                    snippet = re.sub(r'\s+', ' ', raw_reason)[:120].strip()
                    claimed_entry = f"{ep_label}: '{res.episode_title}' (Track #{tidx+1}"
                    claimed_entry += f" — {snippet})" if snippet else ")"
                    already_claimed.append(claimed_entry)
            except Exception as track_err:
                last_err = track_err
                logger.warning(
                    "Gemini per-track match failed for %s after retries (%s); skipping track and preserving existing assignment.",
                    tid, track_err,
                )

            if progress_callback:
                cb_ret = progress_callback(idx + 1, total_tracks, res)
                if inspect.isawaitable(cb_ret):
                    await cb_ret

        if not results and last_err is not None:
            raise last_err

        logger.info("Gemini per-track matched %d/%d track(s) for '%s'.", len(results), total_tracks, show_hint)
        return results

    async def reconcile_disc_assignments(
        self,
        show_hint: str,
        season_hint: Optional[int],
        disc_label: str,
        tracks: list[dict],
        initial_results: list[IdentificationResult],
        canonical_episodes: list[dict],
        anomalies: Optional[list[str]] = None,
        already_in_library: Optional[list[str]] = None,
    ) -> list[IdentificationResult]:
        """
        Reviews all initial per-track matches on a TV disc holistically against the episode
        catalog to resolve duplicate collisions, arc confusion, and off-by-one cascades.
        """
        if not initial_results or not self.api_key or (not self.client and not hasattr(self, "legacy_model")):
            return initial_results

        track_by_id = {
            (t.get("track_id") or t.get("id")): t
            for t in tracks
            if (t.get("track_id") or t.get("id"))
        }

        paired: list[tuple[int, dict, IdentificationResult]] = []
        for pos, res in enumerate(initial_results):
            tid = getattr(res, "track_id", None)
            t_in = track_by_id.get(tid) if tid else None
            if t_in is None and pos < len(tracks):
                t_in = tracks[pos]
            t_in = t_in or {}
            tidx = int(t_in.get("track_index", pos))
            paired.append((tidx, t_in, res))

        paired.sort(key=lambda item: item[0])

        track_blocks = []
        for tidx, t_in, res in paired:
            tid = getattr(res, "track_id", None) or t_in.get("track_id") or t_in.get("id") or f"idx_{tidx}"
            dur = int(t_in.get("duration_seconds") or 0)
            raw_fn = self._sanitize_raw_filename_for_prompt(t_in.get("raw_filename"))
            if getattr(res, "media_type", "tv") == "movie":
                cur_tag = "Movie"
            elif getattr(res, "episode", None) is not None:
                s_num = int(getattr(res, "season", None) or season_hint or 1)
                cur_tag = f"S{s_num:02d}E{int(res.episode):02d}"
                if getattr(res, "second_episode", None) is not None:
                    cur_tag += f"-E{int(res.second_episode):02d}"
            else:
                cur_tag = "Extra / Unassigned"
            conf = float(getattr(res, "confidence", 0.0) or 0.0)
            reason = re.sub(r"\s+", " ", str(getattr(res, "reasoning", "") or "")).strip()[:220]
            subs = re.sub(r"\s+", " ", str(t_in.get("subtitles_sample") or "")).strip()[:900]
            track_blocks.append(
                f"- track_id='{tid}' | Track #{tidx + 1} | file='{raw_fn}' | duration={dur // 60}m {dur % 60}s ({dur}s)\n"
                f"  Initial Match: {cur_tag} '{getattr(res, 'episode_title', '')}' (conf={conf:.2f})\n"
                f"  Initial Reasoning: {reason or 'None'}\n"
                f"  Dialogue Excerpt: {subs or 'No dialogue available.'}"
            )

        canon_text = self._format_canonical_episodes(canonical_episodes, season_hint)
        anomaly_block = ""
        if anomalies:
            anomaly_lines = "\n".join(f"- {a}" for a in anomalies)
            anomaly_block = f"\nDETECTED ANOMALIES TO RESOLVE:\n{anomaly_lines}\n"

        library_block = ""
        if already_in_library:
            lib_lines = "\n".join(f"- {item}" for item in already_in_library)
            library_block = f"\nEPISODES ALREADY IN USER'S PLEX LIBRARY OR STAGING:\n{lib_lines}\n"

        # Prioritize up to 4 suspect tracks for direct visual frame verification
        tv_paired: list[tuple[int, dict, IdentificationResult, int, int, str, str]] = []
        for tidx, t_in, res in paired:
            if getattr(res, "media_type", "tv") == "movie" or getattr(res, "episode", None) is None:
                continue
            tid = str(getattr(res, "track_id", None) or t_in.get("track_id") or t_in.get("id") or f"idx_{tidx}")
            s_num = int(getattr(res, "season", None) or season_hint or 1)
            ep_num = int(res.episode)
            cur_tag = f"S{s_num:02d}E{ep_num:02d}"
            if getattr(res, "second_episode", None) is not None:
                cur_tag += f"-E{int(res.second_episode):02d}"
            tv_paired.append((tidx, t_in, res, s_num, ep_num, tid, cur_tag))

        suspect_order: list[str] = []
        suspect_seen: set[str] = set()

        def _mark_suspect(tid_val: str) -> None:
            if tid_val and tid_val not in suspect_seen:
                suspect_seen.add(tid_val)
                suspect_order.append(tid_val)

        # 1) Sequence-jump outliers on single-season discs
        if len({item[3] for item in tv_paired}) == 1 and len(tv_paired) >= 3:
            for item in tv_paired:
                others = [o for o in tv_paired if o is not item]
                other_eps: set[int] = set()
                for o in others:
                    other_eps.add(o[4])
                    if getattr(o[2], "second_episode", None) is not None:
                        other_eps.add(int(o[2].second_episode))
                if len(others) < 2 or not other_eps:
                    continue
                o_min, o_max = min(other_eps), max(other_eps)
                e_ep = item[4]
                dist = (o_min - e_ep) if e_ep < o_min else ((e_ep - o_max) if e_ep > o_max else 0)
                if dist >= 3 and (o_max - o_min) <= len(other_eps) + 2:
                    _mark_suspect(item[5])

        # 2) Duplicate episode collisions
        ep_counts: dict[tuple[int, int], int] = {}
        for item in tv_paired:
            ep_counts[(item[3], item[4])] = ep_counts.get((item[3], item[4]), 0) + 1
        for item in tv_paired:
            if ep_counts.get((item[3], item[4]), 0) >= 2:
                _mark_suspect(item[5])

        # 3) Tracks explicitly referenced in anomaly strings
        anomaly_texts = [str(a) for a in (anomalies or []) if a]
        if anomaly_texts:
            for tidx, t_in, res, _s, _e, tid, _tag in tv_paired:
                track_marker = f"Track #{tidx + 1}"
                if any(track_marker in txt or tid in txt for txt in anomaly_texts):
                    _mark_suspect(tid)

        tv_by_tid = {item[5]: item for item in tv_paired}
        suspect_visuals: list[tuple[str, int, str, str, list[dict[str, Any]]]] = []
        for tid in suspect_order[:4]:
            tidx, t_in, res, _s, _e, _tid, cur_tag = tv_by_tid[tid]
            img_paths: list[Any] = list(t_in.get("title_card_images") or [])
            if not img_paths and t_in.get("thumbnail_path"):
                img_paths = [t_in["thumbnail_path"]]
            if not img_paths:
                continue
            img_parts = self._load_image_parts(img_paths, max_images=4)
            if img_parts:
                suspect_visuals.append((tid, tidx, cur_tag, str(getattr(res, "episode_title", "") or ""), img_parts))

        visual_note = (
            "\nVISUAL VERIFICATION: Direct video frames for the suspect track(s) are attached below after this prompt. "
            "Inspect those attached frames directly against the candidate episode plots instead of blindly trusting the initial reasoning summary.\n"
            if suspect_visuals
            else ""
        )

        prompt = f"""
You are auditing and reconciling ALL ripped tracks on a single TV DVD/Blu-ray disc as a complete set for Plex.

DISC CONTEXT:
- Series: {show_hint}
- Disc Label: {disc_label}
- Season Hint: {season_hint if season_hint is not None else 'Auto / Unknown'}
{anomaly_block}{library_block}{visual_note}
CANONICAL EPISODE CATALOG:
{canon_text}

ALL TRACKS ON THIS DISC (in physical disc track order):
{chr(10).join(track_blocks)}

RECONCILIATION INSTRUCTIONS:
1. Review all tracks together against the Canonical Episode Catalog. Commercial TV DVDs almost always store distinct consecutive episodes in order on each disc.
2. When two equal-length tracks with different dialogue/scenes were initially assigned the same `SxxEyy` while an adjacent episode in the season sequence is missing, resolve the collision into an accurate 1-to-1 assignment (ONLY keep duplicate `SxxEyy` if two tracks genuinely depict the exact same episode/cut).
3. Watch carefully for:
   - Serialized arc overlap where Episode k introduces/pitches an event or visits a location that gives Episode k+1 its title (check which track matches the full plot of Episode k vs Episode k+1).
   - Off-by-one cascades where one early collision shifted subsequent tracks by +1 or -1.
   - Edge/sequence-jump outliers & callback props: Track #1 on Disc 2/3 of a multi-disc set is NOT Episode 1 of the season. If 4-5 tracks form a tight consecutive block (e.g., E09-E13) while one track jumped 3+ episodes away (e.g., E01 while E08 is missing), re-verify that suspect track's attached visual frames directly against the missing adjacent episode (e.g., E08) and watch for recurring callback props/gags from earlier episodes.
   - Sequence outliers where most tracks on the disc are unowned consecutive episodes from one season, while a single track was assigned to an episode already in Plex/staging or breaking the sequence (e.g., E03 -> E17 -> E05): carefully re-evaluate that track against the missing slot at its position.
   - Clues in the track's dialogue excerpt, initial reasoning, and any attached suspect-track visual frames (when present, trust the actual attached frames over a potentially mistaken initial reasoning summary!).
4. Preserve tracks that are already correct, genuine extras (`"episode": null`), or movies unchanged. Return an assignment entry for EVERY `track_id` listed above.
5. Output ONLY valid JSON matching this schema:
{{
  "assignments": [
    {{
      "track_id": "<exact track_id>",
      "season": <int or null>,
      "episode": <int or null>,
      "episode_title": "<canonical title>",
      "second_episode": <int or null>,
      "second_title": "<string or null>",
      "confidence": <float 0.0 to 1.0>,
      "reasoning": "<concise holistic explanation>"
    }}
  ]
}}
"""

        try:
            response_text = ""
            if self.client:
                contents: list[Any] = [prompt]
                if suspect_visuals:
                    from google.genai import types
                    for tid, tidx, cur_tag, ep_title, img_parts in suspect_visuals:
                        contents.append(
                            f"\nVISUAL FRAMES FOR SUSPECT TRACK track_id='{tid}' "
                            f"(Track #{tidx + 1}, initially matched as {cur_tag} '{ep_title}'):"
                        )
                        for img in img_parts:
                            contents.append(types.Part.from_bytes(data=img["data"], mime_type=img["mime_type"]))

                models_to_try = [self.model_name]
                alt_model = "gemini-3.8-flash" if "3.8" not in self.model_name else "gemini-3.6-flash"
                if alt_model not in models_to_try:
                    models_to_try.append(alt_model)

                last_err: Optional[Exception] = None
                for mod in models_to_try:
                    try:
                        res = await asyncio.wait_for(
                            asyncio.to_thread(
                                self.client.models.generate_content,
                                model=mod,
                                contents=contents,
                                config={
                                    "response_mime_type": "application/json",
                                    "thinking_config": {"thinking_budget": 2048},
                                },
                            ),
                            timeout=45.0,
                        )
                        response_text = (getattr(res, "text", None) or "").strip()
                        if response_text:
                            break
                        raise ValueError("Empty response text returned from Gemini")
                    except Exception as err:
                        last_err = err
                        logger.warning("Gemini disc reconciliation failed on %s: %s", mod, err)
                        await asyncio.sleep(1.0)
                else:
                    raise last_err or RuntimeError("All Gemini models failed during disc reconciliation")
            elif hasattr(self, "legacy_model"):
                legacy_contents: list[Any] = [prompt]
                for tid, tidx, cur_tag, ep_title, img_parts in suspect_visuals:
                    legacy_contents.append(
                        f"\nVISUAL FRAMES FOR SUSPECT TRACK track_id='{tid}' "
                        f"(Track #{tidx + 1}, initially matched as {cur_tag} '{ep_title}'):"
                    )
                    for img in img_parts:
                        legacy_contents.append({"mime_type": img["mime_type"], "data": img["data"]})
                res = await asyncio.wait_for(
                    asyncio.to_thread(self.legacy_model.generate_content, legacy_contents),
                    timeout=45.0,
                )
                response_text = (getattr(res, "text", None) or "").strip()
            else:
                return initial_results

            if not response_text:
                return initial_results

            payload = json.loads(self._strip_markdown_json_fences(response_text))
            if isinstance(payload, list):
                assignments = payload
            elif isinstance(payload, dict):
                assignments = payload.get("assignments") or payload.get("tracks") or []
            else:
                return initial_results

            updates_by_tid = {
                str(item.get("track_id")): item
                for item in assignments
                if isinstance(item, dict) and item.get("track_id")
            }
            if not updates_by_tid:
                return initial_results

            reconciled: list[IdentificationResult] = []
            for res in initial_results:
                tid = getattr(res, "track_id", None)
                upd = updates_by_tid.get(str(tid)) if tid else None
                if upd is None or getattr(res, "media_type", "tv") == "movie":
                    reconciled.append(res)
                    continue

                new_season = upd.get("season", res.season)
                new_episode = upd.get("episode", res.episode)
                new_sec_ep = upd.get("second_episode", res.second_episode)
                old_key = (res.season, res.episode, res.second_episode)
                new_key = (new_season, new_episode, new_sec_ep)

                new_res = res.model_copy()
                if upd.get("season") is not None:
                    new_res.season = int(upd["season"])
                new_res.episode = int(new_episode) if new_episode is not None else None
                if new_episode is None:
                    new_res.second_episode = None
                    new_res.second_title = None
                    new_res.is_multi_segment = False
                elif "second_episode" in upd:
                    new_res.second_episode = int(new_sec_ep) if new_sec_ep is not None else None
                    new_res.second_title = upd.get("second_title")
                    new_res.is_multi_segment = new_res.second_episode is not None

                if upd.get("episode_title"):
                    new_res.episode_title = str(upd["episode_title"]).strip()
                if upd.get("confidence") is not None:
                    try:
                        new_res.confidence = max(0.0, min(1.0, float(upd["confidence"])))
                    except (TypeError, ValueError):
                        pass

                upd_reason = str(upd.get("reasoning") or "").strip()
                if old_key != new_key:
                    base_reason = upd_reason or str(res.reasoning or "").strip()
                    if "[Disc Reconciliation]" not in base_reason:
                        base_reason = f"{base_reason} [Disc Reconciliation]".strip()
                    new_res.reasoning = base_reason
                elif upd_reason:
                    new_res.reasoning = upd_reason

                reconciled.append(new_res)

            return reconciled
        except Exception as err:
            logger.warning("Disc reconciliation pass failed for '%s' (%s); keeping initial matches.", disc_label, err)
            return initial_results

import time

_MODEL_CACHE: dict[str, tuple[float, list[dict]]] = {}
_MODEL_CACHE_TTL = 600.0  # 10 minutes

DEFAULT_GEMINI_MODELS = [
    {"id": "gemini-4-hydrogen", "name": "gemini-4-hydrogen", "display_name": "Gemini 4 Hydrogen (Fastest & Recommended)", "is_recommended": True},
    {"id": "gemini-3.8-flash", "name": "gemini-3.8-flash", "display_name": "Gemini 3.8 Flash", "is_recommended": True},
    {"id": "gemini-3.7-flash", "name": "gemini-3.7-flash", "display_name": "Gemini 3.7 Flash", "is_recommended": True},
    {"id": "gemini-3.6-flash", "name": "gemini-3.6-flash", "display_name": "Gemini 3.6 Flash (Fast & Accurate)", "is_recommended": True},
    {"id": "gemini-3.5-flash", "name": "gemini-3.5-flash", "display_name": "Gemini 3.5 Flash", "is_recommended": False},
    {"id": "gemini-2.5-flash", "name": "gemini-2.5-flash", "display_name": "Gemini 2.5 Flash", "is_recommended": True},
    {"id": "gemini-2.5-pro", "name": "gemini-2.5-pro", "display_name": "Gemini 2.5 Pro (Deep Reasoning)", "is_recommended": False},
    {"id": "gemini-flash-latest", "name": "gemini-flash-latest", "display_name": "Gemini Flash Latest", "is_recommended": True},
]


def fetch_available_gemini_models(api_key: Optional[str] = None, force_refresh: bool = False) -> list[dict]:
    """
    Dynamically queries Google GenAI for all available multimodal content generation models.
    Falls back to a curated default list if no key is provided or if network fails.
    """
    key = (api_key or "").strip()
    if not key:
        return DEFAULT_GEMINI_MODELS

    cache_key = key[:12]
    now = time.time()
    if not force_refresh and cache_key in _MODEL_CACHE:
        cached_time, cached_models = _MODEL_CACHE[cache_key]
        if now - cached_time < _MODEL_CACHE_TTL:
            return cached_models

    discovered = []
    try:
        from google import genai
        client = genai.Client(api_key=key)
        for m in client.models.list():
            raw_name = getattr(m, "name", "") or ""
            name = raw_name.removeprefix("models/")
            actions = getattr(m, "supported_actions", []) or []
            if "generateContent" not in actions:
                continue
            if "gemini" not in name.lower():
                continue
            lower = name.lower()
            if any(x in lower for x in ["embedding", "tts", "robotics", "computer-use", "live-translate", "preview-tts", "image", "transcribe"]):
                continue

            disp = getattr(m, "display_name", "") or name
            desc = getattr(m, "description", "") or None
            is_rec = bool(("flash" in lower and "lite" not in lower) or "hydrogen" in lower)
            discovered.append({
                "id": name,
                "name": name,
                "display_name": disp if disp != name else name,
                "description": desc,
                "is_recommended": is_rec
            })
    except Exception as e:
        logger.warning("Could not dynamically query Gemini models with genai.Client: %s", e)
        try:
            import google.generativeai as legacy_genai
            legacy_genai.configure(api_key=key)
            for m in legacy_genai.list_models():
                raw_name = getattr(m, "name", "") or ""
                name = raw_name.removeprefix("models/")
                methods = getattr(m, "supported_generation_methods", []) or []
                if "generateContent" not in methods:
                    continue
                if "gemini" not in name.lower():
                    continue
                lower = name.lower()
                if any(x in lower for x in ["embedding", "tts", "robotics", "computer-use", "live-translate", "preview-tts", "image", "transcribe"]):
                    continue
                disp = getattr(m, "display_name", "") or name
                desc = getattr(m, "description", "") or None
                is_rec = bool(("flash" in lower and "lite" not in lower) or "hydrogen" in lower)
                discovered.append({
                    "id": name,
                    "name": name,
                    "display_name": disp if disp != name else name,
                    "description": desc,
                    "is_recommended": is_rec
                })
        except Exception as e2:
            logger.warning("Could not dynamically query Gemini models with legacy client: %s", e2)

    if not discovered:
        return DEFAULT_GEMINI_MODELS

    def sort_key(item):
        name = item["id"].lower()
        m = re.search(r'gemini-(\d+(?:\.\d+)?)', name)
        version = float(m.group(1)) if m else 0.0
        is_flash = ("flash" in name and "lite" not in name) or ("hydrogen" in name)
        is_pro = "pro" in name or "carbon" in name or "argon" in name
        tier = 0
        if is_flash:
            tier = 3
        elif is_pro:
            tier = 2
        elif "latest" in name:
            tier = 1
        return (tier, version, name)

    discovered.sort(key=sort_key, reverse=True)
    _MODEL_CACHE[cache_key] = (now, discovered)
    return discovered


