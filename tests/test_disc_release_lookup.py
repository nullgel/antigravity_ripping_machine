import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.intelligence.disc_release_lookup import (
    _extract_home_media_excerpts,
    apply_manual_override,
    compute_effective_unreleased_seasons,
    lookup_disc_release_availability,
    save_disc_release_record,
)


def test_extract_home_media_excerpts_strips_refs_and_finds_followup_links():
    wikitext = """
== Premise ==
A show about Springfield.

== Home media ==
{{Main|List of The Simpsons home video releases}}
<!-- editorial comment -->
Seasons 1 through 20 were released on DVD.<ref name="dvd">Some citation</ref>
<ref name="self"/>
=== Blu-ray ===
Select seasons received Blu-ray sets.

== Reception ==
Widely acclaimed.
"""
    excerpt, followups = _extract_home_media_excerpts(wikitext, "The Simpsons")
    assert "Seasons 1 through 20 were released on DVD." in excerpt
    assert "=== Blu-ray ===" in excerpt
    assert "Widely acclaimed" not in excerpt
    assert "<ref" not in excerpt
    assert "editorial comment" not in excerpt
    assert "List of The Simpsons home video releases" in followups


@pytest.mark.asyncio
async def test_lookup_disc_release_availability_parses_and_gates_confidence():
    fake_fetcher = MagicMock()
    fake_fetcher._fetch_wikipedia_wikitexts = AsyncMock(
        return_value={
            "The Simpsons": "== Home media ==\nSeasons 1–20 were released on DVD; seasons 21+ have not been released."
        }
    )

    high_conf_response = MagicMock()
    high_conf_response.text = json.dumps({
        "released_seasons": list(range(1, 21)),
        "unreleased_seasons": list(range(21, 31)),
        "confidence": 0.95,
        "notes": "Seasons 1–20 were released on DVD/Blu-ray; Seasons 21–30 were never released on disc.",
    })
    fake_gemini = MagicMock()
    fake_gemini.model_name = "gemini-test"
    fake_gemini.client = MagicMock()
    fake_gemini.client.models = MagicMock()
    fake_gemini.client.models.generate_content = MagicMock(return_value=high_conf_response)
    fake_gemini._strip_markdown_json_fences = lambda s: s

    result = await lookup_disc_release_availability(
        fake_fetcher,
        fake_gemini,
        "The Simpsons",
        1989,
        list(range(1, 31)),
    )
    assert result is not None
    assert result["auto_source"] == "wikipedia+gemini"
    assert result["auto_unreleased_seasons"] == list(range(21, 31))
    assert result["auto_released_seasons"] == list(range(1, 21))
    assert result["auto_checked_at"]

    # Low confidence (< 0.80 with Wikipedia context) must clear auto_unreleased_seasons
    low_conf_response = MagicMock()
    low_conf_response.text = json.dumps({
        "released_seasons": [1, 2],
        "unreleased_seasons": [3, 4],
        "confidence": 0.65,
        "notes": "Uncertain release history.",
    })
    fake_gemini.client.models.generate_content = MagicMock(return_value=low_conf_response)

    low_result = await lookup_disc_release_availability(
        fake_fetcher,
        fake_gemini,
        "Obscure Show",
        2010,
        [1, 2, 3, 4],
    )
    assert low_result is not None
    assert low_result["auto_unreleased_seasons"] == []
    assert low_result["auto_confidence"] == 0.65


def test_compute_effective_unreleased_seasons_and_manual_overrides():
    record = {
        "show_title": "Test Show",
        "auto_unreleased_seasons": [3, 4, 5],
        "manual_excluded_seasons": [],
        "manual_included_seasons": [],
    }
    # Season 3 is already covered (owned/staged) so auto-exclusion must NOT hide it
    assert compute_effective_unreleased_seasons(record, [1, 2, 3, 4, 5], {3}) == {4, 5}

    # Manual exclude overrides even a covered season
    rec_ex = apply_manual_override(record, "Test Show", season=2, on_disc=False)
    assert compute_effective_unreleased_seasons(rec_ex, [1, 2, 3, 4, 5], {2, 3}) == {2, 4, 5}

    # Manual include overrides auto_unreleased
    rec_inc = apply_manual_override(rec_ex, "Test Show", season=4, on_disc=True)
    assert compute_effective_unreleased_seasons(rec_inc, [1, 2, 3, 4, 5], {2, 3}) == {2, 5}

    # Reset clears manual overrides while preserving auto_*
    rec_reset = apply_manual_override(rec_inc, "Test Show", reset=True)
    assert rec_reset["manual_excluded_seasons"] == []
    assert rec_reset["manual_included_seasons"] == []
    assert rec_reset["auto_unreleased_seasons"] == [3, 4, 5]


