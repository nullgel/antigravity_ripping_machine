import logging
import pytest
from backend.intelligence.metadata_fetcher import MetadataFetcher


def test_clean_disc_title_formats():
    fetcher = MetadataFetcher()

    # RICK_AND_MORTY_S4_D1 -> ('Rick And Morty', 4, 1)
    title, season, disc = fetcher.clean_disc_title("RICK_AND_MORTY_S4_D1")
    assert "Rick And Morty" in title
    assert season == 4
    assert disc == 1

    # FUTURAMA_SEASON_01 -> ('Futurama', 1, None)
    title2, season2, disc2 = fetcher.clean_disc_title("FUTURAMA_SEASON_01")
    assert "Futurama" in title2
    assert season2 == 1
    assert disc2 is None

    # ROCKOS_MODERN_LIFE_D2 -> ('Rockos Modern Life', 1, 2) (defaults to S1 if disc specified)
    title3, season3, disc3 = fetcher.clean_disc_title("ROCKOS_MODERN_LIFE_D2")
    assert "Rockos Modern Life" in title3
    assert season3 == 1
    assert disc3 == 2

    # STNGD5 -> ('Star Trek: The Next Generation', 1, 5)
    title4, season4, disc4 = fetcher.clean_disc_title("STNGD5")
    assert title4 == "Star Trek: The Next Generation"
    assert season4 == 1
    assert disc4 == 5

    # NEXTGEN2 -> ('Star Trek: The Next Generation', 1, 2)
    title5, season5, disc5 = fetcher.clean_disc_title("NEXTGEN2")
    assert title5 == "Star Trek: The Next Generation"
    assert season5 == 1
    assert disc5 == 2

    # Avatar compound and volume variations
    t_av1, s_av1, d_av1 = fetcher.clean_disc_title("AVATAR_AIRBENDER_BK1VOL1")
    assert t_av1 == "Avatar: The Last Airbender"

    # MakeMKV titles with parentheticals and title set codes
    t_cr1, s_cr1, d_cr1 = fetcher.clean_disc_title("The Critic (Disc 1)")
    assert t_cr1 == "The Critic"
    assert d_cr1 == 1

    t_cr2, s_cr2, d_cr2 = fetcher.clean_disc_title("The Critic (Disc 2)-D1")
    assert t_cr2 == "The Critic"
    assert d_cr2 == 2
    assert s_av1 == 1
    assert d_av1 == 1

    t_av2, s_av2, d_av2 = fetcher.clean_disc_title("AVATAR_B1_V4")
    assert t_av2 == "Avatar: The Last Airbender"
    assert s_av2 == 1
    assert d_av2 == 4

    t_av3, s_av3, d_av3 = fetcher.clean_disc_title("AVATAR_BK1_VOL3")
    assert t_av3 == "Avatar: The Last Airbender"
    assert s_av3 == 1
    assert d_av3 == 3

    t_av4, s_av4, d_av4 = fetcher.clean_disc_title("AVATAR_BK1_VOL5")
    assert t_av4 == "Avatar: The Last Airbender"
    assert s_av4 == 1
    assert d_av4 == 5

    t_av5, s_av5, d_av5 = fetcher.clean_disc_title("AVATAR_BOXSET")
    assert t_av5 == "Avatar: The Last Airbender"

    # Fused disc title alias check
    t_hm1, s_hm1, d_hm1 = fetcher.clean_disc_title("HOMEMOVIES_DISC1")
    assert t_hm1 == "Home Movies"
    assert s_hm1 == 1
    assert d_hm1 == 1


def test_map_disc_tracks_deterministically():
    fetcher = MetadataFetcher()
    fake_episodes = [
        {"season": 1, "episode": 1, "title": "Encounter at Farpoint (1)", "runtime": 45},
        {"season": 1, "episode": 2, "title": "Encounter at Farpoint (2)", "runtime": 45},
        {"season": 1, "episode": 3, "title": "The Naked Now", "runtime": 45},
        {"season": 1, "episode": 4, "title": "Code of Honor", "runtime": 45},
    ]

    tracks = [
        {"id": "t01", "duration_seconds": 5480, "track_index": 0},  # Double length
        {"id": "t02", "duration_seconds": 2740, "track_index": 1},  # Single
        {"id": "t03", "duration_seconds": 2745, "track_index": 2},  # Single
    ]

    results = fetcher.map_disc_tracks_deterministically(
        "Mock SciFi Show", 1, 1, tracks, fake_episodes
    )

    assert len(results) == 3
    assert results[0]["is_multi_segment"] is True
    assert results[0]["canonical_episode"] == 1
    assert results[0]["second_episode"] == 2
    assert results[1]["canonical_episode"] == 3
    assert results[2]["canonical_episode"] == 4


def test_map_disc_tracks_with_extras_disc7():
    fetcher = MetadataFetcher()
    # Canonical Season 1 with 26 episodes
    fake_episodes = [
        {"season": 1, "episode": i, "title": f"Episode {i}", "runtime": 45}
        for i in range(1, 27)
    ]
    fake_episodes[24]["title"] = "Conspiracy"
    fake_episodes[25]["title"] = "The Neutral Zone"

    # Disc 7: start_ep = (7-1)*4 + 1 = 25
    # Two 45m episodes, plus four 15-18m documentary featurettes
    tracks = [
        {"id": "t01", "duration_seconds": 2736, "track_index": 0},  # Ep 25
        {"id": "t02", "duration_seconds": 2734, "track_index": 1},  # Ep 26
        {"id": "t03", "duration_seconds": 1020, "track_index": 2},  # 17m extra
        {"id": "t04", "duration_seconds": 920, "track_index": 3},   # 15m extra
        {"id": "t05", "duration_seconds": 1050, "track_index": 4},  # 17.5m extra
        {"id": "t06", "duration_seconds": 1100, "track_index": 5},  # 18m extra
    ]

    results = fetcher.map_disc_tracks_deterministically(
        "Mock SciFi Show", 1, 7, tracks, fake_episodes
    )

    assert len(results) == 6
    # Track 1 -> Ep 25 (Conspiracy), single episode, NOT double
    assert results[0]["canonical_episode"] == 25
    assert results[0]["canonical_title"] == "Conspiracy"
    assert results[0]["is_multi_segment"] is False

    # Track 2 -> Ep 26 (The Neutral Zone), single episode
    assert results[1]["canonical_episode"] == 26
    assert results[1]["canonical_title"] == "The Neutral Zone"
    assert results[1]["is_multi_segment"] is False

    # Tracks 3-6 -> Classified as Special Features (canonical_episode is None)
    for r in results[2:]:
        assert r["canonical_episode"] is None
        assert "Special Feature" in r["canonical_title"]


def test_normalize_episodes_collapses_syndicated_splits():
    fetcher = MetadataFetcher()
    raw_eps = [
        {"season": 1, "number": 1, "name": "Encounter at Farpoint (1)", "runtime": 45, "summary": "Part 1"},
        {"season": 1, "number": 2, "name": "Encounter at Farpoint (2)", "runtime": 45, "summary": "Part 2"},
        {"season": 1, "number": 3, "name": "The Naked Now", "runtime": 45, "summary": "Ep 2"},
        {"season": 1, "number": 4, "name": "Code of Honor", "runtime": 45, "summary": "Ep 3"},
    ]
    normalized = fetcher._normalize_episodes([
        {"season": e["season"], "episode": e["number"], "title": e["name"], "summary": e["summary"], "runtime": e["runtime"]}
        for e in raw_eps
    ])
    assert len(normalized) == 3
    assert normalized[0]["episode"] == 1
    assert normalized[0]["title"] == "Encounter at Farpoint"
    assert normalized[0]["runtime"] == 90
    assert normalized[1]["episode"] == 2
    assert normalized[1]["title"] == "The Naked Now"
    assert normalized[2]["episode"] == 3
    assert normalized[2]["title"] == "Code of Honor"


