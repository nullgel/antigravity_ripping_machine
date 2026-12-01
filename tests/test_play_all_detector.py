import pytest
from backend.intelligence.boxset_registry import BoxSetRegistry
from backend.intelligence.play_all_detector import (
    detect_play_all_tracks,
    filter_protected_skip_indices,
    is_protected_episode,
)


def test_avatar_play_all_detected():
    """
    Test real-world Avatar Book 2 Vol 4 disc:
    Track 0: B1_t00.mkv (7364s, 2h 2m) - Marathon compilation of all 5 episodes.
    Tracks 1-5: 1470s, 1473s, 1473s, 1473s, 1473s (~24m each).
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 7364, "raw_filename": "B1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 1470, "raw_filename": "C1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 1473, "raw_filename": "E1_t02.mkv"},
        {"id": "t04", "track_index": 3, "duration_seconds": 1473, "raw_filename": "E2_t03.mkv"},
        {"id": "t05", "track_index": 4, "duration_seconds": 1473, "raw_filename": "D1_t04.mkv"},
        {"id": "t06", "track_index": 5, "duration_seconds": 1473, "raw_filename": "E3_t05.mkv"},
    ]
    catalog_map = {
        "t01": {"canonical_title": None, "canonical_episode": None},
        "t02": {"canonical_title": "The Water Falls, the Stones Emerge", "canonical_episode": 1},
        "t03": {"canonical_title": "Ten Thousand Things", "canonical_episode": 2},
        "t04": {"canonical_title": "The Parable of the Two Dragons", "canonical_episode": 3},
        "t05": {"canonical_title": "Something Broken", "canonical_episode": 4},
        "t06": {"canonical_title": "Special Feature 6", "canonical_episode": None},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert 0 in play_all, "Track 0 (B1_t00.mkv, 7364s) must be detected as Play-All"
    assert 1 not in play_all, "Track 1 (Episode 1) must not be filtered"
    assert 2 not in play_all, "Track 2 (Episode 2) must not be filtered"
    assert 3 not in play_all, "Track 3 (Episode 3) must not be filtered"
    assert 4 not in play_all, "Track 4 (Episode 4) must not be filtered"


def test_parks_and_rec_london_two_part_protected():
    """
    Test Parks and Recreation Season 6 Disc 1:
    Track 0: B1_t00.mkv (11642s, 3.2h) - Full disc marathon of London + 7 episodes.
    Track 1: C1_t01.mkv (2584s, 43m) - London (Parts 1 & 2) two-part episode.
    Tracks 2-8: ~1294s (~21.5m) - Individual episodes 3 through 9.
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 11642, "raw_filename": "B1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 2584, "raw_filename": "C1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 1294, "raw_filename": "C3_t02.mkv"},
        {"id": "t04", "track_index": 3, "duration_seconds": 1293, "raw_filename": "C5_t03.mkv"},
        {"id": "t05", "track_index": 4, "duration_seconds": 1294, "raw_filename": "F1_t04.mkv"},
        {"id": "t06", "track_index": 5, "duration_seconds": 1294, "raw_filename": "F3_t05.mkv"},
        {"id": "t07", "track_index": 6, "duration_seconds": 1293, "raw_filename": "F5_t06.mkv"},
        {"id": "t08", "track_index": 7, "duration_seconds": 1293, "raw_filename": "G1_t07.mkv"},
        {"id": "t09", "track_index": 8, "duration_seconds": 1293, "raw_filename": "G3_t08.mkv"},
    ]
    catalog_map = {
        "t01": {"canonical_title": "Play All Compilation", "canonical_episode": None},
        "t02": {
            "canonical_title": "London (1)",
            "canonical_episode": 1,
            "is_multi_segment": True,
            "second_episode": 2,
            "second_title": "London (2)"
        },
        "t03": {"canonical_title": "The Pawnee-Eagleton Tip Off Classic", "canonical_episode": 3},
        "t04": {"canonical_title": "Doppelgängers", "canonical_episode": 4},
        "t05": {"canonical_title": "Gin It Up!", "canonical_episode": 5},
        "t06": {"canonical_title": "Filibuster", "canonical_episode": 6},
        "t07": {"canonical_title": "Recall Vote", "canonical_episode": 7},
        "t08": {"canonical_title": "Fluoride", "canonical_episode": 8},
        "t09": {"canonical_title": "The Cones of Dunshire", "canonical_episode": 9},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert 0 in play_all, "Track 0 (11,642s Play-All) must be detected"
    assert 1 not in play_all, "Track 1 ('London' two-part episode) must NEVER be filtered!"
    assert len(play_all) == 1, f"Only track 0 should be filtered, got: {play_all}"


def test_parks_and_rec_moving_up_two_part_protected():
    """
    Test Parks and Recreation Season 6 Disc 4:
    Track 11: Moving Up (1) & (2) (2582s, 43m).
    Track 12: C1_t12.mkv (5168s, 86m Play All of 4 episodes).
    """
    tracks = [
        {"id": "t08", "track_index": 7, "duration_seconds": 1292, "raw_filename": "D1_t07.mkv"},
        {"id": "t09", "track_index": 8, "duration_seconds": 1293, "raw_filename": "D3_t08.mkv"},
        {"id": "t10", "track_index": 9, "duration_seconds": 1292, "raw_filename": "F1_t09.mkv"},
        {"id": "t11", "track_index": 10, "duration_seconds": 1293, "raw_filename": "F3_t10.mkv"},
        {"id": "t12", "track_index": 11, "duration_seconds": 2582, "raw_filename": "F5_t11.mkv"},
        {"id": "t13", "track_index": 12, "duration_seconds": 5168, "raw_filename": "C1_t12.mkv"},
    ]
    catalog_map = {
        "t08": {"canonical_title": "Galentine's Day", "canonical_episode": 17},
        "t09": {"canonical_title": "Prom", "canonical_episode": 18},
        "t10": {"canonical_title": "Flu Season 2", "canonical_episode": 19},
        "t11": {"canonical_title": "One in 8,000", "canonical_episode": 20},
        "t12": {
            "canonical_title": "Moving Up (1)",
            "canonical_episode": 21,
            "is_multi_segment": True,
            "second_episode": 22,
            "second_title": "Moving Up (2)"
        },
        "t13": {"canonical_title": "Play All Compilation", "canonical_episode": None},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert 12 in play_all, "Track 12 (5168s Play All) must be detected"
    assert 11 not in play_all, "Track 11 ('Moving Up' two-part episode) must NEVER be filtered"


def test_standalone_movie_disc_never_filtered():
    """
    Test a movie disc: 1 main feature (7200s, 2h) + 1 trailer (150s).
    A standalone movie must never be flagged as a Play-All.
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 7200, "raw_filename": "title_00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 150, "raw_filename": "title_01.mkv"},
    ]
    catalog_map = {
        "t01": {"canonical_title": "Inception", "canonical_episode": None},
        "t02": {"canonical_title": "Trailer", "canonical_episode": None},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="BD")
    assert len(play_all) == 0, "Standalone movie must never be filtered"


def test_featurettes_summing_to_episode_never_filtered():
    """
    Test disc with three 15-minute featurettes (900s, 900s, 900s) that sum to 2700s,
    alongside two actual 45-minute Star Trek episodes (2720s, 2730s).
    The 45-minute episodes must NEVER be flagged as Play-All.
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 2720, "raw_filename": "B1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 2730, "raw_filename": "C1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 900, "raw_filename": "D1_t02.mkv"},
        {"id": "t04", "track_index": 3, "duration_seconds": 900, "raw_filename": "D2_t03.mkv"},
        {"id": "t05", "track_index": 4, "duration_seconds": 900, "raw_filename": "D3_t04.mkv"},
    ]
    catalog_map = {
        "t01": {"canonical_title": "Peak Performance", "canonical_episode": 21},
        "t02": {"canonical_title": "Shades of Gray", "canonical_episode": 22},
        "t03": {"canonical_title": "Special Feature 3", "canonical_episode": None},
        "t04": {"canonical_title": "Special Feature 4", "canonical_episode": None},
        "t05": {"canonical_title": "Special Feature 5", "canonical_episode": None},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert len(play_all) == 0, "Canonical 45m episodes must never be flagged as Play-All"


def test_avatar_bk2_vol1_marathon_with_catalog_mapping():
    """
    Test Avatar Book 2 Vol 1 real disc:
    Track 0: B1_t00.mkv (7208s, 2h 0m) - 5-episode marathon compilation.
    Tracks 1-5: ~1441s (~24m) each for episodes 1 through 5.
    Track 6: 1479s.
    Even with catalog mapping, Track 0 must be detected as Play-All and never marked as 2-part episode.
    """
    from backend.intelligence.metadata_fetcher import MetadataFetcher
    fetcher = MetadataFetcher()

    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 7208, "raw_filename": "B1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 1442, "raw_filename": "C1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 1441, "raw_filename": "C2_t02.mkv"},
        {"id": "t04", "track_index": 3, "duration_seconds": 1442, "raw_filename": "C3_t03.mkv"},
        {"id": "t05", "track_index": 4, "duration_seconds": 1442, "raw_filename": "D1_t04.mkv"},
        {"id": "t06", "track_index": 5, "duration_seconds": 1440, "raw_filename": "D2_t05.mkv"},
        {"id": "t07", "track_index": 6, "duration_seconds": 1479, "raw_filename": "E1_t06.mkv"},
    ]

    canonical_eps = [
        {"season": 2, "episode": 1, "title": "The Avatar State", "runtime": 24},
        {"season": 2, "episode": 2, "title": "The Cave of Two Lovers", "runtime": 24},
        {"season": 2, "episode": 3, "title": "Return to Omashu", "runtime": 24},
        {"season": 2, "episode": 4, "title": "The Swamp", "runtime": 24},
        {"season": 2, "episode": 5, "title": "Avatar Day", "runtime": 24},
        {"season": 2, "episode": 6, "title": "The Blind Bandit", "runtime": 24},
    ]

    catalog_matches = fetcher.map_disc_tracks_deterministically(
        "Avatar: The Last Airbender", 2, 1, tracks, canonical_eps, raw_label="AVATAR_BK2_VOL1"
    )
    catalog_map = {m["track_id"]: m for m in catalog_matches}

    # Track 0 (7208s) must not have been claimed as a 2-part episode
    assert not catalog_map.get("t01", {}).get("is_multi_segment"), "7208s track must never be claimed as a double episode"

    # Play-All detector must detect track 0
    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert 0 in play_all, "Track 0 (7208s) must be detected as Play-All compilation"
    assert 1 not in play_all, "Track 1 (Episode 1) must be preserved"
    assert 2 not in play_all, "Track 2 (Episode 2) must be preserved"
    assert 3 not in play_all, "Track 3 (Episode 3) must be preserved"


