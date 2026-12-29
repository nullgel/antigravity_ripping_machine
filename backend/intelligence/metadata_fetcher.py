import asyncio
import difflib
import html
import inspect
import logging
import re
from typing import Any, Callable, Optional
from urllib.parse import quote
import httpx

logger = logging.getLogger("agrm.metadata_fetcher")


class MetadataFetcher:
    """
    Fetches canonical TV and Movie metadata using TVMaze and TMDB APIs.
    Includes deterministic DVD order & runtime heuristic mapping for optical discs.
    """
    def __init__(self, tmdb_api_key: Optional[str] = None):
        self.tmdb_api_key = (tmdb_api_key or "").strip() or None
        self.client = httpx.AsyncClient(timeout=15.0)
        self._cache: dict[str, dict] = {}
        self._movie_cache: dict[tuple[str, Optional[int]], dict] = {}
        self._log_callback: Optional[Callable[[str, str], Any]] = None
        try:
            from backend.intelligence.boxset_registry import BoxSetRegistry
            self.boxset_registry = BoxSetRegistry()
        except Exception as e:
            logger.warning("Could not initialize BoxSetRegistry: %s", e)
            self.boxset_registry = None

    def set_tmdb_api_key(self, api_key: Optional[str]) -> None:
        """Updates the optional TMDB API key / Bearer token and invalidates metadata caches."""
        self.tmdb_api_key = (api_key or "").strip() or None
        self._cache.clear()
        self._movie_cache.clear()

    async def _tmdb_get(
        self,
        path: str,
        query_params: Optional[dict[str, str]] = None,
    ) -> Optional[dict]:
        """Performs an authenticated TMDB v3 GET (supporting v3 api_key or v4 Bearer JWT)."""
        key = (self.tmdb_api_key or "").strip()
        if not key:
            return None

        params_list: list[tuple[str, str]] = []
        headers: dict[str, str] = {}
        if key.startswith("eyJ") and "." in key:
            headers["Authorization"] = f"Bearer {key}"
        else:
            params_list.append(("api_key", key))

        for k, v in (query_params or {}).items():
            if v is not None and str(v) != "":
                params_list.append((str(k), str(v)))

        qs = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params_list)
        url = f"https://api.themoviedb.org/3{path}"
        if qs:
            url = f"{url}?{qs}"

        res = await self.client.get(url, headers=headers or None, timeout=10.0)
        if res.status_code != 200:
            return None
        return res.json()

    async def validate_tmdb_api_key(self, api_key: Optional[str] = None) -> dict:
        """Validates a TMDB v3 API key or v4 Bearer Read Access Token via `/3/authentication`."""
        key = (api_key if api_key is not None else self.tmdb_api_key or "").strip()
        if not key:
            return {
                "valid": False,
                "auth_type": None,
                "message": "Enter a TMDB API key or Read Access Token to test.",
            }

        is_v4 = key.startswith("eyJ") and "." in key
        auth_type = "v4_bearer" if is_v4 else "v3_api_key"
        headers = {"Authorization": f"Bearer {key}"} if is_v4 else None
        url = (
            "https://api.themoviedb.org/3/authentication"
            if is_v4
            else f"https://api.themoviedb.org/3/authentication?api_key={quote(key, safe='')}"
        )
        try:
            res = await self.client.get(url, headers=headers, timeout=8.0)
            payload: dict = {}
            try:
                parsed = res.json()
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:
                payload = {}

            if res.status_code == 200 and payload.get("success") is not False:
                msg = (
                    "TMDB v4 Read Access Token verified."
                    if is_v4
                    else "TMDB v3 API Key verified."
                )
                return {"valid": True, "auth_type": auth_type, "message": msg}

            status_msg = str(payload.get("status_message") or "").strip()
            return {
                "valid": False,
                "auth_type": auth_type,
                "message": status_msg or f"TMDB rejected key (HTTP {res.status_code}).",
            }
        except Exception as exc:
            return {
                "valid": False,
                "auth_type": auth_type,
                "message": f"Could not reach TMDB: {exc}",
            }

    def set_log_callback(self, callback: Optional[Callable[[str, str], Any]]) -> None:
        """Sets an optional callback(text, level) for UI activity logging during AI lookups."""
        self._log_callback = callback

    async def _emit_log(self, text: str, level: str = "ai") -> None:
        cb = getattr(self, "_log_callback", None)
        if not cb:
            return
        try:
            res = cb(text, level)
            if inspect.isawaitable(res):
                await res
        except Exception:
            pass

    async def close(self):
        await self.client.aclose()

    KNOWN_ALIASES = {
        "STNG": "Star Trek: The Next Generation",
        "TNG": "Star Trek: The Next Generation",
        "NEXTGEN": "Star Trek: The Next Generation",
        "DS9": "Star Trek: Deep Space Nine",
        "VOY": "Star Trek: Voyager",
        "VOYAGER": "Star Trek: Voyager",
        "ENT": "Star Trek: Enterprise",
        "SG1": "Stargate SG-1",
        "B5": "Babylon 5",
        "BSG": "Battlestar Galactica",
        "XFILES": "The X-Files",
        "ROCKO": "Rockos Modern Life",
        "ROCKOSMODERNLIFE": "Rockos Modern Life",
        "ROCKOMODERNLIFE": "Rockos Modern Life",
        "ZIM": "Invader Zim",
        "INVADERZIM": "Invader Zim",
        "DRKATZ": "Dr. Katz, Professional Therapist",
        "KATZ": "Dr. Katz, Professional Therapist",
        "HOMEMOVIES": "Home Movies",
        "THECRITIC": "The Critic",
        "CRITIC": "The Critic",
        "SPONGEBOB": "SpongeBob SquarePants",
        "RUGRATS": "Rugrats",
        "ANIMANIACS": "Animaniacs",
        "FUTURAMA": "Futurama",
        "SIMPSONS": "The Simpsons",
        "PARKSANDREC": "Parks and Recreation",
        "COMMUNITY": "Community",
        "SEINFELD": "Seinfeld",
        "SOUTHPARK": "South Park",
        "FAMILYGUY": "Family Guy",
        "BOBSBURGERS": "Bob's Burgers",
        "KINGOFTHEHILL": "King of the Hill",
        "ARCHER": "Archer",
        "HEYARNOLD": "Hey Arnold!",
        "RENANDSTIMPY": "The Ren & Stimpy Show",
        "RENSTIMPY": "The Ren & Stimpy Show",
        "ANGRYBEAVERS": "The Angry Beavers",
        "ARM": "Aaahh!!! Real Monsters",
        "AAAHHREALMONSTERS": "Aaahh!!! Real Monsters",
        "REALMONSTERS": "Aaahh!!! Real Monsters",
        "DOUG": "Doug",
        "AVATAR": "Avatar: The Last Airbender",
        "AVATARAIRBENDER": "Avatar: The Last Airbender",
        "AIRBENDER": "Avatar: The Last Airbender",
        "ATLA": "Avatar: The Last Airbender",
        "KORRA": "The Legend of Korra",
        "LOK": "The Legend of Korra",
    }

    def clean_disc_title(self, raw_label: str) -> tuple[str, Optional[int], Optional[int]]:
        """
        Parses volume label like 'STNGD3', 'NEXTGEN2', 'STNGS2D1', 'ROCKOSMODERNLIFE_S3D2',
        'AVATAR_AIRBENDER_BK1VOL1', 'AVATAR_B1_V4', 'AVATAR_BK1_VOL3', 'ROCKO_SEASON_4_DISC_1',
        or 'FUTURAMA_VOLUME_6_DISC_1' into (show_title, season, disc_number).
        """
        # Strip trailing title set / authoring codes when preceded by parenthetical (e.g. "The Critic (Disc 2)-D1")
        raw_clean = re.sub(r'(\(.*?\))[\s\-_]+[A-Za-z]\d*$', r'\1', raw_label).strip()
        cleaned = raw_clean.replace("_", " ").strip()
        season = None
        disc_number = None

        # Protect leading aliases that contain digits (e.g. DS9, B5, SG1) before compound/season
        # parsing so embedded letter+digit sequences like 'S9' or 'B5' aren't parsed as season/book numbers.
        alias_prefix = ""
        digit_aliases = sorted(
            (a for a in self.KNOWN_ALIASES if any(ch.isdigit() for ch in a)),
            key=len,
            reverse=True,
        )
        for alias in digit_aliases:
            m_alias = re.match(
                rf'^({re.escape(alias)})(?:$|[\s_\-]+|(?=(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?|DISC|D|V|PT|PART)\s*\d))',
                cleaned,
                re.IGNORECASE,
            )
            if m_alias:
                alias_prefix = m_alias.group(1)
                cleaned = cleaned[m_alias.end():].strip()
                break

        # Check compound pattern: Season/Book token + Disc/Volume token
        # Matches e.g. STNGS2D1, TNGS01D05, ROCKOSMODERNLIFE_S3D2, FUTURAMA_VOLUME_6_DISC_1,
        # AVATAR_AIRBENDER_BK1VOL1, AVATAR_BK1_VOL3, AVATAR_B1_V4, AVATAR_BK1_VOL5, PARKS_AND_REC_S02D03
        compound_target = cleaned if alias_prefix else raw_label
        compound_prefix_sep = r'(?:^|[\s_]+|(?<=[A-Za-z0-9]))' if alias_prefix else r'(?:[\s_]+|(?<=[A-Za-z0-9]))'
        m_compound = re.search(
            rf'^(.*?){compound_prefix_sep}'
            r'(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?)[\s_]?(\d+)'
            r'[\s_]*(?:DISC|D|VOL(?:UME)?|V|PT|PART)[\s_]?(\d+)$',
            compound_target,
            re.IGNORECASE
        )
        if m_compound:
            prefix = m_compound.group(1).replace("_", " ").strip()
            season = int(m_compound.group(2))
            disc_number = int(m_compound.group(3))
            cleaned = f"{alias_prefix} {prefix}".strip() if alias_prefix else prefix
        else:
            # 1. Season/Book extraction: S1, S02, SEASON 3, SEASON_4, BOOK 1, BK1, VOL 6, VOLUME 7
            m_season = re.search(
                r'(?:\b|(?<=[A-Za-z]))(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?)[\s_]?(\d+)(?:\b|(?=[A-Za-z]))',
                cleaned,
                re.IGNORECASE
            )
            if m_season:
                season = int(m_season.group(1))
                cleaned = cleaned[:m_season.start()] + ' ' + cleaned[m_season.end():]

            # 2. Disc/Volume extraction: D1, D01, DISC 1, DISC_02, VOL 2, V4, PT 2, PART 2
            disc_matches = list(re.finditer(
                r'(?:\b|(?<=[A-Za-z]))(DISC|D|VOL(?:UME)?|V|PT|PART)[\s_]?(\d+)\b',
                cleaned,
                re.IGNORECASE
            ))
            if disc_matches:
                # Prefer explicit DISC/D token when combined with Part/Vol (e.g. "S3 Part2 Disc1" -> disc 1)
                preferred = [m for m in disc_matches if m.group(1).upper() in ("DISC", "D")]
                disc_number = int((preferred[-1] if preferred else disc_matches[-1]).group(2))
                for m_disc in reversed(disc_matches):
                    cleaned = cleaned[:m_disc.start()] + ' ' + cleaned[m_disc.end():]
            else:
                # Trailing digits: e.g. STNG1, NEXTGEN2, or SHOW_TITLE 1
                m_full_token = re.search(r'^([A-Za-z]+)(\d+)$', cleaned)
                if m_full_token:
                    cleaned = m_full_token.group(1)
                    disc_number = int(m_full_token.group(2))
                else:
                    m_trail = re.search(r'^(.*?)(?:[\s_]+)(\d+)$', cleaned)
                    if m_trail:
                        cleaned = m_trail.group(1)
                        disc_number = int(m_trail.group(2))
                    else:
                        # Attached trailing disc digit(s) on multi-word underscore labels (e.g. REN_AND_STIMPY1 -> 1)
                        full_norm_key = re.sub(r'[^A-Z0-9]', '', cleaned.upper())
                        if full_norm_key not in self.KNOWN_ALIASES:
                            m_attached = re.search(r'^([A-Za-z][A-Za-z\s]+?[A-Za-z])(\d{1,2})$', cleaned)
                            if m_attached:
                                cleaned = m_attached.group(1)
                                disc_number = int(m_attached.group(2))

            if alias_prefix:
                cleaned = f"{alias_prefix} {cleaned}".strip()

        # Strip empty parentheses/brackets left behind after removing Disc/Season
        cleaned = re.sub(r'[\(\[\{]\s*[\)\]\}]', '', cleaned)
        # Strip trailing/leading punctuation
        cleaned = re.sub(r'^[\s\-_:,]+|[\s\-_:,]+$', '', cleaned)
        # Strip boxset/collection noise words
        cleaned = re.sub(r'\b(?:BOXSET|BOX[\s_]?SET|COLLECTION|COMPLETE)\b', '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        norm_key = re.sub(r'[^A-Z0-9]', '', cleaned.upper())

        # Check known aliases
        show_title = None
        for alias, full in self.KNOWN_ALIASES.items():
            if norm_key == alias or norm_key.startswith(alias):
                show_title = full
                break

        if not show_title:
            # Insert spaces before capital letters if fused camelCase (e.g. RockosModernLife -> Rockos Modern Life)
            spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', cleaned)
            # Insert space after DR/DOC prefix if fused (e.g. DRKATZ -> DR KATZ)
            spaced = re.sub(r'^(DR|DOC)([A-Z]+)$', r'\1 \2', spaced, flags=re.IGNORECASE)
            show_title = spaced.title()

        # If season is unspecified but disc_number is found, default to season 1
        if season is None and disc_number is not None:
            season = 1

        return show_title, season, disc_number

    def _normalize_episodes(self, raw_episodes: list[dict]) -> list[dict]:
        """
        Collapses syndicated two-part broadcast splits (e.g. duplicate titles or Part 1/Part 2)
        into single canonical episodes matching standard DVD release order and TMDB/Plex.
        """
        by_season: dict[int, list[dict]] = {}
        for ep in raw_episodes:
            by_season.setdefault(ep.get("season", 1), []).append(ep)

        normalized = []
        for s, s_eps in by_season.items():
            collapsed_season = []
            i = 0
            while i < len(s_eps):
                curr = s_eps[i]
                if i + 1 < len(s_eps):
                    nxt = s_eps[i + 1]
                    c_title = curr.get("title", "").strip()
                    n_title = nxt.get("title", "").strip()
                    patt = r'[\s,\-_(\[]+(?:(?:part|pt)[\s.:_-]*)?[12iIvV\d]+[\s)\]]*$'
                    base_c = re.sub(patt, '', c_title, flags=re.IGNORECASE).rstrip(' :,-_').strip()
                    base_n = re.sub(patt, '', n_title, flags=re.IGNORECASE).rstrip(' :,-_').strip()

                    is_same_split = (
                        c_title.lower() == n_title.lower() or
                        (bool(base_c) and base_c.lower() == base_n.lower())
                    )
                    # Only collapse Season 1 pilot two-parters (e.g. Caretaker, Encounter at Farpoint)
                    if is_same_split and s == 1 and i == 0:
                        display_title = base_c if base_c else c_title
                        collapsed_season.append({
                            "season": curr["season"],
                            "episode": len(collapsed_season) + 1,
                            "title": display_title,
                            "summary": curr.get("summary") or "",
                            "runtime": (curr.get("runtime") or 0) + (nxt.get("runtime") or 0)
                        })
                        i += 2
                        continue

                collapsed_season.append({
                    "season": curr["season"],
                    "episode": len(collapsed_season) + 1,
                    "title": curr.get("title") or "",
                    "summary": curr.get("summary") or "",
                    "runtime": curr.get("runtime") or 0
                })
                i += 1
            normalized.extend(collapsed_season)
        return normalized

    def _build_show_info(self, data: dict, best_show: Optional[dict] = None) -> dict:
        raw_eps = [
            {
                "season": ep["season"],
                "episode": ep["number"],
                "title": ep.get("name") or "",
                "summary": re.sub(r'<[^>]+>', '', ep.get("summary") or "").strip(),
                "runtime": ep.get("runtime") or 0
            }
            for ep in data.get("_embedded", {}).get("episodes", [])
        ]
        normalized_eps = self._normalize_episodes(raw_eps)
        show_type = data.get("type", "") or (best_show.get("type", "") if best_show else "") or ""
        genres = data.get("genres", []) or (best_show.get("genres", []) if best_show else []) or []
        is_anim = (
            show_type.lower() == "animation"
            or any(g.lower() in ("animation", "anime", "cartoon") for g in genres)
        )
        return {
            "id": data["id"],
            "title": data["name"],
            "year": int(data["premiered"].split("-")[0]) if data.get("premiered") else None,
            "summary": re.sub(r'<[^>]+>', '', data.get("summary") or "").strip(),
            "type": show_type,
            "genres": genres,
            "is_animated": is_anim,
            "episodes": normalized_eps
        }

    async def _enrich_missing_summaries_from_tmdb(self, show_info: dict) -> None:
        """Populates blank TVMaze episode summaries from TMDB when a TMDB API key is configured."""
        eps = (show_info or {}).get("episodes") or []
        if not self.tmdb_api_key or not eps:
            return
        empty_count = sum(1 for ep in eps if not (ep.get("summary") or "").strip())
        if empty_count * 2 < len(eps):
            return

        try:
            title = show_info.get("title") or ""
            year = show_info.get("year")
            if not title:
                return
            search_data = await self._tmdb_get("/search/tv", {"query": title})
            results = (search_data or {}).get("results") or []
            if not results:
                return

            chosen = results[0]
            if year:
                year_str = str(year)
                for cand in results[:5]:
                    if str(cand.get("first_air_date") or "").startswith(year_str):
                        chosen = cand
                        break
            tmdb_id = chosen.get("id")
            if not tmdb_id:
                return

            seasons = sorted({int(ep["season"]) for ep in eps if ep.get("season")})[:10]
            overviews: dict[tuple[int, int], str] = {}
            for s_num in seasons:
                s_data = await self._tmdb_get(f"/tv/{tmdb_id}/season/{s_num}")
                if not s_data:
                    continue
                for tep in s_data.get("episodes") or []:
                    ep_no = tep.get("episode_number")
                    ov = (tep.get("overview") or "").strip()
                    if ep_no is not None and ov:
                        overviews[(s_num, int(ep_no))] = ov

            for ep in eps:
                if not (ep.get("summary") or "").strip():
                    ov = overviews.get((ep.get("season"), ep.get("episode")))
                    if ov:
                        ep["summary"] = ov
        except Exception as err:
            logger.debug("TMDB episode summary enrichment skipped for '%s': %s", show_info.get("title"), err)

    @staticmethod
    def _norm_ep_key(title: str) -> str:
        s = (title or "").lower().replace("&", " and ")
        return re.sub(r'[^a-z0-9]', '', s)

    @staticmethod
    def _clean_wikitext_summary(raw: str) -> str:
        if not raw:
            return ""
        text = re.sub(r'<!--[\s\S]*?-->', ' ', raw)
        text = re.sub(r'<ref\b[^>/]*/>', '', text, flags=re.IGNORECASE)
        text = re.sub(r'<ref\b[^>]*>[\s\S]*?</ref>', '', text, flags=re.IGNORECASE)
        text = re.sub(r"\[\[(?:File|Image):[^\]]*\]\]", '', text, flags=re.IGNORECASE)
        for _ in range(3):
            text = re.sub(r'\[\[[^|\[\]]+\|([^\[\]]+)\]\]', r'\1', text)
            text = re.sub(r'\[\[([^\[\]]+)\]\]', r'\1', text)
        text = text.replace("{{'}}", "'").replace("{{'s}}", "'s")
        for _ in range(5):
            prev = text
            text = re.sub(r'\{\{[^{}]*\}\}', '', text)
            if text == prev:
                break
        text = text.replace("'''", "").replace("''", "")
        text = re.sub(r'<[^>]+>', ' ', text)
        text = html.unescape(text)
        return re.sub(r'\s+', ' ', text).strip()

    @classmethod
    def _extract_wikipedia_episode_summaries(cls, wikitext: str) -> dict[str, str]:
        """Extracts `{normalized_title: summary}` from MediaWiki `{{Episode list}}` blocks."""
        if not wikitext:
            return {}
        summaries: dict[str, str] = {}
        n = len(wikitext)
        for m in re.finditer(r'\{\{\s*Episode\s+list', wikitext, re.IGNORECASE):
            pos = m.start() + 2
            depth = 2
            while pos < n and depth > 0:
                if wikitext[pos:pos + 2] == '{{':
                    depth += 2
                    pos += 2
                elif wikitext[pos:pos + 2] == '}}':
                    depth -= 2
                    pos += 2
                else:
                    pos += 1
            if depth != 0:
                continue
            block = wikitext[m.start() + 2:pos - 2]

            parts: list[str] = []
            buf: list[str] = []
            b_depth = 0
            l_depth = 0
            i = 0
            blen = len(block)
            while i < blen:
                two = block[i:i + 2]
                if two == '{{':
                    b_depth += 2
                    buf.append(two)
                    i += 2
                elif two == '}}' and b_depth >= 2:
                    b_depth -= 2
                    buf.append(two)
                    i += 2
                elif two == '[[':
                    l_depth += 2
                    buf.append(two)
                    i += 2
                elif two == ']]' and l_depth >= 2:
                    l_depth -= 2
                    buf.append(two)
                    i += 2
                elif block[i] == '|' and b_depth == 0 and l_depth == 0:
                    parts.append(''.join(buf))
                    buf = []
                    i += 1
                else:
                    buf.append(block[i])
                    i += 1
            if buf:
                parts.append(''.join(buf))

            fields: dict[str, str] = {}
            for part in parts[1:]:
                if '=' not in part:
                    continue
                k, v = part.split('=', 1)
                fields[k.strip().lower()] = v.strip()

            clean_sum = cls._clean_wikitext_summary(fields.get("shortsummary") or "")
            if not clean_sum:
                continue

            for raw_t in (fields.get("title"), fields.get("alttitle")):
                if not raw_t:
                    continue
                clean_t = cls._clean_wikitext_summary(raw_t).strip('"\' ')
                if not clean_t:
                    continue
                key = cls._norm_ep_key(clean_t)
                if key:
                    summaries.setdefault(key, clean_sum)
                stripped_t = re.sub(r'^(?:the|a|an)\s+', '', clean_t, flags=re.IGNORECASE).strip()
                s_key = cls._norm_ep_key(stripped_t)
                if len(s_key) >= 4:
                    summaries.setdefault(s_key, clean_sum)

        return summaries

    @staticmethod
    def _extract_wikipedia_transcluded_seasons(wikitext: str) -> list[str]:
        """Finds transcluded Wikipedia subpages like `{{:Home Movies (season 3)}}`."""
        seen: set[str] = set()
        pages: list[str] = []
        for raw_name in re.findall(r'\{\{:([^|}\n]+)\}\}', wikitext or ""):
            name = raw_name.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            pages.append(name)
            if len(pages) >= 16:
                break
        return pages

    async def _fetch_wikipedia_wikitexts(self, titles: list[str]) -> dict[str, str]:
        """Fetches raw MediaWiki wikitext for one or more page titles in a single API call."""
        clean_titles = [t.strip() for t in titles if t and t.strip()]
        if not clean_titles:
            return {}
        headers = {"User-Agent": "AGRM/1.0 (media-metadata)"}
        out: dict[str, str] = {}
        for idx in range(0, len(clean_titles), 10):
            batch = clean_titles[idx:idx + 10]
            encoded = quote("|".join(batch), safe="|")
            url = (
                "https://en.wikipedia.org/w/api.php"
                "?action=query&prop=revisions&rvprop=content&rvslots=main"
                f"&redirects=1&format=json&titles={encoded}"
            )
            res = await self.client.get(url, headers=headers, timeout=8.0)
            if res.status_code != 200:
                continue
            pages = ((res.json() or {}).get("query") or {}).get("pages") or {}
            if not isinstance(pages, dict):
                continue
            for page in pages.values():
                if not isinstance(page, dict) or "missing" in page:
                    continue
                revs = page.get("revisions") or []
                if not revs:
                    continue
                rev0 = revs[0] or {}
                txt = ((rev0.get("slots") or {}).get("main") or {}).get("*") or rev0.get("*") or ""
                if txt:
                    out[page.get("title") or ""] = txt
        return out

    async def _enrich_missing_summaries_from_wikipedia(self, show_info: dict) -> None:
        """Populates blank TVMaze episode summaries from Wikipedia episode lists (no API key needed)."""
        eps = (show_info or {}).get("episodes") or []
        if not eps:
            return
        empty_count = sum(1 for ep in eps if not (ep.get("summary") or "").strip())
        if empty_count * 2 < len(eps):
            return

        title = (show_info.get("title") or "").strip()
        if not title:
            return

        try:
            direct_title = f"List of {title} episodes"
            fetched = await self._fetch_wikipedia_wikitexts([direct_title])
            if not fetched:
                headers = {"User-Agent": "AGRM/1.0 (media-metadata)"}
                s_url = (
                    "https://en.wikipedia.org/w/api.php"
                    "?action=query&list=search&srlimit=3&format=json"
                    f"&srsearch={quote(direct_title)}"
                )
                s_res = await self.client.get(s_url, headers=headers, timeout=8.0)
                if s_res.status_code == 200:
                    hits = ((s_res.json() or {}).get("query") or {}).get("search") or []
                    t_core = self._norm_title_core(title)
                    chosen_hit = next(
                        (
                            h.get("title")
                            for h in hits
                            if "episode" in (h.get("title") or "").lower()
                            and (not t_core or t_core in self._norm_title_core(h.get("title") or ""))
                        ),
                        None,
                    )
                    if chosen_hit:
                        fetched = await self._fetch_wikipedia_wikitexts([chosen_hit])

            if not fetched:
                return

            summaries: dict[str, str] = {}
            transcluded: list[str] = []
            for txt in fetched.values():
                summaries.update(self._extract_wikipedia_episode_summaries(txt))
                for sub_page in self._extract_wikipedia_transcluded_seasons(txt):
                    if sub_page not in transcluded:
                        transcluded.append(sub_page)

            if transcluded and len(summaries) < (len(eps) // 2):
                sub_texts = await self._fetch_wikipedia_wikitexts(transcluded)
                for txt in sub_texts.values():
                    for k, v in self._extract_wikipedia_episode_summaries(txt).items():
                        summaries.setdefault(k, v)

            if not summaries:
                return

            for ep in eps:
                if (ep.get("summary") or "").strip():
                    continue
                ep_title = (ep.get("title") or "").strip()
                if not ep_title:
                    continue
                key = self._norm_ep_key(ep_title)
                matched_sum = summaries.get(key)
                if not matched_sum:
                    stripped = re.sub(r'^(?:the|a|an)\s+', '', ep_title, flags=re.IGNORECASE).strip()
                    s_key = self._norm_ep_key(stripped)
                    if len(s_key) >= 4:
                        matched_sum = summaries.get(s_key)
                if matched_sum:
                    ep["summary"] = matched_sum
        except Exception as err:
            logger.debug("Wikipedia episode summary enrichment skipped for '%s': %s", title, err)

    @staticmethod
    def _norm_title_core(text: str) -> str:
        """Normalizes a title by stripping punctuation and common stop/noise words."""
        stop_words = {"the", "and", "of", "a", "an", "show", "series"}
        tokens = re.sub(r'[^a-z0-9\s]', ' ', (text or "").lower()).split()
        core = "".join(t for t in tokens if t not in stop_words)
        return core or "".join(tokens)

    @classmethod
    def _titles_match(cls, query_text: str, candidate_text: str) -> bool:
        """Returns True when a TVMaze candidate title closely matches the query title."""
        q_norm = re.sub(r'[^a-zA-Z0-9]', '', query_text).lower()
        m_norm = re.sub(r'[^a-zA-Z0-9]', '', candidate_text).lower()
        if q_norm == m_norm or (len(q_norm) >= 3 and q_norm in m_norm) or (len(m_norm) >= 3 and m_norm in q_norm):
            return True
        q_core = cls._norm_title_core(query_text)
        m_core = cls._norm_title_core(candidate_text)
        return q_core == m_core or (
            len(q_core) >= 5 and len(m_core) >= 5 and (q_core in m_core or m_core in q_core)
        )

    async def _search_show_tmdb(self, query: str) -> Optional[dict]:
        """Fetches TV series and full TMDB/Plex episode ordering when `tmdb_api_key` is configured."""
        if not self.tmdb_api_key:
            return None
        try:
            search_data = await self._tmdb_get("/search/tv", {"query": query})
            results = (search_data or {}).get("results") or []
            if not results:
                return None

            q_norm = re.sub(r'[^a-zA-Z0-9]', '', query).lower()
            chosen = None
            for cand in results[:5]:
                cand_name = cand.get("name") or cand.get("original_name") or ""
                if not cand_name:
                    continue
                m_norm = re.sub(r'[^a-zA-Z0-9]', '', cand_name).lower()
                if self._titles_match(query, cand_name) or (
                    len(q_norm) >= 4 and difflib.SequenceMatcher(None, q_norm, m_norm).ratio() >= 0.75
                ):
                    chosen = cand
                    break

            if not chosen or not chosen.get("id"):
                return None

            tmdb_id = chosen["id"]
            details = await self._tmdb_get(f"/tv/{tmdb_id}")
            if not details or not isinstance(details.get("seasons"), list):
                return None

            season_nums = sorted({
                int(s["season_number"])
                for s in details["seasons"]
                if isinstance(s, dict) and s.get("season_number") is not None and int(s["season_number"]) >= 1
            })[:30]
            if not season_nums:
                return None

            sem = asyncio.Semaphore(5)

            async def _fetch_season(s_num: int) -> tuple[int, Optional[dict]]:
                async with sem:
                    return s_num, await self._tmdb_get(f"/tv/{tmdb_id}/season/{s_num}")

            season_payloads = await asyncio.gather(*(_fetch_season(s_num) for s_num in season_nums))

            ep_runtimes = details.get("episode_run_time") or []
            default_runtime = int(ep_runtimes[0]) if ep_runtimes and isinstance(ep_runtimes[0], (int, float)) else 0
            episodes: list[dict] = []
            for s_num, s_data in sorted(season_payloads, key=lambda x: x[0]):
                if not s_data:
                    continue
                for tep in s_data.get("episodes") or []:
                    ep_no = tep.get("episode_number")
                    if ep_no is None:
                        continue
                    rt = tep.get("runtime")
                    episodes.append({
                        "season": int(tep.get("season_number") or s_num),
                        "episode": int(ep_no),
                        "title": (tep.get("name") or "").strip() or f"Episode {ep_no}",
                        "summary": (tep.get("overview") or "").strip(),
                        "runtime": int(rt) if isinstance(rt, (int, float)) and rt > 0 else default_runtime,
                    })

            if not episodes:
                return None

            genre_objs = details.get("genres") or []
            genres = [g.get("name", "") for g in genre_objs if isinstance(g, dict) and g.get("name")]
            is_anim = any(
                (isinstance(g, dict) and (g.get("id") == 16 or (g.get("name") or "").lower() in ("animation", "anime", "cartoon")))
                for g in genre_objs
            ) or (16 in (chosen.get("genre_ids") or []))

            first_air = str(details.get("first_air_date") or chosen.get("first_air_date") or "")
            year_val = int(first_air.split("-")[0]) if first_air[:4].isdigit() else None

            show_info = {
                "id": tmdb_id,
                "source": "tmdb",
                "title": details.get("name") or chosen.get("name") or query,
                "year": year_val,
                "summary": (details.get("overview") or "").strip(),
                "type": "Animation" if is_anim else (details.get("type") or "Scripted"),
                "genres": genres,
                "is_animated": is_anim,
                "episodes": episodes,
            }
            await self._enrich_missing_summaries_from_wikipedia(show_info)
            return show_info
        except Exception as exc:
            logger.debug("TMDB TV catalog lookup skipped for '%s': %s", query, exc)
            return None

    async def search_movie(self, query: str, year: Optional[int] = None) -> Optional[dict]:
        """Fetches movie title, release year, animation flag, and runtime from TMDB."""
        if not self.tmdb_api_key or not query:
            return None
        clean_q = query.strip()
        if len(re.sub(r'[^a-zA-Z0-9]', '', clean_q)) < 2:
            return None

        cache_key = (clean_q.lower(), int(year) if year else None)
        if cache_key in self._movie_cache:
            return self._movie_cache[cache_key]

        try:
            params: dict[str, str] = {"query": clean_q}
            if year:
                params["year"] = str(int(year))
            data = await self._tmdb_get("/search/movie", params)
            results = (data or {}).get("results") or []
            if not results and year:
                data = await self._tmdb_get("/search/movie", {"query": clean_q})
                results = (data or {}).get("results") or []
            if not results:
                return None

            q_norm = re.sub(r'[^a-zA-Z0-9]', '', clean_q).lower()
            matching: list[dict] = []
            for cand in results[:6]:
                cand_title = cand.get("title") or cand.get("original_title") or ""
                if not cand_title:
                    continue
                m_norm = re.sub(r'[^a-zA-Z0-9]', '', cand_title).lower()
                if self._titles_match(clean_q, cand_title) or (
                    len(q_norm) >= 4 and difflib.SequenceMatcher(None, q_norm, m_norm).ratio() >= 0.75
                ):
                    matching.append(cand)
            if not matching:
                return None

            chosen = matching[0]
            if year:
                for cand in matching:
                    r_date = str(cand.get("release_date") or "")
                    if r_date[:4].isdigit() and abs(int(r_date[:4]) - int(year)) <= 1:
                        chosen = cand
                        break

            movie_id = chosen.get("id")
            if not movie_id:
                return None
            details = await self._tmdb_get(f"/movie/{movie_id}")
            if not details:
                return None

            genre_objs = details.get("genres") or []
            genres = [g.get("name", "") for g in genre_objs if isinstance(g, dict) and g.get("name")]
            is_anim = any(
                (isinstance(g, dict) and (g.get("id") == 16 or (g.get("name") or "").lower() in ("animation", "anime")))
                for g in genre_objs
            ) or (16 in (chosen.get("genre_ids") or []))
            rel_date = str(details.get("release_date") or chosen.get("release_date") or "")
            rel_year = int(rel_date.split("-")[0]) if rel_date[:4].isdigit() else (int(year) if year else None)
            rt_raw = details.get("runtime")
            rt_min = int(rt_raw) if isinstance(rt_raw, (int, float)) and rt_raw > 0 else None

            movie_info = {
                "id": movie_id,
                "source": "tmdb",
                "title": details.get("title") or chosen.get("title") or clean_q,
                "year": rel_year,
                "runtime_minutes": rt_min,
                "runtime_seconds": rt_min * 60 if rt_min else None,
                "is_animated": is_anim,
                "genres": genres,
                "overview": (details.get("overview") or "").strip(),
            }
            self._movie_cache[cache_key] = movie_info
            return movie_info
        except Exception as exc:
            logger.debug("TMDB movie lookup skipped for '%s': %s", clean_q, exc)
            return None

    async def search_show(self, query: str, *, allow_short: bool = False) -> Optional[dict]:
        """Searches TMDB (if API key configured) or TVMaze for show details and canonical episodes."""
        cache_key = query.lower().strip()
        if cache_key in self._cache:
            return self._cache[cache_key]

        clean_q = query.strip()
        q_norm_len = len(re.sub(r'[^a-zA-Z0-9]', '', clean_q))
        if not allow_short and q_norm_len <= 2:
            logger.info("Skipping TVMaze lookup for short ambiguous query '%s'", clean_q)
            return None

        # 0. Primary TMDB TV catalog (matches Plex TMDB episode ordering) when API key is configured
        if self.tmdb_api_key:
            tmdb_info = await self._search_show_tmdb(clean_q)
            if tmdb_info:
                self._cache[cache_key] = tmdb_info
                return tmdb_info

        # 1. Try singlesearch first
        try:
            url = f"https://api.tvmaze.com/singlesearch/shows?q={httpx.URL(clean_q).raw_path.decode()}&embed=episodes"
            res = await self.client.get(url)
            if res.status_code == 200:
                data = res.json()
                matched_name = data.get("name", "")
                q_norm = re.sub(r'[^a-zA-Z0-9]', '', clean_q).lower()
                m_norm = re.sub(r'[^a-zA-Z0-9]', '', matched_name).lower()
                if self._titles_match(clean_q, matched_name) or (
                    len(q_norm) >= 4 and difflib.SequenceMatcher(None, q_norm, m_norm).ratio() >= 0.75
                ):
                    show_info = self._build_show_info(data)
                    await self._enrich_missing_summaries_from_tmdb(show_info)
                    await self._enrich_missing_summaries_from_wikipedia(show_info)
                    self._cache[cache_key] = show_info
                    return show_info
                logger.info(
                    "Rejecting mismatched TVMaze singlesearch result '%s' for query '%s'",
                    matched_name, clean_q,
                )
        except Exception as e:
            logger.warning("TVMaze singlesearch failed for '%s': %s", query, e)

        # 1b. If singlesearch failed and query is a single fused word (no spaces, len >= 6),
        # try candidate single-space splits (e.g. "Homemovies" -> "Home movies", "Southpark" -> "South park")
        if " " not in clean_q and len(clean_q) >= 6:
            for i in range(3, len(clean_q) - 2):
                cand = f"{clean_q[:i]} {clean_q[i:]}"
                try:
                    url = f"https://api.tvmaze.com/singlesearch/shows?q={httpx.URL(cand).raw_path.decode()}&embed=episodes"
                    res = await self.client.get(url)
                    if res.status_code == 200:
                        data = res.json()
                        matched_name = data.get("name", "")
                        if self._titles_match(clean_q, matched_name):
                            show_info = self._build_show_info(data)
                            await self._enrich_missing_summaries_from_tmdb(show_info)
                            await self._enrich_missing_summaries_from_wikipedia(show_info)
                            self._cache[cache_key] = show_info
                            return show_info
                except Exception:
                    continue

        # 2. Fallback to general search /search/shows?q=...
        try:
            search_url = f"https://api.tvmaze.com/search/shows?q={httpx.URL(clean_q).raw_path.decode()}"
            res = await self.client.get(search_url)
            if res.status_code == 200:
                results = res.json()
                if results and isinstance(results, list):
                    q_norm = re.sub(r'[^a-zA-Z0-9]', '', clean_q).lower()
                    for item in results[:3]:
                        cand_show = item.get("show", {})
                        cand_name = cand_show.get("name", "")
                        m_norm = re.sub(r'[^a-zA-Z0-9]', '', cand_name).lower()
                        # Reject completely disparate titles (e.g. Homebodies vs Homemovies)
                        if not self._titles_match(clean_q, cand_name):
                            if difflib.SequenceMatcher(None, q_norm, m_norm).ratio() < 0.85:
                                continue

                        best_show = cand_show
                        best_show_id = best_show["id"]
                        ep_url = f"https://api.tvmaze.com/shows/{best_show_id}?embed=episodes"
                        res2 = await self.client.get(ep_url)
                        if res2.status_code == 200:
                            show_info = self._build_show_info(res2.json(), best_show=best_show)
                            await self._enrich_missing_summaries_from_tmdb(show_info)
                            await self._enrich_missing_summaries_from_wikipedia(show_info)
                            self._cache[cache_key] = show_info
                            return show_info
        except Exception as e2:
            logger.warning("TVMaze search fallback failed for '%s': %s", query, e2)

        return None

    _TV_DISC_TOKEN_RE = re.compile(
        r'(?:'
        r'\b(?:SEASON|SERIES|EPISODE|EPISODES|EPS)\b'
        r'|\bCOMPLETE\s+SERIES\b'
        r'|\b(?:DISC|DISK)\s*\d+\b'
        r'|\bS\d{1,2}(?:\s*D\d{1,2}|E\d{1,3})?\b'
        r'|(?<=[A-Z0-9])S\d{1,2}D\d{1,2}\b'
        r'|\bD\d{1,2}\b'
        r'|\b(?:VOL|VOLUME|BOOK|BK|PART|PT)\s*\d+\b'
        r')',
        re.IGNORECASE,
    )

    @classmethod
    def has_explicit_tv_disc_tokens(cls, disc_label: Optional[str]) -> bool:
        """Returns True when `disc_label` contains explicit TV/multi-disc markers (e.g. S01, DISC1, D4, BOOK 2)."""
        if not disc_label:
            return False
        norm = re.sub(r'[_\-\.]+', ' ', str(disc_label)).strip()
        return bool(cls._TV_DISC_TOKEN_RE.search(norm))

    async def is_show_animated(self, show_name: str, *, prefer_movie: bool = False) -> bool:
        """Returns True if TMDB Movie (when prefer_movie=True), local catalog, TVMaze, or Gemini mark this title as Animation/Anime."""
        if not show_name:
            return False
        norm_name = show_name.lower().strip()
        cache_anim_key = f"is_anim_movie_{norm_name}" if prefer_movie else f"is_anim_{norm_name}"
        if cache_anim_key in self._cache:
            return bool(self._cache[cache_anim_key].get("is_animated"))

        if prefer_movie:
            try:
                movie = await self.search_movie(show_name)
                if isinstance(movie, dict) and movie.get("title"):
                    is_mov_anim = bool(movie.get("is_animated"))
                    self._cache[cache_anim_key] = {"is_animated": is_mov_anim}
                    return is_mov_anim
            except Exception as e:
                logger.debug("Error checking movie animation status for '%s': %s", show_name, e)

        from backend.core.quality_profiles import is_series_animated
        if is_series_animated(show_name):
            self._cache[cache_anim_key] = {"is_animated": True}
            return True
        try:
            show = await self.search_show(show_name)
            if show and show.get("is_animated"):
                self._cache[cache_anim_key] = {"is_animated": True}
                return True
        except Exception as e:
            logger.debug("Error checking show animation status for '%s': %s", show_name, e)

        # Gemini AI check fallback for unknown, obscure, or fused show names
        try:
            from backend.config import load_settings
            cfg = load_settings()
            if cfg.gemini_api_key:
                from google import genai
                from google.genai import types
                client = genai.Client(api_key=cfg.gemini_api_key)
                prompt = (
                    f"Is the television series or media '{show_name}' an animated series, anime, or cartoon? "
                    "Respond with a JSON object containing: {\"is_animated\": boolean, \"canonical_title\": string}."
                )
                model = getattr(cfg, "gemini_model", "gemini-3.8-flash") or "gemini-3.8-flash"
                if "gemini-2.5" in model:
                    model = "gemini-3.8-flash"
                await self._emit_log(f"AI animation check ({model}): querying '{show_name}'...", "ai")
                try:
                    resp = await asyncio.to_thread(
                        client.models.generate_content,
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json")
                    )
                except Exception as inner_ge:
                    await self._emit_log(f"AI animation check failed ({model}) for '{show_name}': {inner_ge}", "warning")
                    raise
                if resp and resp.text:
                    import json
                    parsed = json.loads(resp.text)
                    is_anim = bool(parsed.get("is_animated"))
                    self._cache[cache_anim_key] = {"is_animated": is_anim}
                    canon = parsed.get("canonical_title")
                    if is_anim:
                        logger.info("Gemini identified '%s' as animated series ('%s')", show_name, canon or show_name)
                        await self._emit_log(
                            f"AI animation result ({model}): '{show_name}' -> Animation ('{canon or show_name}')",
                            "ai",
                        )
                    else:
                        await self._emit_log(
                            f"AI animation result ({model}): '{show_name}' -> Live Action",
                            "ai",
                        )
                    return is_anim
        except Exception as ge:
            logger.debug("Gemini fallback animation check failed for '%s': %s", show_name, ge)

        self._cache[cache_anim_key] = {"is_animated": False}
        return False

    async def get_canonical_episodes(self, show_name: str, season: Optional[int] = None) -> list[dict]:
        """Returns list of official episodes for a show and optional season."""
        show = await self.search_show(show_name)
        if not show:
            return []

        episodes = show["episodes"]
        if season is not None:
            episodes = [ep for ep in episodes if ep["season"] == season]

        return episodes

    @staticmethod
    def _infer_eps_per_disc(
        default_per_disc: int, own_episode_tracks: int, disc_num: int, season_ep_count: int
    ) -> int:
        """
        Decides how many episodes a *full* disc holds, which fixes where this disc starts
        (start = (disc - 1) * per_disc + 1).

        The historical default (4 for hour-long shows) is only right for 4-per-disc box sets.
        A 9-episode season on 3 discs of 3 would otherwise start disc 2 at E5 and disc 3 at E9.
        We switch to this disc's own episode-length track count only when the evidence is clear:
          * the default layout does not tile the season but this disc's count does, and
          * the default layout would not land this disc exactly on the end of the season
            (that is the legitimate "short final disc" case, e.g. 4 / 4 / 2).
        Otherwise the default is kept, so partial rips and short final discs keep working.
        """
        own = own_episode_tracks
        if own <= 0 or own == default_per_disc or season_ep_count <= 0:
            return default_per_disc
        default_end = (disc_num - 1) * default_per_disc + own
        if default_end == season_ep_count:
            return default_per_disc
        if (
            season_ep_count % default_per_disc != 0
            and season_ep_count % own == 0
            and own * disc_num <= season_ep_count
        ):
            return own
        return default_per_disc

    @staticmethod
    def _find_duplicate_title_cuts(tracks: list[dict]) -> set[int]:
        """
        Identifies redundant duplicate DVD playlist cuts emitted by MakeMKV
        (e.g. A1/B1/C1 triplets with identical runtimes, C/D cuts matching an A track,
        or non-sequential alternate PGCs like F4/F8 in the same VTS).
        Never flags distinct episodes in sequential VTS slots (e.g. C4, D4, E4, F4)
        or consecutive/constant-step multi-episode titles (e.g. D1, D2 or Fox B1, B3, B5, B7, B9)
        even when durations match.
        Returns a set of 0-based positions in `tracks` to treat as duplicate cuts.
        """
        def _parse_track(t: dict) -> Optional[tuple[str, int, str, int]]:
            dur = int(round(t.get("duration_seconds") or 0))
            raw_fn = t.get("raw_filename", "") or ""
            m = re.match(r"^([A-Z])(\d+)_", raw_fn)
            if not m or dur >= 3600 or dur < 300:
                return None
            letter = m.group(1)
            num = int(m.group(2))
            return letter, num, f"{letter}{num}", dur

        def _streams_exact_identical(t1: dict, t2: dict) -> bool:
            b1, b2 = t1.get("video_bytes") or 0, t2.get("video_bytes") or 0
            f1, f2 = t1.get("video_frames") or 0, t2.get("video_frames") or 0
            return b1 > 0 and b1 == b2 and f1 > 0 and f1 == f2

        def _streams_match_identical(t1: dict, t2: dict) -> bool:
            b1, b2 = t1.get("video_bytes") or 0, t2.get("video_bytes") or 0
            f1, f2 = t1.get("video_frames") or 0, t2.get("video_frames") or 0
            if b1 > 0 and b2 > 0 and f1 > 0 and f2 > 0:
                return abs(f1 - f2) <= 2 and (abs(b1 - b2) / max(b1, b2)) <= 0.001
            return False

        def _streams_prove_distinct(t1: dict, t2: dict) -> bool:
            b1, b2 = t1.get("video_bytes") or 0, t2.get("video_bytes") or 0
            f1, f2 = t1.get("video_frames") or 0, t2.get("video_frames") or 0
            if b1 > 0 and b2 > 0 and f1 > 0 and f2 > 0:
                return abs(f1 - f2) > 5 or (abs(b1 - b2) / max(b1, b2)) > 0.002
            r1, r2 = t1.get("raw_size_bytes") or 0, t2.get("raw_size_bytes") or 0
            if r1 > 0 and r2 > 0:
                return (abs(r1 - r2) / max(r1, r2)) > 0.01
            return False

        parsed_entries: dict[int, tuple[str, int, str, int]] = {}
        prefix_counts: dict[str, int] = {}
        for idx, track in enumerate(tracks):
            p = _parse_track(track)
            if p:
                parsed_entries[idx] = p
                prefix_counts[p[2]] = prefix_counts.get(p[2], 0) + 1

        consecutive_same_vts_indices: set[int] = set()
        for idx, (letter, num, _, _) in parsed_entries.items():
            prev_p = parsed_entries.get(idx - 1)
            next_p = parsed_entries.get(idx + 1)
            # 1. Adjacent same-VTS titles with small episode step (+1 like C1,C2,C3 or +2 like Fox B1,B3,B5,B7,B9)
            if (prev_p and prev_p[0] == letter and 1 <= (num - prev_p[1]) <= 2) or (
                next_p and next_p[0] == letter and 1 <= (next_p[1] - num) <= 2
            ):
                consecutive_same_vts_indices.add(idx)
            # 2. Runs of 3+ adjacent same-VTS titles with any constant positive step (e.g. B1, B4, B7)
            elif (
                prev_p
                and next_p
                and prev_p[0] == letter
                and next_p[0] == letter
                and (num - prev_p[1]) > 0
                and (next_p[1] - num) == (num - prev_p[1])
            ):
                consecutive_same_vts_indices.update((idx - 1, idx, idx + 1))

        duplicates: set[int] = set()
        group_primary_idx: Optional[int] = None
        group_primary_dur: Optional[int] = None
        group_primary_letter: Optional[str] = None
        group_primary_num: Optional[int] = None
        group_primary_prefix: Optional[str] = None
        group_primary_track: Optional[dict] = None
        primary_a_entries: list[tuple[int, int, dict]] = []
        kept_by_letter: dict[str, list[tuple[int, int, int, dict]]] = {}

        for idx, track in enumerate(tracks):
            p = parsed_entries.get(idx)
            if not p:
                group_primary_idx = None
                group_primary_dur = None
                group_primary_letter = None
                group_primary_num = None
                group_primary_prefix = None
                group_primary_track = None
                continue

            letter, num, prefix, dur = p

            # 1. Same-VTS non-sequential duplicate (e.g. F4_t04 ... G4 H4 I4 ... F8_t08).
            # Consecutive titles in a single VTS (e.g. D1..D6 or C1..C6) are distinct episodes.
            prev_same_letter = kept_by_letter.get(letter, [])
            if prev_same_letter:
                last_idx, last_num, _, _ = prev_same_letter[-1]
                is_same_vts_dup = False
                if idx in consecutive_same_vts_indices:
                    for _, _, _, k_track in prev_same_letter:
                        if _streams_exact_identical(track, k_track):
                            is_same_vts_dup = True
                            break
                else:
                    for k_idx, k_num, k_dur, k_track in prev_same_letter:
                        if abs(dur - k_dur) > 1 or _streams_prove_distinct(track, k_track):
                            continue
                        if _streams_match_identical(track, k_track):
                            is_same_vts_dup = True
                            break
                        if num != k_num and num != last_num + 1 and idx > last_idx + 1:
                            is_same_vts_dup = True
                            break
                if is_same_vts_dup:
                    duplicates.add(idx)
                    continue

            # 2. Adjacent multi-playlist group (e.g. B1_t00 / D1_t01 / C1_t04 or A12_t10 / C4_t11).
            # Sequential single-title VTS episodes (e.g. C4, D4, E4, F4) each have unique prefixes
            # and identical title index and must NOT be treated as duplicates of one another.
            next_p = parsed_entries.get(idx + 1)
            starts_new_vts_block = (
                (idx in consecutive_same_vts_indices and num == 1)
                or (
                    group_primary_idx is not None
                    and group_primary_idx in consecutive_same_vts_indices
                    and (
                        (next_p is not None and next_p[0] == letter)
                        or num == (group_primary_num or 0) + 1
                    )
                )
            )
            if (
                group_primary_dur is not None
                and group_primary_letter is not None
                and group_primary_track is not None
                and abs(dur - group_primary_dur) <= 1
                and letter != group_primary_letter
                and not _streams_prove_distinct(track, group_primary_track)
                and (not starts_new_vts_block or _streams_exact_identical(track, group_primary_track))
            ):
                is_multi_playlist = (
                    _streams_match_identical(track, group_primary_track)
                    or prefix_counts.get(group_primary_prefix or "", 0) >= 2
                    or (group_primary_num is not None and num != group_primary_num)
                )
                if is_multi_playlist:
                    duplicates.add(idx)
                    continue

            # 3. Legacy C/D duplicate of an earlier non-marathon A track with matching duration
            if letter in ("C", "D") and any(
                abs(dur - a_dur) <= 2
                and not _streams_prove_distinct(track, a_track)
                and (
                    _streams_match_identical(track, a_track)
                    or prefix_counts.get(f"A{a_num}", 0) >= 2
                    or num != a_num
                )
                for a_num, a_dur, a_track in primary_a_entries
            ):
                duplicates.add(idx)
                continue

            group_primary_idx = idx
            group_primary_dur = dur
            group_primary_letter = letter
            group_primary_num = num
            group_primary_prefix = prefix
            group_primary_track = track
            kept_by_letter.setdefault(letter, []).append((idx, num, dur, track))
            if letter == "A":
                primary_a_entries.append((num, dur, track))

        return duplicates

    def map_disc_tracks_deterministically(
        self,
        show_name: str,
        season: int,
        disc_number: Optional[int],
        tracks: list[dict],
        canonical_episodes: list[dict],
        raw_label: Optional[str] = None,
        disc_fingerprint: Optional[str] = None
    ) -> list[dict]:
        """
        Deterministically maps disc tracks to TVDB/TVMaze episodes using DVD order,
        declarative box set profiles, track duration analysis, two-part pilot detection, and extra filtering.
        """
        # 1. Declarative Box Set Profiles first (100% deterministic, confidence: 1.0)
        if getattr(self, "boxset_registry", None):
            label = raw_label or (tracks[0].get("disc_label") if tracks else None) or ""
            boxset_matches = self.boxset_registry.map_tracks(
                show_hint=show_name,
                raw_label=label,
                season=season,
                disc_number=disc_number,
                tracks=tracks,
                disc_fingerprint=disc_fingerprint
            )
            if boxset_matches is not None:
                logger.info(
                    "BoxSetRegistry mapped %d tracks for show '%s' (season %s, disc %s)",
                    len(boxset_matches), show_name, season, disc_number
                )
                return boxset_matches

        disc_num = disc_number or 1
        cur_season = season
        has_explicit_season = bool(
            raw_label
            and re.search(
                r'(?:\b|(?<=[A-Za-z]))(?:S(?:EASON)?|B(?:OOK)?|BK|SERIES|VOL(?:UME)?)[\s_]?(\d+)',
                raw_label,
                re.IGNORECASE,
            )
        )
        all_seasons = sorted({e.get("season", 1) for e in canonical_episodes})

        def _season_eps(s_val: int) -> tuple[list[dict], int]:
            eps = [e for e in canonical_episodes if e.get("season", 1) == s_val]
            if not eps:
                return [], 0
            max_ep = max((e.get("episode") or 0) for e in eps) or len(eps)
            return eps, max_ep

        s_eps, max_season_ep = _season_eps(cur_season)
        if not s_eps:
            s_eps = canonical_episodes
            max_season_ep = max((e.get("episode") or 0) for e in s_eps) if s_eps else len(s_eps)
            if max_season_ep == 0:
                max_season_ep = len(s_eps) or 999

        if not s_eps:
            return []

        duplicate_indices = self._find_duplicate_title_cuts(tracks)

        from backend.core.quality_profiles import is_series_animated
        is_anim_show = is_series_animated(show_name)
        avg_ep_runtime = sum((e.get("runtime") or 0) for e in s_eps) / len(s_eps) if s_eps else 30

        # Determine typical episode duration from non-duplicate, non-marathon tracks
        non_dup_durs = [
            t.get("duration_seconds", 0)
            for idx, t in enumerate(tracks)
            if idx not in duplicate_indices
        ]
        full_tracks = [d for d in non_dup_durs if 1200 <= d < 3600]
        sub_tracks = [d for d in non_dup_durs if 480 <= d < 1200]
        prefer_sub_tracks = bool(sub_tracks) and (avg_ep_runtime <= 18 or is_anim_show)
        if full_tracks and (not prefer_sub_tracks or len(full_tracks) >= len(sub_tracks)):
            typical_dur = sorted(full_tracks)[len(full_tracks) // 2]
        elif sub_tracks:
            typical_dur = sorted(sub_tracks)[len(sub_tracks) // 2]
        else:
            long_tracks = [d for d in non_dup_durs if d >= 1200]
            typical_dur = sorted(long_tracks)[len(long_tracks) // 2] if long_tracks else 2700

        # Check if season has a double-length pilot on Disc 1
        has_double_pilot = False
        if s_eps and ((s_eps[0].get("runtime") or 0) >= 70 or (disc_num == 1 and tracks and tracks[0].get("duration_seconds", 0) >= 1.6 * typical_dur)):
            has_double_pilot = True

        # Check if canonical episodes are ~11-15m cartoons or animated segments
        is_short_format = (avg_ep_runtime <= 18) or (typical_dur < 1200)
        is_paired_cartoon = (avg_ep_runtime <= 18) and (typical_dur >= 1200)
        allows_short_segments = is_short_format or is_anim_show

        def looks_like_extra(dur: int) -> bool:
            # - For 1-hour shows (typical >= 2000s), tracks under 30 minutes (< 1800s)
            # - For animated / short-format shows (e.g. 8m-15m cartoon segments), extra if < 480s
            # - For standard live-action shows, extra if under 12 minutes (< 720s) or < 35% typical
            if typical_dur >= 2000:
                return dur < 1800
            if allows_short_segments:
                return dur < 480
            return dur < 720 or (typical_dur >= 1200 and dur < typical_dur * 0.35)

        eps_per_disc = 4 if typical_dur >= 2000 else (12 if is_short_format else 6)
        if is_paired_cartoon:
            # For 2-segment cartoons, each disc typically has 5-6 broadcast tracks (10-12 segments)
            eps_per_disc = 12

        # Episode-length tracks actually present on this disc (excluding duplicate title cuts).
        own_episode_tracks = sum(
            1 for idx, t in enumerate(tracks)
            if idx not in duplicate_indices
            and not looks_like_extra(t.get("duration_seconds", 0))
        )
        # Disc numbering heuristics are only trusted for plain (non-paired, non-feature-pilot) layouts.
        sizing_applies = disc_num > 1 and not is_short_format and not has_double_pilot
        if sizing_applies:
            eps_per_disc = self._infer_eps_per_disc(eps_per_disc, own_episode_tracks, disc_num, max_season_ep)

        # Calculate base starting episode number for this disc
        has_next_seasons = (not has_explicit_season) and any(s > cur_season for s in all_seasons)
        if disc_num == 1:
            start_ep = 1
        else:
            offset = 1 if has_double_pilot else 0
            start_ep = (disc_num - 1) * eps_per_disc + 1 - offset
            if has_next_seasons:
                while start_ep > max_season_ep:
                    next_s = min((s for s in all_seasons if s > cur_season), default=None)
                    if next_s is None:
                        break
                    start_ep -= max_season_ep
                    cur_season = next_s
                    s_eps, max_season_ep = _season_eps(cur_season)
            # Never start so late that this disc's episode-length tracks run off the end of the
            # season when staying within a single explicit/final season.
            has_more_after_cur = (not has_explicit_season) and any(s > cur_season for s in all_seasons)
            own_segments = own_episode_tracks * 2 if is_paired_cartoon else own_episode_tracks
            if (not has_more_after_cur) and (sizing_applies or is_short_format) and not is_paired_cartoon and own_episode_tracks and start_ep + own_episode_tracks - 1 > max_season_ep:
                shifted = max(1, max_season_ep - own_episode_tracks + 1)
                logger.warning(
                    "Disc %s of '%s' S%02d would overflow the season (start E%d + %d tracks > E%d); "
                    "aligning to end of season (start E%d)",
                    disc_num, show_name, cur_season, start_ep, own_episode_tracks, max_season_ep, shifted,
                )
                start_ep = shifted
            elif (
                (not has_more_after_cur)
                and (is_short_format or is_paired_cartoon)
                and own_segments >= 10
                and max_season_ep > 0
                and start_ep + own_segments - 1 < max_season_ep
                and (max_season_ep - own_segments) <= (disc_num - 1) * 14
                and (max_season_ep - own_segments) % 2 == 0
            ):
                # 2-disc 26-segment cartoon seasons (e.g. 7 half-hour shows / 14 segments on Disc 1,
                # 6 half-hour shows / 12 segments on Disc 2) leave a 2-segment tail if Disc 2 starts at E13.
                shifted = max_season_ep - own_segments + 1
                logger.info(
                    "Disc %s of '%s' S%02d (%d segments) aligned to final season boundary (start E%d to E%d)",
                    disc_num, show_name, cur_season, own_segments, shifted, max_season_ep,
                )
                start_ep = shifted

        current_ep = start_ep
        mapped_results = []

        for idx, track in enumerate(tracks):
            dur = track.get("duration_seconds", 0)
            track_id = track.get("id") or f"t{idx+1:02d}"
            raw_fn = track.get("raw_filename", "")
            t_idx = track.get("track_index")
            display_track_num = (t_idx + 1) if t_idx is not None else (idx + 1)

            # 0. Check for duplicate DVD title cuts
            if idx in duplicate_indices:
                mapped_results.append({
                    "track_id": track_id,
                    "canonical_show": show_name,
                    "canonical_season": cur_season,
                    "canonical_episode": None,
                    "canonical_title": f"Duplicate Play-All Track ({raw_fn})",
                    "is_multi_segment": False,
                    "is_duplicate_cut": True,
                    "second_episode": None,
                    "second_title": None,
                    "confidence": 0.99,
                    "reasoning": f"Duplicate DVD title cut ({raw_fn}, {dur // 60}m {dur % 60}s) detected; excluded in favor of primary track"
                })
                continue

            # 1. Bonus feature / Extra detection:
            if looks_like_extra(dur):
                mapped_results.append({
                    "track_id": track_id,
                    "canonical_show": show_name,
                    "canonical_season": cur_season,
                    "canonical_episode": None,
                    "canonical_title": f"Special Feature {display_track_num}",
                    "is_multi_segment": False,
                    "second_episode": None,
                    "second_title": None,
                    "confidence": 0.95,
                    "reasoning": f"Bonus / Extra track detected by short runtime ({dur // 60}m {dur % 60}s)"
                })
                continue

            # 2. Check if we have exceeded the current season's canonical episode count
            if current_ep > max_season_ep:
                next_s = None
                if not has_explicit_season:
                    next_s = min((s for s in all_seasons if s > cur_season), default=None)
                if next_s is not None:
                    cur_season = next_s
                    s_eps, max_season_ep = _season_eps(cur_season)
                    current_ep = 1
                else:
                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": show_name,
                        "canonical_season": cur_season,
                        "canonical_episode": None,
                        "canonical_title": f"Special Feature {display_track_num}",
                        "is_multi_segment": False,
                        "second_episode": None,
                        "second_title": None,
                        "confidence": 0.95,
                        "reasoning": f"Track exceeded season episode count ({max_season_ep}); classified as Special Feature"
                    })
                    continue

            # 3. Special case for Rocko's Modern Life Season 3 Disc 2 DVD track arrangement:
            # On the DVD, the paired wedding special "The Big Question & The Big Answer" (E20-E21)
            # is pressed on Track 5 before the full-length special "Wacky Delly" (E19) on Track 7.
            if "Rocko" in show_name and cur_season == 3 and disc_num == 2:
                if current_ep == 19:
                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": show_name,
                        "canonical_season": cur_season,
                        "canonical_episode": 20,
                        "canonical_title": "The Big Question",
                        "is_multi_segment": True,
                        "second_episode": 21,
                        "second_title": "The Big Answer",
                        "confidence": 0.99,
                        "reasoning": "Rocko S03 Disc 2: matched paired segments S03E20-E21 'The Big Question & The Big Answer' on DVD track"
                    })
                    current_ep = 20
                    continue
                elif current_ep == 20:
                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": show_name,
                        "canonical_season": cur_season,
                        "canonical_episode": 19,
                        "canonical_title": "Wacky Delly",
                        "is_multi_segment": False,
                        "second_episode": None,
                        "second_title": None,
                        "confidence": 0.99,
                        "reasoning": "Rocko S03 Disc 2: matched full-length special S03E19 'Wacky Delly' on DVD track"
                    })
                    current_ep = 22
                    continue

            # 4. Paired cartoon segments (e.g. Rocko, SpongeBob 2x11-min segments in 1x25-min track)
            if is_paired_cartoon and dur >= 1000 and current_ep < max_season_ep:
                ep1 = next((e for e in s_eps if e["episode"] == current_ep), None)
                ep2 = next((e for e in s_eps if e["episode"] == current_ep + 1), None)
                t1 = ep1["title"] if ep1 else f"Episode {current_ep}"
                t2 = ep2["title"] if ep2 else f"Episode {current_ep + 1}"

                mapped_results.append({
                    "track_id": track_id,
                    "canonical_show": show_name,
                    "canonical_season": cur_season,
                    "canonical_episode": current_ep,
                    "canonical_title": t1,
                    "is_multi_segment": True,
                    "second_episode": current_ep + 1,
                    "second_title": t2,
                    "confidence": 0.95,  # High catalog confidence; avoids exhausting free-tier Gemini API quota
                    "reasoning": f"Matched paired cartoon segments S{cur_season:02d}E{current_ep:02d}-E{current_ep+1:02d} '{t1} & {t2}' ({dur // 60}m) via TVMaze DVD order"
                })
                current_ep += 2
                continue

            # 4. Double-length episode (e.g. 90m pilot or finale): duration >= 1.6 * typical AND >= 2400s (capped at 2.2x typical so 3+ episode marathons are never claimed as 2-part episodes)
            max_double_dur = int(typical_dur * 2.2)
            if typical_dur * 1.6 <= dur <= max_double_dur and dur >= 2400 and current_ep <= max_season_ep:
                ep1 = next((e for e in s_eps if e["episode"] == current_ep), None)
                if ep1 and ep1.get("runtime", 0) >= 70:
                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": show_name,
                        "canonical_season": cur_season,
                        "canonical_episode": current_ep,
                        "canonical_title": ep1["title"],
                        "is_multi_segment": False,
                        "second_episode": None,
                        "second_title": None,
                        "confidence": 0.99,
                        "reasoning": f"Feature-length episode S{cur_season:02d}E{current_ep:02d} ({dur // 60}m) matched via catalog DVD order"
                    })
                    current_ep += 1
                    continue

                if current_ep < max_season_ep:
                    ep2 = next((e for e in s_eps if e["episode"] == current_ep + 1), None)
                    t1 = ep1["title"] if ep1 else f"Episode {current_ep}"
                    t2 = ep2["title"] if ep2 else f"Episode {current_ep + 1}"

                    mapped_results.append({
                        "track_id": track_id,
                        "canonical_show": show_name,
                        "canonical_season": cur_season,
                        "canonical_episode": current_ep,
                        "canonical_title": t1,
                        "is_multi_segment": True,
                        "second_episode": current_ep + 1,
                        "second_title": t2,
                        "confidence": 0.99,
                        "reasoning": f"Double-length episode S{cur_season:02d}E{current_ep:02d}-E{current_ep+1:02d} ({dur // 60}m) matched via catalog DVD order"
                    })
                    current_ep += 2
                    continue

            # 5. Standard single episode
            ep = next((e for e in s_eps if e["episode"] == current_ep), None)
            ep_title = ep["title"] if ep else f"Episode {current_ep}"
            conf = 0.98 if ep else 0.40

            mapped_results.append({
                "track_id": track_id,
                "canonical_show": show_name,
                "canonical_season": cur_season,
                "canonical_episode": current_ep,
                "canonical_title": ep_title,
                "is_multi_segment": False,
                "second_episode": None,
                "second_title": None,
                "confidence": conf,
                "reasoning": f"Matched S{cur_season:02d}E{current_ep:02d} ({dur // 60}m) via TVMaze DVD order"
            })
            current_ep += 1

        return mapped_results