def test_map_disc_tracks_tng_with_feature_pilot():
    fetcher = MetadataFetcher()
    canonical_25 = [
        {"season": 1, "episode": 1, "title": "Encounter at Farpoint", "runtime": 90},
        {"season": 1, "episode": 2, "title": "The Naked Now", "runtime": 45},
        {"season": 1, "episode": 3, "title": "Code of Honor", "runtime": 45},
        {"season": 1, "episode": 4, "title": "The Last Outpost", "runtime": 45},
        {"season": 1, "episode": 5, "title": "Where No One Has Gone Before", "runtime": 45},
        {"season": 1, "episode": 6, "title": "Lonely Among Us", "runtime": 45},
        {"season": 1, "episode": 7, "title": "Justice", "runtime": 45},
    ] + [
        {"season": 1, "episode": i, "title": f"Episode {i}", "runtime": 45} for i in range(8, 24)
    ] + [
        {"season": 1, "episode": 24, "title": "Conspiracy", "runtime": 45},
        {"season": 1, "episode": 25, "title": "The Neutral Zone", "runtime": 45}
    ]

    # Disc 1: Pilot (91m), Ep 2 (45m), Ep 3 (45m)
    d1_tracks = [
        {"id": "t1_01", "duration_seconds": 5473, "track_index": 0},
        {"id": "t1_02", "duration_seconds": 2954, "track_index": 1},
        {"id": "t1_03", "duration_seconds": 2730, "track_index": 2},
    ]
    d1_results = fetcher.map_disc_tracks_deterministically(
        "Star Trek: The Next Generation", 1, 1, d1_tracks, canonical_25
    )
    assert len(d1_results) == 3
    assert d1_results[0]["canonical_episode"] == 1
    assert d1_results[0]["is_multi_segment"] is False
    assert d1_results[0]["canonical_title"] == "Encounter at Farpoint"
    assert d1_results[1]["canonical_episode"] == 2
    assert d1_results[1]["canonical_title"] == "The Naked Now"
    assert d1_results[2]["canonical_episode"] == 3
    assert d1_results[2]["canonical_title"] == "Code of Honor"

    # Disc 2: Should start at Episode 4!
    d2_tracks = [
        {"id": "t2_01", "duration_seconds": 2736, "track_index": 0},
        {"id": "t2_02", "duration_seconds": 2736, "track_index": 1},
        {"id": "t2_03", "duration_seconds": 2733, "track_index": 2},
        {"id": "t2_04", "duration_seconds": 2734, "track_index": 3},
    ]
    d2_results = fetcher.map_disc_tracks_deterministically(
        "Star Trek: The Next Generation", 1, 2, d2_tracks, canonical_25
    )
    assert len(d2_results) == 4
    assert d2_results[0]["canonical_episode"] == 4
    assert d2_results[0]["canonical_title"] == "The Last Outpost"
    assert d2_results[1]["canonical_episode"] == 5
    assert d2_results[2]["canonical_episode"] == 6
    assert d2_results[3]["canonical_episode"] == 7

    # Disc 7: Should start at Episode 24, with extras excluded
    d7_tracks = [
        {"id": "t7_01", "duration_seconds": 2736, "track_index": 0},
        {"id": "t7_02", "duration_seconds": 2734, "track_index": 1},
        {"id": "t7_03", "duration_seconds": 1090, "track_index": 2},
        {"id": "t7_04", "duration_seconds": 927, "track_index": 3},
    ]
    d7_results = fetcher.map_disc_tracks_deterministically(
        "Star Trek: The Next Generation", 1, 7, d7_tracks, canonical_25
    )
    assert d7_results[0]["canonical_episode"] == 24
    assert d7_results[0]["canonical_title"] == "Conspiracy"
    assert d7_results[1]["canonical_episode"] == 25
    assert d7_results[1]["canonical_title"] == "The Neutral Zone"
    assert d7_results[2]["canonical_episode"] is None
    assert d7_results[3]["canonical_episode"] is None


def test_normalize_episodes_preserves_midseason_twoparters():
    fetcher = MetadataFetcher()
    # Season 3 mid-season two-parter (Future's End Part 1 & Part 2)
    raw_eps = [
        {"season": 3, "episode": 7, "title": "Sacred Ground", "summary": "", "runtime": 45},
        {"season": 3, "episode": 8, "title": "Future's End (Part 1)", "summary": "", "runtime": 45},
        {"season": 3, "episode": 9, "title": "Future's End (Part 2)", "summary": "", "runtime": 45},
        {"season": 3, "episode": 10, "title": "Warlord", "summary": "", "runtime": 45},
    ]
    normalized = fetcher._normalize_episodes(raw_eps)
    assert len(normalized) == 4
    assert normalized[1]["episode"] == 2
    assert normalized[1]["title"] == "Future's End (Part 1)"
    assert normalized[2]["episode"] == 3
    assert normalized[2]["title"] == "Future's End (Part 2)"
    assert normalized[3]["episode"] == 4
    assert normalized[3]["title"] == "Warlord"


def test_rocko_disc_title_and_paired_segments():
    fetcher = MetadataFetcher()
    fetcher.boxset_registry = None
    # Test fused label
    show, s, d = fetcher.clean_disc_title("ROCKOSMODERNLIFE_S3D2")
    assert "Rockos Modern Life" in show
    assert s == 3
    assert d == 2

    # Test paired cartoon segments
    fake_episodes = [
        {"season": 3, "episode": 1, "title": "Bye, Bye Birdie", "runtime": 15},
        {"season": 3, "episode": 2, "title": "Belch of Destiny", "runtime": 15},
        {"season": 3, "episode": 3, "title": "The Emperor's New Joe", "runtime": 15},
        {"season": 3, "episode": 4, "title": "Schnit-Heads", "runtime": 15},
    ]
    tracks = [
        {"id": "t01", "duration_seconds": 1540, "track_index": 0},
        {"id": "t02", "duration_seconds": 1520, "track_index": 3},
        {"id": "t03", "duration_seconds": 450, "track_index": 5},  # Short extra
    ]
    results = fetcher.map_disc_tracks_deterministically(
        "Rockos Modern Life", 3, 1, tracks, fake_episodes
    )
    assert len(results) == 3
    assert results[0]["is_multi_segment"] is True
    assert results[0]["canonical_episode"] == 1
    assert results[0]["second_episode"] == 2
    assert results[0]["canonical_title"] == "Bye, Bye Birdie"
    assert results[0]["second_title"] == "Belch of Destiny"
    assert results[1]["is_multi_segment"] is True
    assert results[1]["canonical_episode"] == 3
    assert results[1]["second_episode"] == 4
    assert results[2]["canonical_episode"] is None  # Extra


# ---------------------------------------------------------------------------
# Disc numbering when a disc does not hold the "default" 4 hour-long episodes.
# Regression: Severance S1 (9 eps on 3 discs x 3) was numbered E1-3, E5-7, E9 + two
# phantom "Special Features" because the mapper assumed 4 episodes per disc.
# ---------------------------------------------------------------------------

def _season(n_eps, runtime=50):
    return [{"season": 1, "episode": i, "title": f"Ep {i}", "runtime": runtime} for i in range(1, n_eps + 1)]


def _disc(n_tracks, base=2700):
    # distinct, episode-length (45-50 min) tracks
    return [{"id": f"t{i + 1:02d}", "duration_seconds": base + 37 * i, "track_index": i} for i in range(n_tracks)]


def _eps(results):
    return [r["canonical_episode"] for r in results]


def _map(n_eps, disc_number, n_tracks, show="Mock Prestige Drama"):
    return MetadataFetcher().map_disc_tracks_deterministically(
        show, 1, disc_number, _disc(n_tracks), _season(n_eps), raw_label=f"MOCK PRESTIGE DRAMA S1 D{disc_number}"
    )


def test_three_episodes_per_disc_season_of_nine():
    """The Severance case: 9 episodes on 3 discs of 3."""
    assert _eps(_map(9, 1, 3)) == [1, 2, 3]
    assert _eps(_map(9, 2, 3)) == [4, 5, 6]
    last = _map(9, 3, 3)
    assert _eps(last) == [7, 8, 9]
    assert not any("Special Feature" in r["canonical_title"] for r in last)


def test_five_episodes_per_disc_season_of_ten():
    assert _eps(_map(10, 1, 5)) == [1, 2, 3, 4, 5]
    assert _eps(_map(10, 2, 5)) == [6, 7, 8, 9, 10]


def test_short_final_disc_aligned_to_end_of_season():
    # 8 episodes, discs of 3 / 3 / 2: the last disc overflowed under the old 4-per-disc math and its
    # tracks were dropped as "Special Features". It must now align to the end of the season.
    # (Disc 2 of this layout is inherently ambiguous with a 4 / 4 layout that lost a track to a
    # partial rip, so we deliberately keep the legacy numbering there and do not assert on it.)
    last = _map(8, 3, 2)
    assert _eps(last) == [7, 8]
    assert not any("Special Feature" in r["canonical_title"] for r in last)


def test_legacy_four_per_disc_layouts_are_unchanged():
    # 10 episodes as 4 / 4 / 2 - the final short disc must still start at E9
    assert _eps(_map(10, 2, 4)) == [5, 6, 7, 8]
    assert _eps(_map(10, 3, 2)) == [9, 10]
    # 12 episodes as 4 / 4 / 4 where disc 2 is missing one track (partial rip): numbering must not shift
    assert _eps(_map(12, 2, 3)) == [5, 6, 7]


def test_overflowing_episode_length_tracks_are_never_silently_dropped():
    # More episode-length tracks than episodes left in the season must not be filed as extras
    # when shifting the disc back to the end of the season fits them all.
    res = _map(9, 3, 3)
    assert all(r["canonical_episode"] is not None for r in res)


@pytest.mark.asyncio
async def test_is_show_animated_fused_titles():
    fetcher = MetadataFetcher()
    try:
        # Known show name with space
        assert await fetcher.is_show_animated("Home Movies") is True

        # Fused single-word variant resolved via candidate split / alias
        assert await fetcher.is_show_animated("Homemovies") is True

        # Live-action drama must not be detected as animated
        assert await fetcher.is_show_animated("Homebodies") is False
        assert await fetcher.is_show_animated("Breaking Bad") is False
    finally:
        await fetcher.close()