def test_star_trek_91m_pilot_not_flagged_as_play_all():
    """
    Star Trek 91-minute pilots (e.g. TNG 'Encounter at Farpoint' at 5473s alongside two ~2733s episodes)
    must remain protected up to 6000s and never be falsely flagged as a Play-All compilation.
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5473, "raw_filename": "B1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 2736, "raw_filename": "C1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 2730, "raw_filename": "D1_t02.mkv"},
    ]
    catalog_map = {
        "t01": {"canonical_title": "Encounter at Farpoint", "canonical_episode": 1},
        "t02": {"canonical_title": "The Naked Now", "canonical_episode": 2},
        "t03": {"canonical_title": "Code of Honor", "canonical_episode": 3},
    }

    play_all = detect_play_all_tracks(tracks, catalog_map, disc_type="DVD")
    assert play_all == set(), f"91m pilot 'Encounter at Farpoint' must never be flagged as Play-All: {play_all}"


def test_bttf1_feature_film_not_flagged_as_play_all_duration_only():
    """
    Exact Back to the Future I (12881ccd / BTTF_UPB75) track durations without
    resolution/size metadata: heterogeneous 10m-30m bonus featurettes summing near
    6961s must never falsely flag the 116m feature film as a Play-All compilation.
    """
    durs = [644, 6961, 350, 380, 370, 620, 1644, 1794, 343, 868, 930, 1630, 387, 364]
    tracks = [
        {"id": f"t{i+1:02d}", "track_index": i, "duration_seconds": d, "raw_filename": f"Back to the Future_t{i:02d}.mkv"}
        for i, d in enumerate(durs)
    ]

    play_all = detect_play_all_tracks(tracks, {}, disc_type="BD")
    assert play_all == set(), f"BTTF I feature film was falsely flagged as Play-All: {play_all}"


def test_bttf3_feature_film_not_flagged_as_play_all_duration_only():
    """
    Exact Back to the Future Part III (f8756d29 / BTTF3_UPB75) track durations without
    resolution/size metadata: heterogeneous bonus featurettes summing near 7097s
    must never falsely flag the 118m feature film as a Play-All compilation.
    """
    durs = [7097, 395, 1201, 760, 1866, 966, 1027, 1020, 452, 980, 1241, 900, 614, 345]
    tracks = [
        {"id": f"t{i+1:02d}", "track_index": i, "duration_seconds": d, "raw_filename": f"Back to the Future Part III_t{i:02d}.mkv"}
        for i, d in enumerate(durs)
    ]

    play_all = detect_play_all_tracks(tracks, {}, disc_type="BD")
    assert play_all == set(), f"BTTF III feature film was falsely flagged as Play-All: {play_all}"


def test_bttf_resolution_tier_protects_hd_movie_from_sd_extras():
    """
    An HD (1920x1080) feature film must never match a cluster of SD (720x480) bonus
    featurettes even if the SD extras happen to have uniform runtimes summing to 7200s.
    """
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 7200, "video_width": 1920, "video_height": 1080},
        {"id": "t02", "track_index": 1, "duration_seconds": 1800, "video_width": 720, "video_height": 480},
        {"id": "t03", "track_index": 2, "duration_seconds": 1800, "video_width": 720, "video_height": 480},
        {"id": "t04", "track_index": 3, "duration_seconds": 1800, "video_width": 720, "video_height": 480},
        {"id": "t05", "track_index": 4, "duration_seconds": 1800, "video_width": 720, "video_height": 480},
    ]

    play_all = detect_play_all_tracks(tracks, {}, disc_type="BD")
    assert play_all == set(), f"1080p movie must not match 480p extras: {play_all}"


def test_raw_size_mismatch_protects_high_bitrate_movie_from_uniform_extras():
    """
    A 30 GB feature film must never match four 1.5 GB HD featurettes (6 GB total)
    even when their runtimes are uniform and sum to 7200s.
    """
    gb = 1024 ** 3
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 7200, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 30 * gb},
        {"id": "t02", "track_index": 1, "duration_seconds": 1800, "video_width": 1920, "video_height": 1080, "raw_size_bytes": int(1.5 * gb)},
        {"id": "t03", "track_index": 2, "duration_seconds": 1800, "video_width": 1920, "video_height": 1080, "raw_size_bytes": int(1.5 * gb)},
        {"id": "t04", "track_index": 3, "duration_seconds": 1800, "video_width": 1920, "video_height": 1080, "raw_size_bytes": int(1.5 * gb)},
        {"id": "t05", "track_index": 4, "duration_seconds": 1800, "video_width": 1920, "video_height": 1080, "raw_size_bytes": int(1.5 * gb)},
    ]

    play_all = detect_play_all_tracks(tracks, {}, disc_type="BD")
    assert play_all == set(), f"High-bitrate movie must not match low-bitrate extras: {play_all}"


def test_tv_play_all_with_matching_resolution_and_raw_size_still_detected():
    """
    A genuine 1080p TV Play-All track (16 GB, 5200s) alongside four 1080p episodes
    (4 GB, 1300s each) must still be detected as Play-All.
    """
    gb = 1024 ** 3
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5200, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 16 * gb},
        {"id": "t02", "track_index": 1, "duration_seconds": 1300, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 4 * gb},
        {"id": "t03", "track_index": 2, "duration_seconds": 1300, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 4 * gb},
        {"id": "t04", "track_index": 3, "duration_seconds": 1300, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 4 * gb},
        {"id": "t05", "track_index": 4, "duration_seconds": 1300, "video_width": 1920, "video_height": 1080, "raw_size_bytes": 4 * gb},
    ]

    play_all = detect_play_all_tracks(tracks, {}, disc_type="BD")
    assert play_all == {0}, f"Genuine 1080p TV Play-All must still be detected: {play_all}"


def test_ds9_s4d1_way_of_the_warrior_protected_from_play_all_and_ai_skips():
    """
    Reproduces real DS9S4D1 disc layout:
    - Track 0: 5587s ('The Way of the Warrior' feature-length premiere)
    - Track 1: 2731s ('The Visitor')
    - Track 2: 2730s ('Hippocratic Oath')
    Track 0's duration is ~equal to Track 1 + Track 2 (5461s), so both heuristic Play-All
    and AI triage must never skip it when mapped via BoxSetRegistry / catalog_map.
    """
    tracks = [
        {"id": "ds9_t01", "track_index": 0, "duration_seconds": 5587, "raw_filename": "B1_t00.mkv"},
        {"id": "ds9_t02", "track_index": 1, "duration_seconds": 2731, "raw_filename": "C1_t01.mkv"},
        {"id": "ds9_t03", "track_index": 2, "duration_seconds": 2730, "raw_filename": "D1_t02.mkv"},
    ]
    registry = BoxSetRegistry()
    mapped = registry.map_tracks("Star Trek: Deep Space Nine", "DS9S4D1", season=4, disc_number=1, tracks=tracks)
    assert mapped is not None
    catalog_map = {m["track_id"]: m for m in mapped}
    assert catalog_map["ds9_t01"]["canonical_episode"] == 1
    assert "Way of the Warrior" in catalog_map["ds9_t01"]["canonical_title"]

    assert detect_play_all_tracks(tracks, catalog_map, disc_type="DVD") == set()
    # Even if AI triage mistakenly flags Track 0 as play_all or extra, filter rescues it
    assert filter_protected_skip_indices({0}, tracks, catalog_map) == set()
    assert filter_protected_skip_indices({0, 99}, tracks, catalog_map) == {99}


def test_filter_protected_skip_indices_preserves_legit_skips_and_boxset_duration_cap():
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 6500, "raw_filename": "A1_t00.mkv"},
        {"id": "t02", "track_index": 1, "duration_seconds": 7364, "raw_filename": "B1_t01.mkv"},
        {"id": "t03", "track_index": 2, "duration_seconds": 5500, "raw_filename": "C1_t02.mkv"},
        {"id": "t04", "track_index": 3, "duration_seconds": 900, "raw_filename": "D1_t03.mkv"},
    ]
    catalog_map = {
        "t01": {
            "canonical_episode": 1,
            "canonical_title": "Two-Hour Boxset Finale",
            "reasoning": "Verified Box Set Profile: Example S01 Disc 01 Track 0",
        },
        "t02": {
            "canonical_episode": None,
            "canonical_title": "Play All Compilation",
            "reasoning": "Marathon track",
        },
        "t03": {
            "canonical_episode": 2,
            "canonical_title": "Play All Compilation",
            "reasoning": "Fallback match",
        },
        "t04": {
            "canonical_episode": None,
            "canonical_title": "Behind the Scenes",
            "reasoning": "Extra",
        },
    }

    assert is_protected_episode(tracks[0], catalog_map["t01"]) is True
    assert is_protected_episode(tracks[1], catalog_map["t02"]) is False
    assert is_protected_episode(tracks[2], catalog_map["t03"]) is False
    assert filter_protected_skip_indices({0, 1, 2, 3}, tracks, catalog_map) == {1, 2, 3}



