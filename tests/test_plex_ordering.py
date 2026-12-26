import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.file_organizer import FileOrganizer
from backend.intelligence.plex_ordering import PlexOrderingService

PLEX_BASE = "http://plex.local:32400"
PLEX_TOKEN = "test-token"

SHOW_ORDERING_ENUM = (
    ":Library default|tmdbAiring:The Movie Database (Aired)|"
    "tvdbAiring:Deprecated - TheTVDB (Aired)|tvdbDvd:Deprecated - TheTVDB (DVD)"
)


def _make_plex_mock(
    section_default: str = "tmdbAiring",
    show_overrides: dict[str, str] | None = None,
    fail_all: bool = False,
):
    overrides = dict(show_overrides or {})
    requests_log: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)
        requests_log.append((request.method, path, params))

        if fail_all:
            raise httpx.ConnectError("Plex unreachable")

        if request.method == "GET" and path == "/library/sections":
            return httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Directory": [
                            {"key": "3", "title": "TV Shows", "type": "show", "agent": "tv.plex.agents.series"},
                            {"key": "1", "title": "Movies", "type": "movie", "agent": "tv.plex.agents.movie"},
                        ]
                    }
                },
            )
        if request.method == "GET" and path == "/library/sections/3/prefs":
            return httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Setting": [
                            {
                                "id": "showOrdering",
                                "value": section_default,
                                "default": "tmdbAiring",
                                "enumValues": "tmdbAiring:The Movie Database|aired:Alternate",
                            }
                        ]
                    }
                },
            )
        if request.method == "GET" and path == "/library/sections/3/all":
            return httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Metadata": [
                            {"ratingKey": "101", "title": "Futurama", "year": 1999},
                            {"ratingKey": "102", "title": "Parks and Recreation", "year": 2009},
                            {"ratingKey": "103", "title": "The Simpsons", "year": 1989},
                        ]
                    }
                },
            )
        if request.method == "GET" and path.startswith("/library/metadata/"):
            rk = path.split("/")[3]
            return httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Metadata": [
                            {
                                "ratingKey": rk,
                                "Preferences": {
                                    "Setting": [
                                        {
                                            "id": "showOrdering",
                                            "value": overrides.get(rk, ""),
                                            "default": "",
                                            "enumValues": SHOW_ORDERING_ENUM,
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                },
            )
        if request.method == "PUT" and path.endswith("/prefs"):
            rk = path.split("/")[3]
            overrides[rk] = params.get("showOrdering", "")
            return httpx.Response(200)
        if request.method == "PUT" and path.endswith("/refresh"):
            return httpx.Response(200)

        return httpx.Response(404)

    return httpx.MockTransport(handler), requests_log, overrides


@pytest.mark.asyncio
async def test_check_shows_ordering_inherited_override_and_new_show():
    transport, _log, _ov = _make_plex_mock(
        section_default="tmdbAiring",
        show_overrides={"102": "tvdbAiring", "103": "tvdbDvd"},
    )
    svc = PlexOrderingService(transport=transport)

    result = await svc.check_shows_ordering(
        PLEX_BASE,
        PLEX_TOKEN,
        [
            ("Futurama", 1999),
            ("Parks and Recreation", 2009),
            ("The Simpsons", 1989),
            ("Brand New Show", 2025),
        ],
    )

    fut = result["futurama"]
    assert fut["checked"] is True
    assert fut["in_plex"] is True
    assert fut["consistent"] is True
    assert fut["effective_ordering"] == "tmdbAiring"
    assert fut["show_setting"] == ""

    parks = result["parksandrecreation"]
    assert parks["checked"] is True
    assert parks["in_plex"] is True
    assert parks["consistent"] is False
    assert parks["effective_ordering"] == "tvdbAiring"
    assert parks["effective_label"] == "TheTVDB (Aired)"
    assert parks["can_auto_fix"] is True
    assert parks["rating_key"] == "102"

    simpsons = result["thesimpsons"]
    assert simpsons["consistent"] is False
    assert simpsons["effective_ordering"] == "tvdbDvd"
    assert simpsons["effective_label"] == "TheTVDB (DVD)"

    brand_new = result["brandnewshow"]
    assert brand_new["checked"] is True
    assert brand_new["in_plex"] is False
    assert brand_new["consistent"] is True
    assert brand_new["can_auto_fix"] is False


@pytest.mark.asyncio
async def test_new_show_under_non_tmdb_library_default_warns_without_autofix():
    transport, _log, _ov = _make_plex_mock(section_default="aired")
    svc = PlexOrderingService(transport=transport)

    result = await svc.check_shows_ordering(PLEX_BASE, PLEX_TOKEN, [("Unadded Show", 2024)])
    entry = result["unaddedshow"]
    assert entry["checked"] is True
    assert entry["in_plex"] is False
    assert entry["consistent"] is False
    assert entry["can_auto_fix"] is False
    assert entry["effective_ordering"] == "aired"


@pytest.mark.asyncio
async def test_set_show_ordering_updates_refreshes_and_invalidates_cache():
    transport, req_log, _ov = _make_plex_mock(
        section_default="tmdbAiring",
        show_overrides={"102": "tvdbAiring"},
    )
    svc = PlexOrderingService(transport=transport)

    before = await svc.check_shows_ordering(PLEX_BASE, PLEX_TOKEN, [("Parks and Recreation", 2009)])
    assert before["parksandrecreation"]["consistent"] is False

    updated = await svc.set_show_ordering(PLEX_BASE, PLEX_TOKEN, "102", ordering="tmdbAiring", refresh_metadata=True)
    assert updated["status"] == "updated"
    assert updated["show_setting"] == "tmdbAiring"
    assert updated["effective_ordering"] == "tmdbAiring"
    assert updated["refreshed"] is True

    put_calls = [(m, p, q) for m, p, q in req_log if m == "PUT"]
    assert ("PUT", "/library/metadata/102/prefs", {"showOrdering": "tmdbAiring"}) in put_calls
    assert any(m == "PUT" and p == "/library/metadata/102/refresh" for m, p, _ in put_calls)

    after = await svc.check_shows_ordering(PLEX_BASE, PLEX_TOKEN, [("Parks and Recreation", 2009)])
    assert after["parksandrecreation"]["consistent"] is True
    assert after["parksandrecreation"]["show_setting"] == "tmdbAiring"


@pytest.mark.asyncio
async def test_unconfigured_and_unreachable_plex_degrade_gracefully():
    svc_empty = PlexOrderingService()
    assert await svc_empty.check_shows_ordering("", "", [("Futurama", 1999)]) == {}

    transport, _log, _ov = _make_plex_mock(fail_all=True)
    svc_down = PlexOrderingService(transport=transport)
    res = await svc_down.check_shows_ordering(PLEX_BASE, PLEX_TOKEN, [("Futurama", 1999)])
    assert res["futurama"]["checked"] is False
    assert res["futurama"]["consistent"] is True
    assert res["futurama"]["error"] is not None


@pytest.mark.asyncio
async def test_approve_and_approve_all_and_endpoint_and_series_progress(tmp_path: Path):
    media_dir = tmp_path / "media"
    staging_dir = tmp_path / "staging"
    media_dir.mkdir()
    staging_dir.mkdir()

    src = staging_dir / "parks_s01e01.mkv"
    src.write_bytes(b"video-data")

    store = JobStore(tmp_path / "test_po.db")
    await store.init_db()
    await store.create_job("job_po_1", "PARKS_S1D1", "DVD", "/dev/sr0")
    await store.add_track("trk_po_1", "job_po_1", 0, 1300, "parks_s01e01.mkv", str(src))
    await store.update_track(
        "trk_po_1",
        transcode_path=str(src),
        status="staged",
        media_type="tv",
        canonical_show="Parks and Recreation",
        canonical_season=1,
        canonical_episode=1,
        canonical_title="Pilot",
        year=2009,
    )

    transport, _log, _ov = _make_plex_mock(
        section_default="tmdbAiring",
        show_overrides={"102": "tvdbAiring"},
    )
    svc = PlexOrderingService(transport=transport)
    organizer = FileOrganizer(media_dir=media_dir, plex_url=PLEX_BASE, plex_token=PLEX_TOKEN)

    fake_show = {
        "id": 8592,
        "title": "Parks and Recreation",
        "year": 2009,
        "episodes": [{"season": 1, "episode": 1, "title": "Pilot", "runtime": 22}],
    }

    with (
        patch.object(api_main, "job_store", store),
        patch.object(api_main, "file_organizer", organizer),
        patch.object(api_main, "plex_ordering_service", svc),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
        patch.object(api_main.metadata_fetcher, "search_show", new=AsyncMock(return_value=fake_show)),
        patch.object(api_main.settings, "plex_refresh_on_export", False),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_main.app),
            base_url="http://test",
        ) as client:
            # Series progress attaches plex_ordering badge data
            sp_res = await client.get("/api/staging/series-progress")
            assert sp_res.status_code == 200
            sp_body = sp_res.json()
            assert len(sp_body) == 1
            assert sp_body[0]["plex_ordering"]["consistent"] is False
            assert sp_body[0]["plex_ordering"]["rating_key"] == "102"

            # Single approve returns 409 mismatch before moving file
            res1 = await client.post("/api/staging/approve", json={"track_id": "trk_po_1"})
            assert res1.status_code == 409
            assert res1.json()["status"] == "plex_ordering_mismatch"
            assert src.exists()

            # Bulk approve also returns 409 mismatch
            res_bulk = await client.post("/api/staging/approve_all", json={"track_ids": ["trk_po_1"]})
            assert res_bulk.status_code == 409
            assert res_bulk.json()["status"] == "plex_ordering_mismatch"
            assert src.exists()

            # Switch ordering via API endpoint
            upd = await client.post(
                "/api/plex/show-ordering",
                json={"rating_key": "102", "ordering": "tmdbAiring", "refresh_metadata": True},
            )
            assert upd.status_code == 200
            assert upd.json()["effective_ordering"] == "tmdbAiring"

            # Approve now succeeds cleanly
            res_ok = await client.post("/api/staging/approve", json={"track_id": "trk_po_1"})
            assert res_ok.status_code == 200
            assert res_ok.json()["status"] == "exported"
            assert not src.exists()