def _ren_and_stimpy_catalog():
    return (
        [{"season": 1, "episode": i, "title": f"S1 Ep {i}", "runtime": 25} for i in range(1, 13)]
        + [{"season": 2, "episode": i, "title": f"S2 Ep {i}", "runtime": 25} for i in range(1, 20)]
        + [{"season": 3, "episode": i, "title": f"S3 Ep {i}", "runtime": 25} for i in range(1, 17)]
    )


def test_clean_disc_title_ren_and_stimpy_attached_digits():
    fetcher = MetadataFetcher()
    for idx in (1, 2, 3):
        title, season, disc = fetcher.clean_disc_title(f"REN_AND_STIMPY{idx}")
        assert title == "The Ren & Stimpy Show"
        assert season == 1
        assert disc == idx


def test_ren_and_stimpy_disc1_mixed_lengths_and_duplicate_cut():
    fetcher = MetadataFetcher()
    catalog = _ren_and_stimpy_catalog()
    tracks = [
        {"id": "d1_t01", "track_index": 0, "duration_seconds": 8768, "raw_filename": "B1_t00.mkv"},
        {"id": "d1_t02", "track_index": 1, "duration_seconds": 1408, "raw_filename": "D1_t01.mkv"},
        {"id": "d1_t03", "track_index": 2, "duration_seconds": 1408, "raw_filename": "D2_t02.mkv"},
        {"id": "d1_t04", "track_index": 3, "duration_seconds": 1484, "raw_filename": "D3_t03.mkv"},
        {"id": "d1_t05", "track_index": 4, "duration_seconds": 1410, "raw_filename": "D4_t04.mkv"},
        {"id": "d1_t06", "track_index": 5, "duration_seconds": 1584, "raw_filename": "D5_t05.mkv"},
        {"id": "d1_t07", "track_index": 6, "duration_seconds": 1471, "raw_filename": "D6_t06.mkv"},
        {"id": "d1_t08", "track_index": 7, "duration_seconds": 715, "raw_filename": "C2_t07.mkv"},
        {"id": "d1_t09", "track_index": 8, "duration_seconds": 851, "raw_filename": "C3_t08.mkv"},
        {"id": "d1_t10", "track_index": 9, "duration_seconds": 697, "raw_filename": "C1_t09.mkv"},
        {"id": "d1_t11", "track_index": 10, "duration_seconds": 557, "raw_filename": "A12_t10.mkv"},
        {"id": "d1_t12", "track_index": 11, "duration_seconds": 557, "raw_filename": "C4_t11.mkv"},
    ]
    from backend.intelligence.play_all_detector import detect_play_all_tracks

    initial = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 1, tracks, catalog, raw_label="REN_AND_STIMPY1"
    )
    play_all = detect_play_all_tracks(tracks, {m["track_id"]: m for m in initial}, "DVD")
    assert 0 in play_all

    filtered = [t for t in tracks if t["track_index"] not in play_all]
    mapped = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 1, filtered, catalog, raw_label="REN_AND_STIMPY1"
    )
    # First 10 tracks (D1..D6, C2, C3, C1, A12) must all map cleanly as S01E01..S01E10
    assert [(m["canonical_season"], m["canonical_episode"]) for m in mapped[:-1]] == [
        (1, ep) for ep in range(1, 11)
    ]
    assert all("Special Feature" not in m["canonical_title"] for m in mapped[:-1])
    # Only C4_t11 (same duration 557s immediately after A12_t10) is a duplicate cut
    assert mapped[-1]["is_duplicate_cut"] is True
    assert mapped[-1]["canonical_episode"] is None


def test_ren_and_stimpy_disc2_preserves_short_segments_and_rolls_season():
    fetcher = MetadataFetcher()
    catalog = _ren_and_stimpy_catalog()
    tracks = [
        {"id": "d2_t01", "track_index": 0, "duration_seconds": 6824, "raw_filename": "A1_t00.mkv"},
        {"id": "d2_t02", "track_index": 1, "duration_seconds": 1344, "raw_filename": "C1_t01.mkv"},
        {"id": "d2_t03", "track_index": 2, "duration_seconds": 1387, "raw_filename": "C2_t02.mkv"},
        {"id": "d2_t04", "track_index": 3, "duration_seconds": 1301, "raw_filename": "C3_t03.mkv"},
        {"id": "d2_t05", "track_index": 4, "duration_seconds": 1412, "raw_filename": "C4_t04.mkv"},
        {"id": "d2_t06", "track_index": 5, "duration_seconds": 1377, "raw_filename": "C5_t05.mkv"},
        {"id": "d2_t07", "track_index": 6, "duration_seconds": 600, "raw_filename": "B5_t06.mkv"},
        {"id": "d2_t08", "track_index": 7, "duration_seconds": 1380, "raw_filename": "B6_t07.mkv"},
        {"id": "d2_t09", "track_index": 8, "duration_seconds": 1204, "raw_filename": "B3_t08.mkv"},
        {"id": "d2_t10", "track_index": 9, "duration_seconds": 496, "raw_filename": "C6_t09.mkv"},
        {"id": "d2_t11", "track_index": 10, "duration_seconds": 1160, "raw_filename": "B8_t10.mkv"},
        {"id": "d2_t12", "track_index": 11, "duration_seconds": 852, "raw_filename": "B1_t11.mkv"},
        {"id": "d2_t13", "track_index": 12, "duration_seconds": 12, "raw_filename": "B2_t12.mkv"},
    ]
    from backend.intelligence.play_all_detector import detect_play_all_tracks

    initial = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 2, tracks, catalog, raw_label="REN_AND_STIMPY2"
    )
    play_all = detect_play_all_tracks(tracks, {m["track_id"]: m for m in initial}, "DVD")
    assert 0 in play_all

    filtered = [t for t in tracks if t["track_index"] not in play_all]
    mapped = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 2, filtered, catalog, raw_label="REN_AND_STIMPY2"
    )
    assert [(m["canonical_season"], m["canonical_episode"]) for m in mapped[:-1]] == [
        (1, 7), (1, 8), (1, 9), (1, 10), (1, 11), (1, 12),
        (2, 1), (2, 2), (2, 3), (2, 4), (2, 5),
    ]
    assert all(not m.get("is_duplicate_cut") for m in mapped)
    assert mapped[-1]["canonical_episode"] is None
    assert mapped[-1]["canonical_title"] == "Special Feature 13"