@pytest.mark.asyncio
async def test_series_progress_hybrid_disc_release_endpoints(tmp_path: Path):
    fresh_store = JobStore(tmp_path / "test_disc_release.db")
    await fresh_store.init_db()
    client = TestClient(api_main.app)

    fake_show = {
        "id": 999,
        "title": "The Simpsons",
        "year": 1989,
        "episodes": [
            {"season": 1, "episode": 1, "title": "Simpsons Roasting", "runtime": 22},
            {"season": 2, "episode": 1, "title": "Bart Gets an F", "runtime": 22},
            {"season": 21, "episode": 1, "title": "Homer the Whopper", "runtime": 22},
            {"season": 22, "episode": 1, "title": "Elementary School Musical", "runtime": 22},
        ],
    }

    staged_tracks = [
        {
            "id": "sim_t1",
            "job_id": "job_sim_1",
            "disc_label": "SIMPSONS_S1",
            "media_type": "tv",
            "canonical_show": "The Simpsons",
            "canonical_season": 1,
            "canonical_episode": 1,
            "second_episode": None,
        },
        {
            "id": "sim_t2",
            "job_id": "job_sim_2",
            "disc_label": "SIMPSONS_S2",
            "media_type": "tv",
            "canonical_show": "The Simpsons",
            "canonical_season": 2,
            "canonical_episode": 1,
            "second_episode": None,
        },
    ]

    mock_refresh_result = {
        "show_title": "The Simpsons",
        "year": 1989,
        "auto_unreleased_seasons": [21, 22],
        "auto_released_seasons": [1, 2],
        "auto_notes": "Seasons 21+ never released on disc.",
        "auto_source": "wikipedia+gemini",
        "auto_confidence": 0.96,
        "auto_checked_at": "2026-12-21T12:00:00+00:00",
        "wiki_pages": ["List of The Simpsons home video releases"],
    }

    with (
        patch.object(api_main, "job_store", fresh_store),
        patch.object(api_main.settings, "media_dir", tmp_path),
        patch.object(fresh_store, "get_staged_tracks", new=AsyncMock(return_value=staged_tracks)),
        patch.object(api_main.metadata_fetcher, "search_show", new=AsyncMock(return_value=fake_show)),
        patch("backend.api.routers.staging._lookup_disc_release_availability", new=AsyncMock(return_value=mock_refresh_result)),
    ):
        # 1. Refresh populates cached auto result
        r_ref = client.post(
            "/api/staging/series-progress/disc-release/refresh",
            json={"show_title": "The Simpsons"},
        )
        assert r_ref.status_code == 200
        assert r_ref.json()["record"]["auto_unreleased_seasons"] == [21, 22]

        # 2. Progress tracker excludes S21 & S22 -> Complete Series!
        r_prog = client.get("/api/staging/series-progress")
        assert r_prog.status_code == 200
        data = r_prog.json()
        assert len(data) == 1
        simp = data[0]
        assert simp["total_seasons"] == 2
        assert simp["total_broadcast_seasons"] == 4
        assert simp["unreleased_seasons"] == 2
        assert simp["unreleased_episodes"] == 2
        assert simp["total_episodes"] == 2
        assert simp["missing_episodes"] == 0
        assert simp["disc_release"]["status"] == "checked"
        assert simp["disc_release"]["has_manual_overrides"] is False

        # 3. Manual override re-includes Season 21 -> missing_episodes becomes 1
        r_ov = client.post(
            "/api/staging/series-progress/disc-release/override",
            json={"show_title": "The Simpsons", "season": 21, "on_disc": True},
        )
        assert r_ov.status_code == 200
        assert r_ov.json()["record"]["manual_included_seasons"] == [21]

        r_prog2 = client.get("/api/staging/series-progress")
        simp2 = r_prog2.json()[0]
        assert simp2["total_seasons"] == 3
        assert simp2["unreleased_seasons"] == 1
        assert simp2["missing_episodes"] == 1
        assert simp2["disc_release"]["has_manual_overrides"] is True

        # 4. Refresh preserves manual override
        r_ref2 = client.post(
            "/api/staging/series-progress/disc-release/refresh",
            json={"show_title": "The Simpsons"},
        )
        assert r_ref2.status_code == 200
        assert r_ref2.json()["record"]["manual_included_seasons"] == [21]

        # 5. Reset clears manual overrides and restores auto exclusions
        r_reset = client.post(
            "/api/staging/series-progress/disc-release/override",
            json={"show_title": "The Simpsons", "reset": True},
        )
        assert r_reset.status_code == 200
        simp3 = client.get("/api/staging/series-progress").json()[0]
        assert simp3["unreleased_seasons"] == 2
        assert simp3["missing_episodes"] == 0
        assert simp3["disc_release"]["has_manual_overrides"] is False
