import asyncio
import hashlib
import logging
import re
import time
from typing import Optional

import httpx

logger = logging.getLogger("agrm.plex_ordering")

EXPECTED_ORDERING = "tmdbAiring"
EXPECTED_ORDERING_LABEL = "The Movie Database (Aired)"

_ORDERING_FALLBACK_LABELS = {
    "": "Library default",
    "tmdbAiring": "The Movie Database (Aired)",
    "aired": "TheTVDB (Aired)",
    "tvdbAiring": "TheTVDB (Aired)",
    "tvdbDvd": "TheTVDB (DVD)",
    "dvd": "TheTVDB (DVD)",
    "tvdbCombined": "TheTVDB (Combined)",
    "tvdbAbsolute": "TheTVDB (Absolute)",
    "absolute": "TheTVDB (Absolute)",
}


def clean_plex_token(token: Optional[str]) -> str:
    clean = (token or "").strip()
    if clean.lower().startswith("x-plex-token:"):
        clean = clean.split(":", 1)[1].strip()
    return clean


def parse_enum_values(enum_str: Optional[str]) -> list[dict]:
    if not enum_str:
        return []
    options: list[dict] = []
    for part in str(enum_str).split("|"):
        if ":" not in part:
            continue
        value, label = part.split(":", 1)
        clean_label = re.sub(r"^Deprecated\s*-\s*", "", label.strip(), flags=re.IGNORECASE)
        options.append({"value": value.strip(), "label": clean_label or value.strip()})
    return options


def resolve_ordering_label(value: str, enum_options: Optional[list[dict]] = None) -> str:
    val = (value or "").strip()
    if enum_options:
        for opt in enum_options:
            if opt.get("value") == val and opt.get("label"):
                return opt["label"]
    if val in _ORDERING_FALLBACK_LABELS:
        return _ORDERING_FALLBACK_LABELS[val]
    if val.startswith("tmdbGroup-"):
        return "TMDB Episode Group"
    return val or "Library default"


def normalize_show_title(title: Optional[str]) -> str:
    raw = (title or "").strip()
    raw = re.sub(r"\s*\(\d{4}\)\s*$", "", raw)
    return re.sub(r"[^a-z0-9]", "", raw.lower())


def strip_leading_the(norm: str) -> str:
    if norm.startswith("the") and len(norm) > 3:
        return norm[3:]
    return norm