def test_renstimpy_discs_1_to_3_duplicate_cuts_and_multiseason_rollover():
    fetcher = MetadataFetcher()
    catalog = _ren_and_stimpy_catalog()

    # Disc 1: adjacent B1 / D* / C* groups, mostly ~11m segments plus one ~22m track
    d1_tracks = [
        {"id": "r1_t01", "track_index": 0, "duration_seconds": 703, "raw_filename": "B1_t00.mkv"},
        {"id": "r1_t02", "track_index": 1, "duration_seconds": 703, "raw_filename": "D1_t01.mkv"},
        {"id": "r1_t03", "track_index": 2, "duration_seconds": 663, "raw_filename": "B1_t02.mkv"},
        {"id": "r1_t04", "track_index": 3, "duration_seconds": 663, "raw_filename": "D1_t03.mkv"},
        {"id": "r1_t05", "track_index": 4, "duration_seconds": 663, "raw_filename": "C1_t04.mkv"},
        {"id": "r1_t06", "track_index": 5, "duration_seconds": 689, "raw_filename": "B1_t05.mkv"},
        {"id": "r1_t07", "track_index": 6, "duration_seconds": 689, "raw_filename": "D2_t06.mkv"},
        {"id": "r1_t08", "track_index": 7, "duration_seconds": 689, "raw_filename": "C3_t07.mkv"},
        {"id": "r1_t09", "track_index": 8, "duration_seconds": 1321, "raw_filename": "B1_t08.mkv"},
        {"id": "r1_t10", "track_index": 9, "duration_seconds": 1321, "raw_filename": "D4_t09.mkv"},
        {"id": "r1_t11", "track_index": 10, "duration_seconds": 594, "raw_filename": "B1_t10.mkv"},
        {"id": "r1_t12", "track_index": 11, "duration_seconds": 594, "raw_filename": "D5_t11.mkv"},
    ]
    d1_mapped = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 1, d1_tracks, catalog, raw_label="RENSTIMPY1"
    )
    d1_eps = [(m["canonical_season"], m["canonical_episode"]) for m in d1_mapped if m["canonical_episode"] is not None]
    d1_dups = [m for m in d1_mapped if m.get("is_duplicate_cut")]
    assert d1_eps == [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5)]
    assert len(d1_dups) == 7
    assert not any("Special Feature" in m["canonical_title"] for m in d1_mapped)

    # Disc 2: A1 / B* / C* triplets + rollover from S1 to S2
    d2_tracks = [
        {"id": "r2_t01", "track_index": 0, "duration_seconds": 1375, "raw_filename": "A1_t00.mkv"},
        {"id": "r2_t02", "track_index": 1, "duration_seconds": 1375, "raw_filename": "B1_t01.mkv"},
        {"id": "r2_t03", "track_index": 2, "duration_seconds": 1375, "raw_filename": "C1_t02.mkv"},
        {"id": "r2_t04", "track_index": 3, "duration_seconds": 741, "raw_filename": "A1_t03.mkv"},
        {"id": "r2_t05", "track_index": 4, "duration_seconds": 741, "raw_filename": "B2_t04.mkv"},
        {"id": "r2_t06", "track_index": 5, "duration_seconds": 580, "raw_filename": "A1_t05.mkv"},
        {"id": "r2_t07", "track_index": 6, "duration_seconds": 580, "raw_filename": "B2_t06.mkv"},
        {"id": "r2_t08", "track_index": 7, "duration_seconds": 1422, "raw_filename": "A1_t07.mkv"},
        {"id": "r2_t09", "track_index": 8, "duration_seconds": 1422, "raw_filename": "B3_t08.mkv"},
        {"id": "r2_t10", "track_index": 9, "duration_seconds": 635, "raw_filename": "A1_t09.mkv"},
        {"id": "r2_t11", "track_index": 10, "duration_seconds": 635, "raw_filename": "B4_t10.mkv"},
        {"id": "r2_t12", "track_index": 11, "duration_seconds": 635, "raw_filename": "C2_t11.mkv"},
        {"id": "r2_t13", "track_index": 12, "duration_seconds": 684, "raw_filename": "A1_t12.mkv"},
        {"id": "r2_t14", "track_index": 13, "duration_seconds": 684, "raw_filename": "B4_t13.mkv"},
        {"id": "r2_t15", "track_index": 14, "duration_seconds": 1252, "raw_filename": "A1_t14.mkv"},
        {"id": "r2_t16", "track_index": 15, "duration_seconds": 1252, "raw_filename": "B5_t15.mkv"},
        {"id": "r2_t17", "track_index": 16, "duration_seconds": 1252, "raw_filename": "C3_t16.mkv"},
        {"id": "r2_t18", "track_index": 17, "duration_seconds": 1352, "raw_filename": "A1_t17.mkv"},
        {"id": "r2_t19", "track_index": 18, "duration_seconds": 1352, "raw_filename": "B6_t18.mkv"},
    ]
    d2_mapped = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 2, d2_tracks, catalog, raw_label="RENSTIMPY2"
    )
    d2_eps = [(m["canonical_season"], m["canonical_episode"]) for m in d2_mapped if m["canonical_episode"] is not None]
    d2_dups = [m for m in d2_mapped if m.get("is_duplicate_cut")]
    assert d2_eps == [(1, 7), (1, 8), (1, 9), (1, 10), (1, 11), (1, 12), (2, 1), (2, 2)]
    assert len(d2_dups) == 11
    assert not any("Special Feature" in m["canonical_title"] for m in d2_mapped)

    # Disc 3: 12 unique ~11m segments across A1 / B* / C* groups, rolling S2 -> S3
    d3_tracks = [
        {"id": "r3_t01", "track_index": 0, "duration_seconds": 637, "raw_filename": "A1_t00.mkv"},
        {"id": "r3_t02", "track_index": 1, "duration_seconds": 637, "raw_filename": "B1_t01.mkv"},
        {"id": "r3_t03", "track_index": 2, "duration_seconds": 637, "raw_filename": "C1_t02.mkv"},
        {"id": "r3_t04", "track_index": 3, "duration_seconds": 684, "raw_filename": "A1_t03.mkv"},
        {"id": "r3_t05", "track_index": 4, "duration_seconds": 684, "raw_filename": "B1_t04.mkv"},
        {"id": "r3_t06", "track_index": 5, "duration_seconds": 711, "raw_filename": "A1_t05.mkv"},
        {"id": "r3_t07", "track_index": 6, "duration_seconds": 711, "raw_filename": "B2_t06.mkv"},
        {"id": "r3_t08", "track_index": 7, "duration_seconds": 719, "raw_filename": "A1_t07.mkv"},
        {"id": "r3_t09", "track_index": 8, "duration_seconds": 719, "raw_filename": "B2_t08.mkv"},
        {"id": "r3_t10", "track_index": 9, "duration_seconds": 651, "raw_filename": "A1_t09.mkv"},
        {"id": "r3_t11", "track_index": 10, "duration_seconds": 651, "raw_filename": "B3_t10.mkv"},
        {"id": "r3_t12", "track_index": 11, "duration_seconds": 662, "raw_filename": "A1_t11.mkv"},
        {"id": "r3_t13", "track_index": 12, "duration_seconds": 662, "raw_filename": "B3_t12.mkv"},
        {"id": "r3_t14", "track_index": 13, "duration_seconds": 641, "raw_filename": "A1_t13.mkv"},
        {"id": "r3_t15", "track_index": 14, "duration_seconds": 641, "raw_filename": "B4_t14.mkv"},
        {"id": "r3_t16", "track_index": 15, "duration_seconds": 641, "raw_filename": "C2_t15.mkv"},
        {"id": "r3_t17", "track_index": 16, "duration_seconds": 610, "raw_filename": "A1_t16.mkv"},
        {"id": "r3_t18", "track_index": 17, "duration_seconds": 610, "raw_filename": "B4_t17.mkv"},
        {"id": "r3_t19", "track_index": 18, "duration_seconds": 639, "raw_filename": "A1_t18.mkv"},
        {"id": "r3_t20", "track_index": 19, "duration_seconds": 639, "raw_filename": "B5_t19.mkv"},
        {"id": "r3_t21", "track_index": 20, "duration_seconds": 680, "raw_filename": "A1_t20.mkv"},
        {"id": "r3_t22", "track_index": 21, "duration_seconds": 680, "raw_filename": "B5_t21.mkv"},
        {"id": "r3_t23", "track_index": 22, "duration_seconds": 678, "raw_filename": "A1_t22.mkv"},
        {"id": "r3_t24", "track_index": 23, "duration_seconds": 678, "raw_filename": "B6_t23.mkv"},
        {"id": "r3_t25", "track_index": 24, "duration_seconds": 642, "raw_filename": "A1_t24.mkv"},
        {"id": "r3_t26", "track_index": 25, "duration_seconds": 642, "raw_filename": "B6_t25.mkv"},
        {"id": "r3_t27", "track_index": 26, "duration_seconds": 642, "raw_filename": "C3_t26.mkv"},
    ]
    d3_mapped = fetcher.map_disc_tracks_deterministically(
        "The Ren & Stimpy Show", 1, 3, d3_tracks, catalog, raw_label="RENSTIMPY3"
    )
    d3_eps = [(m["canonical_season"], m["canonical_episode"]) for m in d3_mapped if m["canonical_episode"] is not None]
    d3_dups = [m for m in d3_mapped if m.get("is_duplicate_cut")]
    assert d3_eps == [
        (2, 13), (2, 14), (2, 15), (2, 16), (2, 17), (2, 18), (2, 19),
        (3, 1), (3, 2), (3, 3), (3, 4), (3, 5),
    ]
    assert len(d3_dups) == 15
    assert not any("Special Feature" in m["canonical_title"] for m in d3_mapped)


def _gravity_falls_catalog():
    eps = []
    for s in (1, 2):
        for e in range(1, 21):
            runtime = 44 if (s == 2 and e == 20) else 30
            eps.append({"season": s, "episode": e, "title": f"S{s}E{e}", "runtime": runtime})
    return eps


