from unittest.mock import AsyncMock

import pytest

from backend.api import main as api_main
from backend.services.reidentifier import _resolve_canonical_episodes_for_disc


@pytest.mark.asyncio
async def test_resolve_canonical_episodes_generic_disc_label_uses_track_show_first(monkeypatch):
    flintstones_eps = [
        {"season": 2, "episode": 9, "title": "The Little White Lie"},
        {"season": 2, "episode": 10, "title": "Social Climbers"},
    ]
    bogus_disc_eps = [
        {"season": 1, "episode": 1, "title": "Bogus Disc Episode"},
    ]
    calls = []

    async def fake_get_canonical_episodes(show_name, season=None):
        calls.append((show_name, season))
        if show_name == "The Flintstones":
            return flintstones_eps
        if show_name == "Disc":
            return bogus_disc_eps
        return []

    monkeypatch.setattr(
        api_main.metadata_fetcher,
        "get_canonical_episodes",
        AsyncMock(side_effect=fake_get_canonical_episodes),
    )

    tracks = [
        {
            "track_id": "job1_t02",
            "canonical_show": "The Flintstones",
            "canonical_title": "Episode 22",
        },
        {
            "track_id": "job1_t03",
            "canonical_show": "The Flintstones",
            "canonical_title": "Episode 23",
        },
    ]

    resolved_show, episodes = await _resolve_canonical_episodes_for_disc("Disc", tracks)

    assert resolved_show == "The Flintstones"
    assert episodes == flintstones_eps
    assert all(name != "Disc" for name, _ in calls)


@pytest.mark.asyncio
async def test_resolve_canonical_episodes_numeric_label_uses_track_show_first(monkeypatch):
    flintstones_eps = [
        {"season": 2, "episode": 11, "title": "The Beauty Contest"},
    ]
    calls = []

    async def fake_get_canonical_episodes(show_name, season=None):
        calls.append((show_name, season))
        if show_name == "The Flintstones":
            return flintstones_eps
        return [{"season": 1, "episode": 1, "title": "Numeric Bogus"}]

    monkeypatch.setattr(
        api_main.metadata_fetcher,
        "get_canonical_episodes",
        AsyncMock(side_effect=fake_get_canonical_episodes),
    )

    tracks = [
        {"track_id": "job2_t02", "canonical_show": "The Flintstones", "canonical_title": ""},
    ]

    resolved_show, episodes = await _resolve_canonical_episodes_for_disc("7000080018", tracks)

    assert resolved_show == "The Flintstones"
    assert episodes == flintstones_eps
    assert all(name != "7000080018" for name, _ in calls)


@pytest.mark.asyncio
async def test_resolve_canonical_episodes_generic_disc_without_valid_tracks_skips_query(monkeypatch):
    mock_fetch = AsyncMock(return_value=[{"season": 1, "episode": 1, "title": "Bogus"}])
    monkeypatch.setattr(api_main.metadata_fetcher, "get_canonical_episodes", mock_fetch)

    tracks = [
        {"track_id": "job3_t02", "canonical_show": "Disc", "canonical_title": ""},
        {"track_id": "job3_t03", "canonical_show": "", "canonical_title": "Track 3"},
    ]

    resolved_show, episodes = await _resolve_canonical_episodes_for_disc("Disc", tracks)

    assert resolved_show == "Disc"
    assert episodes == []
    mock_fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_resolve_canonical_episodes_short_real_show_queries_when_no_track_candidates(monkeypatch):
    er_eps = [{"season": 1, "episode": 1, "title": "24 Hours"}]
    calls = []

    async def fake_get_canonical_episodes(show_name, season=None):
        calls.append((show_name, season))
        if show_name == "ER":
            return er_eps
        return []

    monkeypatch.setattr(
        api_main.metadata_fetcher,
        "get_canonical_episodes",
        AsyncMock(side_effect=fake_get_canonical_episodes),
    )

    tracks = [
        {"track_id": "job4_t02", "canonical_show": "", "canonical_title": "Track 2"},
    ]

    resolved_show, episodes = await _resolve_canonical_episodes_for_disc("ER", tracks)

    assert resolved_show == "ER"
    assert episodes == er_eps
    assert calls == [("ER", None)]


@pytest.mark.asyncio
async def test_resolve_canonical_episodes_normal_show_queries_show_hint_first(monkeypatch):
    regular_show_eps = [{"season": 1, "episode": 1, "title": "The Power"}]
    calls = []

    async def fake_get_canonical_episodes(show_name, season=None):
        calls.append((show_name, season))
        if show_name == "Regular Show":
            return regular_show_eps
        return []

    monkeypatch.setattr(
        api_main.metadata_fetcher,
        "get_canonical_episodes",
        AsyncMock(side_effect=fake_get_canonical_episodes),
    )

    tracks = [
        {"track_id": "job5_t02", "canonical_show": "Other Show", "canonical_title": "Other Ep"},
    ]

    resolved_show, episodes = await _resolve_canonical_episodes_for_disc("Regular Show", tracks)

    assert resolved_show == "Regular Show"
    assert episodes == regular_show_eps
    assert calls == [("Regular Show", None)]