class PlexOrderingService:
    """
    Inspects and updates Plex TV show episode ordering preferences (`showOrdering`)
    so exports and series progress stay aligned with TMDB (Aired) order.
    """

    def __init__(
        self,
        cache_ttl_seconds: float = 60.0,
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.cache_ttl_seconds = cache_ttl_seconds
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._sections_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
        self._show_prefs_cache: dict[tuple[str, str, str], tuple[float, dict]] = {}

    def _cache_key(self, plex_url: str, plex_token: str) -> tuple[str, str]:
        digest = hashlib.sha256(plex_token.encode("utf-8")).hexdigest()[:16]
        return (plex_url, digest)

    def invalidate_cache(self, rating_key: Optional[str] = None) -> None:
        if rating_key is None:
            self._sections_cache.clear()
            self._show_prefs_cache.clear()
            return
        rk_str = str(rating_key)
        stale_keys = [k for k in self._show_prefs_cache if k[2] == rk_str]
        for k in stale_keys:
            self._show_prefs_cache.pop(k, None)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout_seconds, transport=self._transport)

    async def _plex_get_json(
        self,
        client: httpx.AsyncClient,
        plex_url: str,
        plex_token: str,
        path: str,
        params: Optional[dict] = None,
    ) -> dict:
        headers = {"Accept": "application/json", "X-Plex-Token": plex_token}
        res = await client.get(f"{plex_url}{path}", headers=headers, params=params)
        res.raise_for_status()
        return res.json()

    async def _get_tv_sections(
        self,
        client: httpx.AsyncClient,
        plex_url: str,
        plex_token: str,
    ) -> list[dict]:
        ck = self._cache_key(plex_url, plex_token)
        now = time.monotonic()
        cached = self._sections_cache.get(ck)
        if cached and (now - cached[0]) < self.cache_ttl_seconds:
            return cached[1]

        secs_data = await self._plex_get_json(client, plex_url, plex_token, "/library/sections")
        directories = secs_data.get("MediaContainer", {}).get("Directory", []) or []
        tv_dirs = [d for d in directories if d.get("type") == "show" and d.get("key") is not None]

        sections: list[dict] = []
        for d in tv_dirs:
            sec_key = str(d["key"])
            sec_title = d.get("title") or f"Section {sec_key}"
            sec_agent = d.get("agent") or ""

            library_default = ""
            enum_options: list[dict] = []
            try:
                prefs_data = await self._plex_get_json(
                    client, plex_url, plex_token, f"/library/sections/{sec_key}/prefs"
                )
                settings = prefs_data.get("MediaContainer", {}).get("Setting", []) or []
                so = next((p for p in settings if p.get("id") == "showOrdering"), None)
                if so is not None:
                    library_default = str(so.get("value") or so.get("default") or "").strip()
                    enum_options = parse_enum_values(so.get("enumValues"))
            except Exception as exc:
                logger.warning("Failed to fetch Plex section %s prefs: %s", sec_key, exc)

            if not library_default:
                library_default = EXPECTED_ORDERING

            library_default_label = resolve_ordering_label(library_default, enum_options)

            shows_list: list[dict] = []
            try:
                all_data = await self._plex_get_json(
                    client, plex_url, plex_token, f"/library/sections/{sec_key}/all"
                )
                items = all_data.get("MediaContainer", {}).get("Metadata", []) or []
                for item in items:
                    rk = item.get("ratingKey")
                    title = item.get("title") or ""
                    if rk is None or not title:
                        continue
                    norm = normalize_show_title(title)
                    shows_list.append({
                        "rating_key": str(rk),
                        "title": title,
                        "year": item.get("year"),
                        "norm": norm,
                        "norm_no_the": strip_leading_the(norm),
                    })
            except Exception as exc:
                logger.warning("Failed to fetch Plex section %s shows: %s", sec_key, exc)

            sections.append({
                "key": sec_key,
                "title": sec_title,
                "agent": sec_agent,
                "library_default": library_default,
                "library_default_label": library_default_label,
                "shows": shows_list,
            })

        self._sections_cache[ck] = (now, sections)
        return sections

    def _match_show_in_sections(
        self,
        sections: list[dict],
        norm_title: str,
        year: Optional[int],
    ) -> Optional[tuple[dict, dict]]:
        if not norm_title:
            return None
        norm_no_the = strip_leading_the(norm_title)

        best_exact_no_year: Optional[tuple[dict, dict]] = None
        best_no_the: Optional[tuple[dict, dict]] = None

        for sec in sections:
            for sh in sec.get("shows", []):
                if sh["norm"] == norm_title:
                    if year is not None and sh.get("year") is not None and int(sh["year"]) == int(year):
                        return sec, sh
                    if best_exact_no_year is None:
                        best_exact_no_year = (sec, sh)
                elif sh["norm_no_the"] == norm_no_the and best_no_the is None:
                    best_no_the = (sec, sh)

        return best_exact_no_year or best_no_the

    async def _get_show_ordering_pref(
        self,
        client: httpx.AsyncClient,
        plex_url: str,
        plex_token: str,
        rating_key: str,
    ) -> dict:
        base_ck = self._cache_key(plex_url, plex_token)
        ck = (base_ck[0], base_ck[1], str(rating_key))
        now = time.monotonic()
        cached = self._show_prefs_cache.get(ck)
        if cached and (now - cached[0]) < self.cache_ttl_seconds:
            return cached[1]

        detail = await self._plex_get_json(
            client,
            plex_url,
            plex_token,
            f"/library/metadata/{rating_key}",
            params={"includePreferences": "1"},
        )
        meta_list = detail.get("MediaContainer", {}).get("Metadata", []) or []
        meta = meta_list[0] if meta_list else {}
        prefs = meta.get("Preferences", {}).get("Setting", []) or []
        so = next((p for p in prefs if p.get("id") == "showOrdering"), None)
        show_setting = str(so.get("value") or "").strip() if so else ""
        available_orderings = parse_enum_values(so.get("enumValues")) if so else []

        result = {
            "show_setting": show_setting,
            "available_orderings": available_orderings,
        }
        self._show_prefs_cache[ck] = (now, result)
        return result

    async def list_tv_shows(
        self,
        plex_url: str,
        plex_token: str,
    ) -> list[dict]:
        """Returns deduplicated TV shows across all Plex TV library sections (uses TTL cache)."""
        clean_url = (plex_url or "").strip().rstrip("/")
        clean_token = clean_plex_token(plex_token)
        if not clean_url or not clean_token:
            return []
        try:
            async with self._client() as client:
                sections = await self._get_tv_sections(client, clean_url, clean_token)
        except Exception as exc:
            logger.warning("Failed to list Plex TV shows at %s: %s", clean_url, exc)
            return []

        seen: set[str] = set()
        shows: list[dict] = []
        for sec in sections:
            sec_title = sec.get("title") or "TV Shows"
            for sh in sec.get("shows", []):
                norm = sh.get("norm") or normalize_show_title(sh.get("title"))
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                shows.append({
                    "title": sh["title"],
                    "year": sh.get("year"),
                    "section_title": sec_title,
                    "rating_key": sh.get("rating_key"),
                })
        shows.sort(key=lambda item: (item["title"] or "").lower())
        return shows

    async def check_shows_ordering(
        self,
        plex_url: str,
        plex_token: str,
        shows: list[tuple[str, Optional[int]]],
    ) -> dict[str, dict]:
        clean_url = (plex_url or "").strip().rstrip("/")
        clean_token = clean_plex_token(plex_token)
        if not clean_url or not clean_token:
            return {}

        deduped: dict[str, tuple[str, Optional[int]]] = {}
        for title, year in shows:
            norm = normalize_show_title(title)
            if not norm:
                continue
            if norm not in deduped or (deduped[norm][1] is None and year is not None):
                deduped[norm] = (title, year)

        if not deduped:
            return {}

        try:
            async with self._client() as client:
                sections = await self._get_tv_sections(client, clean_url, clean_token)
                primary_section = next(
                    (s for s in sections if (s.get("title") or "").strip().lower() == "tv shows"),
                    sections[0] if sections else None,
                )

                sem = asyncio.Semaphore(4)

                async def _inspect(norm_key: str, raw_title: str, raw_year: Optional[int]) -> tuple[str, dict]:
                    matched = self._match_show_in_sections(sections, norm_key, raw_year)
                    if matched is None:
                        sec = primary_section
                        lib_def = sec["library_default"] if sec else EXPECTED_ORDERING
                        lib_def_label = (
                            sec["library_default_label"]
                            if sec
                            else EXPECTED_ORDERING_LABEL
                        )
                        return norm_key, {
                            "checked": True,
                            "configured": True,
                            "in_plex": False,
                            "show_title": raw_title,
                            "plex_title": None,
                            "rating_key": None,
                            "section_key": sec["key"] if sec else None,
                            "section_title": sec["title"] if sec else None,
                            "library_default": lib_def,
                            "library_default_label": lib_def_label,
                            "show_setting": "",
                            "effective_ordering": lib_def,
                            "effective_label": lib_def_label,
                            "expected_ordering": EXPECTED_ORDERING,
                            "expected_label": EXPECTED_ORDERING_LABEL,
                            "consistent": lib_def == EXPECTED_ORDERING,
                            "can_auto_fix": False,
                            "available_orderings": [],
                            "error": None,
                        }

                    sec, sh = matched
                    rk = sh["rating_key"]
                    async with sem:
                        pref = await self._get_show_ordering_pref(client, clean_url, clean_token, rk)
                    show_setting = pref["show_setting"]
                    available = pref["available_orderings"]
                    lib_def = sec["library_default"] or EXPECTED_ORDERING
                    lib_def_label = sec["library_default_label"] or EXPECTED_ORDERING_LABEL
                    effective = show_setting or lib_def
                    effective_label = (
                        resolve_ordering_label(show_setting, available)
                        if show_setting
                        else lib_def_label
                    )

                    return norm_key, {
                        "checked": True,
                        "configured": True,
                        "in_plex": True,
                        "show_title": raw_title,
                        "plex_title": sh["title"],
                        "rating_key": rk,
                        "section_key": sec["key"],
                        "section_title": sec["title"],
                        "library_default": lib_def,
                        "library_default_label": lib_def_label,
                        "show_setting": show_setting,
                        "effective_ordering": effective,
                        "effective_label": effective_label,
                        "expected_ordering": EXPECTED_ORDERING,
                        "expected_label": EXPECTED_ORDERING_LABEL,
                        "consistent": effective == EXPECTED_ORDERING,
                        "can_auto_fix": bool(rk),
                        "available_orderings": available,
                        "error": None,
                    }

                pairs = await asyncio.gather(
                    *[_inspect(nk, rt, ry) for nk, (rt, ry) in deduped.items()]
                )
                return dict(pairs)
        except Exception as exc:
            logger.warning("Failed to verify Plex episode ordering at %s: %s", clean_url, exc)
            return {
                nk: {
                    "checked": False,
                    "configured": True,
                    "in_plex": False,
                    "show_title": rt,
                    "plex_title": None,
                    "rating_key": None,
                    "section_key": None,
                    "section_title": None,
                    "library_default": None,
                    "library_default_label": None,
                    "show_setting": None,
                    "effective_ordering": None,
                    "effective_label": None,
                    "expected_ordering": EXPECTED_ORDERING,
                    "expected_label": EXPECTED_ORDERING_LABEL,
                    "consistent": True,
                    "can_auto_fix": False,
                    "available_orderings": [],
                    "error": str(exc),
                }
                for nk, (rt, _ry) in deduped.items()
            }

    async def set_show_ordering(
        self,
        plex_url: str,
        plex_token: str,
        rating_key: str,
        ordering: str = EXPECTED_ORDERING,
        refresh_metadata: bool = True,
    ) -> dict:
        clean_url = (plex_url or "").strip().rstrip("/")
        clean_token = clean_plex_token(plex_token)
        if not clean_url or not clean_token:
            raise ValueError("Plex URL and token must be configured.")
        rk = str(rating_key or "").strip()
        if not rk:
            raise ValueError("Plex rating_key is required.")

        headers = {"Accept": "application/json", "X-Plex-Token": clean_token}
        target_ordering = (ordering or EXPECTED_ORDERING).strip()

        async with self._client() as client:
            put_res = await client.put(
                f"{clean_url}/library/metadata/{rk}/prefs",
                headers=headers,
                params={"showOrdering": target_ordering},
            )
            if put_res.status_code not in (200, 204):
                raise RuntimeError(
                    f"Plex rejected showOrdering update (HTTP {put_res.status_code})."
                )

            self.invalidate_cache(rk)

            refreshed = False
            if refresh_metadata:
                try:
                    ref_res = await client.put(
                        f"{clean_url}/library/metadata/{rk}/refresh",
                        headers=headers,
                    )
                    refreshed = ref_res.status_code in (200, 204)
                except Exception as exc:
                    logger.warning(
                        "Plex showOrdering updated for %s, but metadata refresh failed: %s",
                        rk,
                        exc,
                    )

            pref = await self._get_show_ordering_pref(client, clean_url, clean_token, rk)
            show_setting = pref["show_setting"]
            available = pref["available_orderings"]
            effective = show_setting or EXPECTED_ORDERING
            effective_label = resolve_ordering_label(effective, available)

            return {
                "status": "updated",
                "rating_key": rk,
                "show_setting": show_setting,
                "effective_ordering": effective,
                "effective_label": effective_label,
                "refreshed": refreshed,
            }