def test_sequential_vts_equal_duration_episodes_not_marked_duplicate():
    """
    Disney/Gravity Falls DVDs place each episode in its own sequential VTS letter (C4, D4, E4, ...)
    with identical broadcast runtimes (e.g. 1324s or 1294s). Only a jumped same-VTS alternate cut
    (e.g. F8 after F4, or G8 after G4) should be excluded as a duplicate.
    """
    fetcher = MetadataFetcher()
    catalog = _gravity_falls_catalog()

    # Mirrors GRAVITY_FALLS_S2_D2: C4..I4 are 7 real episodes (6 at 1324s + 1 at 1745s), F8 is dup of F4
    s2_d2_tracks = [
        {"id": "g2_t01", "track_index": 0, "duration_seconds": 9694, "raw_filename": "B1_t00.mkv"},
        {"id": "g2_t02", "track_index": 1, "duration_seconds": 1324, "raw_filename": "C4_t01.mkv"},
        {"id": "g2_t03", "track_index": 2, "duration_seconds": 1324, "raw_filename": "D4_t02.mkv"},
        {"id": "g2_t04", "track_index": 3, "duration_seconds": 1324, "raw_filename": "E4_t03.mkv"},
        {"id": "g2_t05", "track_index": 4, "duration_seconds": 1324, "raw_filename": "F4_t04.mkv"},
        {"id": "g2_t06", "track_index": 5, "duration_seconds": 1745, "raw_filename": "G4_t05.mkv"},
        {"id": "g2_t07", "track_index": 6, "duration_seconds": 1324, "raw_filename": "H4_t06.mkv"},
        {"id": "g2_t08", "track_index": 7, "duration_seconds": 1324, "raw_filename": "I4_t07.mkv"},
        {"id": "g2_t09", "track_index": 8, "duration_seconds": 1324, "raw_filename": "F8_t08.mkv"},
    ]
    from backend.intelligence.play_all_detector import detect_play_all_tracks

    initial = fetcher.map_disc_tracks_deterministically(
        "Gravity Falls", 2, 2, s2_d2_tracks, catalog, raw_label="GRAVITY_FALLS_S2_D2"
    )
    play_all = detect_play_all_tracks(s2_d2_tracks, {m["track_id"]: m for m in initial}, "DVD")
    assert 0 in play_all

    filtered = [t for t in s2_d2_tracks if t["track_index"] not in play_all]
    mapped = fetcher.map_disc_tracks_deterministically(
        "Gravity Falls", 2, 2, filtered, catalog, raw_label="GRAVITY_FALLS_S2_D2"
    )
    dups = [m for m in mapped if m.get("is_duplicate_cut")]
    eps = [m for m in mapped if m["canonical_episode"] is not None]
    assert len(eps) == 7
    assert [m["track_id"] for m in dups] == ["g2_t09"]

    # Mirrors GRAVITY_FALLS_S1_D3: D4, E4, F4 all 1294s; G8 is duplicate of G4 (same frames & ~bytes)
    s1_d3_tracks = [
        {"id": "g1_t02", "track_index": 1, "duration_seconds": 1354, "raw_filename": "C4_t01.mkv", "video_frames": 32485, "video_bytes": 441395515},
        {"id": "g1_t03", "track_index": 2, "duration_seconds": 1294, "raw_filename": "D4_t02.mkv", "video_frames": 31045, "video_bytes": 428040706},
        {"id": "g1_t04", "track_index": 3, "duration_seconds": 1294, "raw_filename": "E4_t03.mkv", "video_frames": 31045, "video_bytes": 438000000},
        {"id": "g1_t05", "track_index": 4, "duration_seconds": 1294, "raw_filename": "F4_t04.mkv", "video_frames": 31045, "video_bytes": 419500000},
        {"id": "g1_t06", "track_index": 5, "duration_seconds": 1339, "raw_filename": "G4_t05.mkv", "video_frames": 32125, "video_bytes": 424212400},
        {"id": "g1_t07", "track_index": 6, "duration_seconds": 1399, "raw_filename": "H4_t06.mkv", "video_frames": 33565, "video_bytes": 442619052},
        {"id": "g1_t08", "track_index": 7, "duration_seconds": 1444, "raw_filename": "I4_t07.mkv", "video_frames": 34645, "video_bytes": 487496724},
        {"id": "g1_t09", "track_index": 8, "duration_seconds": 1339, "raw_filename": "G8_t08.mkv", "video_frames": 32125, "video_bytes": 424180833},
    ]
    mapped_s1 = fetcher.map_disc_tracks_deterministically(
        "Gravity Falls", 1, 3, s1_d3_tracks, catalog, raw_label="GRAVITY_FALLS_S1_D3"
    )
    assert [m["track_id"] for m in mapped_s1 if m.get("is_duplicate_cut")] == ["g1_t09"]
    assert sum(1 for m in mapped_s1 if m["canonical_episode"] is not None) == 7


def test_real_monsters_aliases_and_disc2_26_segment_alignment():
    fetcher = MetadataFetcher()
    assert fetcher.clean_disc_title("ARM_S2_D2") == ("Aaahh!!! Real Monsters", 2, 2)
    assert fetcher.clean_disc_title("REAL_MONSTERS_S4_DISC_2") == ("Aaahh!!! Real Monsters", 4, 2)
    assert fetcher.clean_disc_title("Aaahh Real Monsters S3 Disc2") == ("Aaahh!!! Real Monsters", 3, 2)

    catalog = [
        {"season": s, "episode": ep, "title": f"S{s}E{ep}", "runtime": 12}
        for s in (3, 4)
        for ep in range(1, 27)
    ]

    # Season 3 Disc 2: 12 single ~11m segment tracks must cover S03E15..S03E26 (not S03E13..E24)
    s3_d2 = [
        {"id": f"s3_{i}", "track_index": i, "duration_seconds": 708, "raw_filename": f"B1_t{i:02d}.mkv"}
        for i in range(12)
    ]
    m3 = fetcher.map_disc_tracks_deterministically(
        "Aaahh!!! Real Monsters", 3, 2, s3_d2, catalog, raw_label="Aaahh Real Monsters S3 Disc2"
    )
    assert [m["canonical_episode"] for m in m3] == list(range(15, 27))

    # Season 4 Disc 2: 6 paired ~23m tracks must cover S04E15-E16 .. S04E25-E26
    s4_d2 = [
        {"id": f"s4_{i}", "track_index": i, "duration_seconds": 1415, "raw_filename": f"B1_t{i:02d}.mkv"}
        for i in range(6)
    ]
    m4 = fetcher.map_disc_tracks_deterministically(
        "Aaahh!!! Real Monsters", 4, 2, s4_d2, catalog, raw_label="REAL_MONSTERS_S4_DISC_2"
    )
    assert [(m["canonical_episode"], m["second_episode"]) for m in m4] == [
        (15, 16), (17, 18), (19, 20), (21, 22), (23, 24), (25, 26)
    ]


def test_clean_disc_title_digit_suffix_aliases():
    fetcher = MetadataFetcher()
    assert fetcher.clean_disc_title("DS9S4D2") == ("Star Trek: Deep Space Nine", 4, 2)
    assert fetcher.clean_disc_title("DS9S4D4") == ("Star Trek: Deep Space Nine", 4, 4)
    assert fetcher.clean_disc_title("DS9S2D7") == ("Star Trek: Deep Space Nine", 2, 7)
    assert fetcher.clean_disc_title("DS9D1") == ("Star Trek: Deep Space Nine", 1, 1)
    assert fetcher.clean_disc_title("DS9_DISC_2") == ("Star Trek: Deep Space Nine", 1, 2)
    assert fetcher.clean_disc_title("DS9") == ("Star Trek: Deep Space Nine", None, None)
    assert fetcher.clean_disc_title("SG1S3D1") == ("Stargate SG-1", 3, 1)
    assert fetcher.clean_disc_title("B5S2D4") == ("Babylon 5", 2, 4)
    assert fetcher.clean_disc_title("B5_SEASON_2") == ("Babylon 5", 2, None)


@pytest.mark.asyncio
async def test_search_show_rejects_mismatched_singlesearch(monkeypatch, caplog):
    fetcher = MetadataFetcher()
    caplog.set_level(logging.INFO, logger="agrm.metadata_fetcher")

    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_get(url, *args, **kwargs):
        if "singlesearch" in url and "D%20S4%20D4" in url:
            return FakeResponse(200, {
                "id": 44563,
                "name": "D4 Princess",
                "premiered": "1999-04-06",
                "type": "Animation",
                "genres": ["Anime"],
                "_embedded": {"episodes": []},
            })
        if "search/shows" in url and "D%20S4%20D4" in url:
            return FakeResponse(200, [])
        if "singlesearch" in url and "Deep%20Space%20Nine" in url:
            return FakeResponse(200, {
                "id": 493,
                "name": "Star Trek: Deep Space Nine",
                "premiered": "1993-01-03",
                "type": "Scripted",
                "genres": ["Science-Fiction"],
                "_embedded": {"episodes": []},
            })
        return FakeResponse(404, {})

    monkeypatch.setattr(fetcher.client, "get", fake_get)

    assert await fetcher.search_show("D S4 D4") is None
    assert "Rejecting mismatched TVMaze singlesearch result" in caplog.text
    assert "TVMaze singlesearch failed" not in caplog.text
    legit = await fetcher.search_show("Star Trek: Deep Space Nine")
    assert legit is not None
    assert legit["title"] == "Star Trek: Deep Space Nine"
    assert legit["year"] == 1993
    await fetcher.close()


@pytest.mark.asyncio
async def test_is_show_animated_emits_short_ai_logs_only_on_gemini_fallback(monkeypatch):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    fetcher = MetadataFetcher()
    monkeypatch.setattr(fetcher, "search_show", AsyncMock(return_value=None))

    emitted: list[tuple[str, str]] = []

    async def capture_log(text: str, level: str = "info"):
        emitted.append((text, level))

    fetcher.set_log_callback(capture_log)

    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = [
        SimpleNamespace(text=json.dumps({"is_animated": True, "canonical_title": "Megas XLR"})),
        SimpleNamespace(text=json.dumps({"is_animated": False, "canonical_title": "Fringe"})),
    ]
    fake_cfg = SimpleNamespace(gemini_api_key="test-key", gemini_model="gemini-3.8-flash")

    try:
        # Local catalog hit must NOT call Gemini or emit AI logs
        assert await fetcher.is_show_animated("Futurama") is True
        assert emitted == []

        with patch("backend.config.load_settings", return_value=fake_cfg), \
             patch("google.genai.Client", return_value=fake_client):
            # 1. Gemini Animation result + cache check
            assert await fetcher.is_show_animated("Megas") is True
            assert len(emitted) == 2
            assert emitted[0] == ("AI animation check (gemini-3.8-flash): querying 'Megas'...", "ai")
            assert emitted[1] == ("AI animation result (gemini-3.8-flash): 'Megas' -> Animation ('Megas XLR')", "ai")

            # Cached repeat must NOT re-emit Gemini logs
            assert await fetcher.is_show_animated("Megas") is True
            assert len(emitted) == 2

            # 2. Gemini Live Action result
            assert await fetcher.is_show_animated("Fringe Drama Test") is False
            assert len(emitted) == 4
            assert emitted[2] == ("AI animation check (gemini-3.8-flash): querying 'Fringe Drama Test'...", "ai")
            assert emitted[3] == ("AI animation result (gemini-3.8-flash): 'Fringe Drama Test' -> Live Action", "ai")
    finally:
        await fetcher.close()


def test_clean_disc_title_part_and_disc_combined():
    fetcher = MetadataFetcher()
    assert fetcher.clean_disc_title("Angry Beavers S3 Part2 Disc1") == ("The Angry Beavers", 3, 1)
    assert fetcher.clean_disc_title("Angry Beavers S3 Part2 Disc2") == ("The Angry Beavers", 3, 2)
    assert fetcher.clean_disc_title("My Show S2 Part1 Disc2") == ("My Show", 2, 2)


@pytest.mark.asyncio
async def test_search_show_skips_short_two_letter_queries(monkeypatch):
    fetcher = MetadataFetcher()
    called_urls = []

    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_get(url, *args, **kwargs):
        called_urls.append(url)
        if "Angry%20Beavers" in url:
            return FakeResponse(200, {
                "id": 1919,
                "name": "The Angry Beavers",
                "premiered": "1997-04-19",
                "type": "Animation",
                "genres": ["Comedy"],
                "_embedded": {"episodes": []},
            })
        return FakeResponse(404, {})

    monkeypatch.setattr(fetcher.client, "get", fake_get)
    try:
        assert await fetcher.search_show("Ab") is None
        assert called_urls == []

        found = await fetcher.search_show("The Angry Beavers")
        assert found is not None
        assert found["title"] == "The Angry Beavers"
        assert len(called_urls) == 1
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_metadata_fetcher_strips_html_and_enriches_blank_summaries_from_tmdb(monkeypatch):
    fetcher = MetadataFetcher(tmdb_api_key="test-tmdb-key")

    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_get(url, *args, **kwargs):
        if "api.tvmaze.com/singlesearch/shows" in url:
            return FakeResponse(200, {
                "id": 1919,
                "name": "The Angry Beavers",
                "premiered": "1997-04-19",
                "summary": "<p>Beaver brothers.</p>",
                "type": "Animation",
                "genres": ["Comedy"],
                "_embedded": {
                    "episodes": [
                        {"season": 3, "number": 42, "name": "Home Loners", "summary": None, "runtime": 12},
                        {"season": 3, "number": 43, "name": "Ugly Roomers", "summary": "<p>Separate bedrooms.</p>", "runtime": 12},
                    ]
                },
            })
        if "api.themoviedb.org/3/search/tv" in url:
            return FakeResponse(200, {
                "results": [{"id": 9901, "name": "The Angry Beavers", "first_air_date": "1997-04-19"}]
            })
        if "api.themoviedb.org/3/tv/9901/season/3" in url:
            return FakeResponse(200, {
                "episodes": [
                    {"episode_number": 42, "overview": "Dag and Norb think the other left the dam."},
                    {"episode_number": 43, "overview": "Alternate TMDB overview."},
                ]
            })
        return FakeResponse(404, {})

    monkeypatch.setattr(fetcher.client, "get", fake_get)
    try:
        info = await fetcher.search_show("The Angry Beavers")
        assert info is not None
        assert info["summary"] == "Beaver brothers."
        # S03E01/E02 normalized inside season 3 as 1,2 because mock TVMaze only had 2 episodes;
        # verify _build_show_info cleaned HTML and blank ep got TMDB overview
        clean_only = fetcher._build_show_info({
            "id": 1919,
            "name": "Test Show",
            "premiered": "1997-04-19",
            "summary": "<p>Top</p>",
            "_embedded": {"episodes": [
                {"season": 3, "number": 1, "name": "Home Loners", "summary": "", "runtime": 12},
                {"season": 3, "number": 2, "name": "Ugly Roomers", "summary": "<p>Separate bedrooms.</p>", "runtime": 12},
            ]},
        })
        assert clean_only["episodes"][1]["summary"] == "Separate bedrooms."
        # Make season episode match TMDB episode_number directly
        show_info = {
            "title": "The Angry Beavers",
            "year": 1997,
            "episodes": [
                {"season": 3, "episode": 42, "title": "Home Loners", "summary": ""},
                {"season": 3, "episode": 43, "title": "Ugly Roomers", "summary": "Separate bedrooms."},
            ],
        }
        await fetcher._enrich_missing_summaries_from_tmdb(show_info)
        assert show_info["episodes"][0]["summary"] == "Dag and Norb think the other left the dam."
        assert show_info["episodes"][1]["summary"] == "Separate bedrooms."
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_metadata_fetcher_wikipedia_summary_enrichment_with_transcluded_seasons(monkeypatch):
    assert MetadataFetcher._clean_wikitext_summary(
        "Melissa dates a [[French people|French]] boy named ''Octavio''.<ref name=\"fn1\">cite</ref> {{cn|date=May 2020}}"
    ) == "Melissa dates a French boy named Octavio."

    sample_sublist = """
{{Episode list/sublist|Home Movies season 3
 |EpisodeNumber2 = 5
 |Title=Four's Company
 |OriginalAirDate={{Start date|2002|10|06}}
 |ShortSummary=Melissa begins dating [[Octavio]], while Brendon and Melissa argue over a [[Susan B. Anthony]] school project.
}}
{{Episode list/sublist|Home Movies season 3
 |EpisodeNumber2 = 7
 |Title=My Cheatin' Heart<ref>Note</ref>
 |OriginalAirDate={{Start date|2002|10|20}}
 |ShortSummary=Andrew signs Brendon up for [[golf]] lessons while Brendon tries to shoot his movie backwards.
}}
{{Episode list/sublist|Home Movies season 3
 |EpisodeNumber2 = 9
 |Title="Storm Warning"
 |OriginalAirDate={{Start date|2002|11|03}}
 |ShortSummary=Coach McGuirk wants Paula to pose as his fiancée for his visiting sister during a severe storm.
}}
"""
    extracted = MetadataFetcher._extract_wikipedia_episode_summaries(sample_sublist)
    assert "fourscompany" in extracted
    assert "Susan B. Anthony" in extracted["fourscompany"]
    assert "golf lessons" in extracted["mycheatinheart"]
    assert "visiting sister" in extracted["stormwarning"]

    fetcher = MetadataFetcher(tmdb_api_key=None)

    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    async def fake_get(url, *args, **kwargs):
        if "api.tvmaze.com/singlesearch/shows" in url:
            return FakeResponse(200, {
                "id": 999,
                "name": "Home Movies",
                "premiered": "1999-04-26",
                "summary": "<p>Brendon Small.</p>",
                "type": "Animation",
                "genres": ["Comedy"],
                "_embedded": {
                    "episodes": [
                        {"season": 3, "number": 5, "name": "Four's Company", "summary": "", "runtime": 22},
                        {"season": 3, "number": 7, "name": "My Cheatin' Heart", "summary": None, "runtime": 22},
                        {"season": 3, "number": 9, "name": "Storm Warning", "summary": "", "runtime": 22},
                    ]
                },
            })
        if "en.wikipedia.org/w/api.php" in url and "List%20of%20Home%20Movies%20episodes" in url:
            return FakeResponse(200, {
                "query": {
                    "pages": {
                        "101": {
                            "pageid": 101,
                            "title": "List of Home Movies episodes",
                            "revisions": [{"slots": {"main": {"*": "{{:Home Movies (season 3)}}"}}}],
                        }
                    }
                }
            })
        if "en.wikipedia.org/w/api.php" in url and "Home%20Movies%20%28season%203%29" in url:
            return FakeResponse(200, {
                "query": {
                    "pages": {
                        "202": {
                            "pageid": 202,
                            "title": "Home Movies (season 3)",
                            "revisions": [{"slots": {"main": {"*": sample_sublist}}}],
                        }
                    }
                }
            })
        return FakeResponse(404, {})

    monkeypatch.setattr(fetcher.client, "get", fake_get)
    try:
        info = await fetcher.search_show("Home Movies")
        assert info is not None
        by_title = {e["title"]: e["summary"] for e in info["episodes"]}
        assert "Susan B. Anthony" in by_title["Four's Company"]
        assert "golf lessons" in by_title["My Cheatin' Heart"]
        assert "visiting sister" in by_title["Storm Warning"]
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_tmdb_primary_tv_catalog_and_movie_search_v3_and_v4_bearer(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    seen_calls = []

    async def fake_get(url, *args, **kwargs):
        seen_calls.append((url, kwargs.get("headers") or {}))
        if "api.tvmaze.com" in url:
            if "FallbackShow" in url:
                return FakeResponse(200, {
                    "id": 777,
                    "name": "FallbackShow",
                    "premiered": "2001-01-01",
                    "type": "Scripted",
                    "genres": [],
                    "_embedded": {"episodes": [{"season": 1, "number": 1, "name": "Pilot", "summary": "From TVMaze.", "runtime": 22}]},
                })
            raise AssertionError(f"TVMaze should not be called when TMDB succeeds: {url}")
        if "/3/search/tv" in url:
            if "FallbackShow" in url:
                return FakeResponse(200, {"results": [{"id": 888, "name": "FallbackShow", "first_air_date": "2001-01-01"}]})
            return FakeResponse(200, {
                "results": [{"id": 2345, "name": "Home Movies", "first_air_date": "1999-04-26", "genre_ids": [16, 35]}]
            })
        if "/3/tv/888" in url:
            return FakeResponse(404, {})
        if "/3/tv/2345/season/3" in url:
            return FakeResponse(200, {
                "episodes": [
                    {"season_number": 3, "episode_number": 5, "name": "Four's Company", "overview": "Melissa dates Octavio.", "runtime": 22},
                    {"season_number": 3, "episode_number": 7, "name": "My Cheatin' Heart", "overview": "Brendon plays golf with Andrew.", "runtime": 22},
                ]
            })
        if "/3/tv/2345" in url:
            return FakeResponse(200, {
                "id": 2345,
                "name": "Home Movies",
                "first_air_date": "1999-04-26",
                "overview": "Eight-year-old filmmaker.",
                "genres": [{"id": 16, "name": "Animation"}, {"id": 35, "name": "Comedy"}],
                "episode_run_time": [22],
                "seasons": [{"season_number": 0}, {"season_number": 3}],
            })
        if "/3/search/movie" in url:
            return FakeResponse(200, {
                "results": [{"id": 630, "title": "The Wizard of Oz", "release_date": "1939-08-25", "genre_ids": [12, 14]}]
            })
        if "/3/movie/630" in url:
            return FakeResponse(200, {
                "id": 630,
                "title": "The Wizard of Oz",
                "release_date": "1939-08-25",
                "runtime": 102,
                "genres": [{"id": 12, "name": "Adventure"}],
                "overview": "Dorothy follows the Yellow Brick Road.",
            })
        return FakeResponse(404, {})

    # Test with v3 api_key
    fetcher = MetadataFetcher(tmdb_api_key="tmdb-v3-secret")
    monkeypatch.setattr(fetcher.client, "get", fake_get)
    try:
        show = await fetcher.search_show("Home Movies")
        assert show is not None
        assert show["source"] == "tmdb"
        assert show["is_animated"] is True
        assert show["year"] == 1999
        assert [(e["season"], e["episode"], e["title"]) for e in show["episodes"]] == [
            (3, 5, "Four's Company"),
            (3, 7, "My Cheatin' Heart"),
        ]
        assert any("api_key=tmdb-v3-secret" in url for url, _ in seen_calls)

        # Fallback to TVMaze if TMDB /tv/{id} fails
        fb = await fetcher.search_show("FallbackShow")
        assert fb is not None
        assert fb["episodes"][0]["summary"] == "From TVMaze."

        # Switch to v4 Bearer token -> clears caches and sends Authorization: Bearer
        seen_calls.clear()
        fetcher.set_tmdb_api_key("eyJhbGciOiJIUzI1NiJ9.payload.sig")
        assert fetcher._cache == {}
        assert fetcher._movie_cache == {}

        mv = await fetcher.search_movie("The Wizard of Oz", year=1939)
        assert mv is not None
        assert mv["title"] == "The Wizard of Oz"
        assert mv["year"] == 1939
        assert mv["runtime_minutes"] == 102
        assert mv["runtime_seconds"] == 6120
        assert any(hdr.get("Authorization") == "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig" for _, hdr in seen_calls)
        assert all("api_key=" not in url for url, _ in seen_calls)
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_validate_tmdb_api_key_supports_v3_v4_invalid_and_empty(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    calls = []

    async def fake_get(url, *args, **kwargs):
        calls.append((url, kwargs.get("headers") or {}))
        if "api_key=good-v3-key" in url:
            return FakeResponse(200, {"success": True, "status_code": 1})
        if (kwargs.get("headers") or {}).get("Authorization") == "Bearer eyJ.good.v4":
            return FakeResponse(200, {"success": True, "status_code": 1})
        return FakeResponse(401, {"success": False, "status_code": 7, "status_message": "Invalid API key: You must be granted a valid key."})

    fetcher = MetadataFetcher()
    monkeypatch.setattr(fetcher.client, "get", fake_get)
    try:
        empty_res = await fetcher.validate_tmdb_api_key("")
        assert empty_res["valid"] is False
        assert empty_res["auth_type"] is None

        v3_res = await fetcher.validate_tmdb_api_key("good-v3-key")
        assert v3_res["valid"] is True
        assert v3_res["auth_type"] == "v3_api_key"
        assert "v3 API Key verified" in v3_res["message"]

        v4_res = await fetcher.validate_tmdb_api_key("eyJ.good.v4")
        assert v4_res["valid"] is True
        assert v4_res["auth_type"] == "v4_bearer"
        assert "v4 Read Access Token verified" in v4_res["message"]

        bad_res = await fetcher.validate_tmdb_api_key("bad-key")
        assert bad_res["valid"] is False
        assert bad_res["auth_type"] == "v3_api_key"
        assert "Invalid API key" in bad_res["message"]
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_has_explicit_tv_disc_tokens_and_is_show_animated_prefer_movie(monkeypatch):
    from unittest.mock import AsyncMock

    assert MetadataFetcher.has_explicit_tv_disc_tokens("THE_MUMMY") is False
    assert MetadataFetcher.has_explicit_tv_disc_tokens("THE_LORAX") is False
    assert MetadataFetcher.has_explicit_tv_disc_tokens("DAY_EARTH_STILL") is False
    assert MetadataFetcher.has_explicit_tv_disc_tokens("MUMMY_3") is False
    assert MetadataFetcher.has_explicit_tv_disc_tokens("HOMEMOVIES_DISC1") is True
    assert MetadataFetcher.has_explicit_tv_disc_tokens("SILICON_VALLEY_S4_DISC1") is True
    assert MetadataFetcher.has_explicit_tv_disc_tokens("SILICON_VALLEY_SEASON_6") is True
    assert MetadataFetcher.has_explicit_tv_disc_tokens("DS9S1D1") is True
    assert MetadataFetcher.has_explicit_tv_disc_tokens("AB_D4") is True

    fetcher = MetadataFetcher(tmdb_api_key="test-key")
    try:
        async def fake_search_movie(query, year=None):
            if "lorax" in query.lower():
                return {"title": "The Lorax", "year": 2012, "is_animated": True}
            if "mummy" in query.lower():
                return {"title": "The Mummy", "year": 1999, "is_animated": False}
            return None

        tv_search_mock = AsyncMock(return_value={"name": "The Mummy", "is_animated": True, "episodes": []})
        monkeypatch.setattr(fetcher, "search_movie", fake_search_movie)
        monkeypatch.setattr(fetcher, "search_show", tv_search_mock)

        # Standalone BD movie prefers TMDB movie -> False (live-action 1999 film), skipping TV lookup
        assert await fetcher.is_show_animated("The Mummy", prefer_movie=True) is False
        tv_search_mock.assert_not_awaited()

        # Animated BD movie still returns True via TMDB movie
        assert await fetcher.is_show_animated("The Lorax", prefer_movie=True) is True
        tv_search_mock.assert_not_awaited()

        # TV query (prefer_movie=False) uses separate cache key and detects the 2001 animated TV series
        assert await fetcher.is_show_animated("The Mummy", prefer_movie=False) is True
        tv_search_mock.assert_awaited_once_with("The Mummy")
    finally:
        await fetcher.close()


def test_cbr_consecutive_vts_blocks_not_marked_duplicate_regular_show_s4d2():
    """
    CBR-encoded DVD box sets (like Regular Show S04 Disc 2) produce consecutive C1..C6 and D1..D6
    episodes whose runtimes (684-685s), frame counts (within +/-2 frames), and byte sizes (within
    0.05%) are nearly identical across distinct episodes. Consecutive VTS sequences must not be
    falsely discarded as duplicate cuts unless their streams are byte/frame-identical.
    """
    fetcher = MetadataFetcher()
    catalog = [
        {"season": 4, "episode": ep, "title": f"S04E{ep}", "runtime": 11}
        for ep in range(1, 38)
    ]

    # Mirror Regular Show S04 Disc 2: 12 consecutive episode tracks (C1..C6, D1..D6),
    # all 684-685s CBR with ~424MB sizes differing slightly (<0.1%), none byte-identical.
    ep_tracks = [
        {"id": "s4d2_t02", "track_index": 1, "duration_seconds": 684, "raw_filename": "C1_t01.mkv", "video_frames": 16416, "video_bytes": 424_000_000},
        {"id": "s4d2_t03", "track_index": 2, "duration_seconds": 684, "raw_filename": "C2_t02.mkv", "video_frames": 16416, "video_bytes": 424_080_000},
        {"id": "s4d2_t04", "track_index": 3, "duration_seconds": 684, "raw_filename": "C3_t03.mkv", "video_frames": 16416, "video_bytes": 424_040_000},
        {"id": "s4d2_t05", "track_index": 4, "duration_seconds": 685, "raw_filename": "C4_t04.mkv", "video_frames": 16417, "video_bytes": 424_110_000},
        {"id": "s4d2_t06", "track_index": 5, "duration_seconds": 685, "raw_filename": "C5_t05.mkv", "video_frames": 16417, "video_bytes": 424_500_000},
        {"id": "s4d2_t07", "track_index": 6, "duration_seconds": 685, "raw_filename": "C6_t06.mkv", "video_frames": 16417, "video_bytes": 424_220_000},
        {"id": "s4d2_t08", "track_index": 7, "duration_seconds": 684, "raw_filename": "D1_t07.mkv", "video_frames": 16416, "video_bytes": 424_240_000},
        {"id": "s4d2_t09", "track_index": 8, "duration_seconds": 685, "raw_filename": "D2_t08.mkv", "video_frames": 16417, "video_bytes": 424_600_000},
        {"id": "s4d2_t10", "track_index": 9, "duration_seconds": 684, "raw_filename": "D3_t09.mkv", "video_frames": 16416, "video_bytes": 424_700_000},
        {"id": "s4d2_t11", "track_index": 10, "duration_seconds": 682, "raw_filename": "D4_t10.mkv", "video_frames": 16368, "video_bytes": 422_900_000},
        {"id": "s4d2_t12", "track_index": 11, "duration_seconds": 684, "raw_filename": "D5_t11.mkv", "video_frames": 16416, "video_bytes": 424_800_000},
        {"id": "s4d2_t13", "track_index": 12, "duration_seconds": 684, "raw_filename": "D6_t12.mkv", "video_frames": 16416, "video_bytes": 424_250_000},
    ]

    assert fetcher._find_duplicate_title_cuts(ep_tracks) == set()
    mapped = fetcher.map_disc_tracks_deterministically(
        "Regular Show", 4, 2, ep_tracks, catalog, raw_label="REGULAR_SHOW_SEASON_4_DISC_2"
    )
    assert len(mapped) == 12
    assert all(not m.get("is_duplicate_cut") for m in mapped)
    assert all(m.get("canonical_episode") is not None for m in mapped)


def test_flintstones_cross_vts_c6_after_b5_not_marked_duplicate():
    """
    Mirrors The Flintstones S04 Disc 1 (4cd94d0a): B2..B5 followed by C6, C1..C3 where
    B5_t04.mkv and C6_t05.mkv share the exact same 1522s runtime. C6_t05.mkv starts the
    C-VTS block and must not be dropped as a duplicate cut unless streams are identical.
    """
    fetcher = MetadataFetcher()
    catalog = [
        {"season": 4, "episode": ep, "title": f"S04E{ep:02d}", "runtime": 25}
        for ep in range(1, 27)
    ]

    base_tracks = [
        {"id": "f_t02", "track_index": 1, "duration_seconds": 1522, "raw_filename": "B2_t01.mkv"},
        {"id": "f_t03", "track_index": 2, "duration_seconds": 1524, "raw_filename": "B3_t02.mkv"},
        {"id": "f_t04", "track_index": 3, "duration_seconds": 1522, "raw_filename": "B4_t03.mkv"},
        {"id": "f_t05", "track_index": 4, "duration_seconds": 1522, "raw_filename": "B5_t04.mkv"},
        {"id": "f_t06", "track_index": 5, "duration_seconds": 1522, "raw_filename": "C6_t05.mkv"},
        {"id": "f_t07", "track_index": 6, "duration_seconds": 1520, "raw_filename": "C1_t06.mkv"},
        {"id": "f_t08", "track_index": 7, "duration_seconds": 1522, "raw_filename": "C2_t07.mkv"},
        {"id": "f_t09", "track_index": 8, "duration_seconds": 1522, "raw_filename": "C3_t08.mkv"},
    ]

    # 1. No stream byte/frame tags available
    assert fetcher._find_duplicate_title_cuts(base_tracks) == set()
    mapped = fetcher.map_disc_tracks_deterministically(
        "The Flintstones", 4, 1, base_tracks, catalog, raw_label="7000080024_1"
    )
    assert [(m["canonical_season"], m["canonical_episode"]) for m in mapped] == [
        (4, ep) for ep in range(1, 9)
    ]
    assert all(not m.get("is_duplicate_cut") for m in mapped)

    # 2. Close CBR video_bytes differing by <0.1%
    cbr_tracks = [dict(t) for t in base_tracks]
    cbr_tracks[3].update({"video_frames": 36528, "video_bytes": 950_000_000})
    cbr_tracks[4].update({"video_frames": 36528, "video_bytes": 950_500_000})
    assert fetcher._find_duplicate_title_cuts(cbr_tracks) == set()

    # 3. Distinct raw_size_bytes (>1% difference) without video_bytes/video_frames
    raw_size_tracks = [dict(t) for t in base_tracks]
    raw_size_tracks[3]["raw_size_bytes"] = 980_000_000
    raw_size_tracks[4]["raw_size_bytes"] = 955_000_000
    assert fetcher._find_duplicate_title_cuts(raw_size_tracks) == set()

    # 4. Exact identical video_bytes & video_frames must still be flagged as a duplicate cut
    identical_tracks = [dict(t) for t in base_tracks]
    identical_tracks[3].update({"video_frames": 36528, "video_bytes": 950_000_000})
    identical_tracks[4].update({"video_frames": 36528, "video_bytes": 950_000_000})
    assert fetcher._find_duplicate_title_cuts(identical_tracks) == {4}


def test_simpsons_step2_same_vts_cbr_episodes_not_marked_duplicate():
    """
    Mirrors SIMPSONS_S11_D1 (f1941f2d): Fox authors consecutive episodes in the same VTS
    stepping by +2 (B1, B3, B5, B7, B9), all ~1355s with nearly identical CBR video_bytes
    (<0.1% diff). None must be dropped unless video_bytes AND video_frames are byte-identical.
    """
    fetcher = MetadataFetcher()
    catalog = [
        {"season": 11, "episode": ep, "title": f"S11E{ep:02d}", "runtime": 23}
        for ep in range(1, 23)
    ]

    tracks = [
        {"id": "s11d1_t01", "track_index": 0, "duration_seconds": 1355, "raw_filename": "B1_t00.mkv", "video_frames": 32520, "video_bytes": 800_000_000},
        {"id": "s11d1_t02", "track_index": 1, "duration_seconds": 1355, "raw_filename": "B3_t01.mkv", "video_frames": 32520, "video_bytes": 800_400_000},
        {"id": "s11d1_t03", "track_index": 2, "duration_seconds": 1355, "raw_filename": "B5_t02.mkv", "video_frames": 32521, "video_bytes": 800_250_000},
        {"id": "s11d1_t04", "track_index": 3, "duration_seconds": 1356, "raw_filename": "B7_t03.mkv", "video_frames": 32544, "video_bytes": 801_100_000},
        {"id": "s11d1_t05", "track_index": 4, "duration_seconds": 1355, "raw_filename": "B9_t04.mkv", "video_frames": 32520, "video_bytes": 800_100_000},
        {"id": "s11d1_t06", "track_index": 5, "duration_seconds": 436, "raw_filename": "D1_t05.mkv", "video_frames": 10464, "video_bytes": 210_000_000},
    ]

    assert fetcher._find_duplicate_title_cuts(tracks) == set()
    mapped = fetcher.map_disc_tracks_deterministically(
        "The Simpsons", 11, 1, tracks, catalog, raw_label="SIMPSONS_S11_D1"
    )
    assert [(m["canonical_season"], m["canonical_episode"]) for m in mapped[:5]] == [
        (11, ep) for ep in range(1, 6)
    ]
    assert all(not m.get("is_duplicate_cut") for m in mapped[:5])

    # Exact byte-identical + frame-identical B9_t04.mkv matching B1_t00.mkv must still be flagged
    exact_dup = [dict(t) for t in tracks]
    exact_dup[4].update({"video_frames": 32520, "video_bytes": 800_000_000})
    assert fetcher._find_duplicate_title_cuts(exact_dup) == {4}

    # Isolated adjacent +4 jump (F4 -> F8) with <0.1% CBR diff must still be flagged
    jump_tracks = [
        {"id": "j_t01", "track_index": 0, "duration_seconds": 1324, "raw_filename": "F4_t00.mkv", "video_frames": 31776, "video_bytes": 500_000_000},
        {"id": "j_t02", "track_index": 1, "duration_seconds": 1324, "raw_filename": "F8_t01.mkv", "video_frames": 31776, "video_bytes": 500_100_000},
    ]
    assert fetcher._find_duplicate_title_cuts(jump_tracks) == {1}







