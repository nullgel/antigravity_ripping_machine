import pytest
from backend.intelligence.matcher_validator import deduplicate_and_validate_disc_tracks


def test_short_duration_clip_demoted():
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 120, "thumbnail_path": None},
        {"id": "t02", "track_index": 1, "duration_seconds": 1350, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 1, "episode": 1, "title": "Pilot", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 1, "episode": 2, "title": "Episode 2", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    assert validated[0]["status"] == "ignored"
    assert validated[0]["episode"] is None
    assert "Special Feature" in validated[0]["title"]
    assert validated[1]["status"] == "staged"
    assert validated[1]["episode"] == 2


def test_duplicate_episode_producer_cut_demoted():
    # Simulates S01E06 Rock Show (21.8m) vs Rock Show Producer's Cut (26.8m)
    tracks = [
        {"id": "t06", "track_index": 6, "duration_seconds": 1308, "thumbnail_path": None},
        {"id": "t07", "track_index": 7, "duration_seconds": 1608, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t06", "status": "staged", "season": 1, "episode": 6, "title": "Rock Show", "media_type": "tv"},
        {"track_id": "t07", "status": "staged", "season": 1, "episode": 6, "title": "Rock Show", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    # Broadcast cut (t06, 1308s) stays staged
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 6

    # Producer's cut (t07, 1608s) gets demoted to ignored
    assert validated[1]["status"] == "ignored"
    assert validated[1]["episode"] is None
    assert "Producer's Cut" in validated[1]["title"]


def test_compilation_cut_demoted_when_individual_eps_present():
    # Simulates S07 Disc 2 where E8 (t07), E9 (t08), and compilation E8-E9 (t06) were all ripped
    tracks = [
        {"id": "t06", "track_index": 6, "duration_seconds": 2586, "thumbnail_path": None},
        {"id": "t07", "track_index": 7, "duration_seconds": 1292, "thumbnail_path": None},
        {"id": "t08", "track_index": 8, "duration_seconds": 1293, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t06", "status": "staged", "season": 7, "episode": 8, "second_episode": 9, "title": "Double Ep", "media_type": "tv"},
        {"track_id": "t07", "status": "staged", "season": 7, "episode": 8, "second_episode": None, "title": "Ep 8", "media_type": "tv"},
        {"track_id": "t08", "status": "staged", "season": 7, "episode": 9, "second_episode": None, "title": "Ep 9", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    # Compilation track demoted
    assert validated[0]["status"] == "ignored"
    assert validated[0]["episode"] is None
    assert "Play All Compilation" in validated[0]["title"]

    # Individual tracks stay staged
    assert validated[1]["status"] == "staged"
    assert validated[1]["episode"] == 8
    assert validated[2]["status"] == "staged"
    assert validated[2]["episode"] == 9


def test_genuine_double_episode_preserved_when_no_individual_eps():
    # Simulates London Parts 1 & 2 where NO separate E1 or E2 exists
    tracks = [
        {"id": "t01", "track_index": 1, "duration_seconds": 2586, "thumbnail_path": None},
        {"id": "t02", "track_index": 2, "duration_seconds": 1292, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 6, "episode": 1, "second_episode": 2, "title": "London", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 6, "episode": 3, "second_episode": None, "title": "Ep 3", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    # Genuine double episode stays staged
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 1
    assert validated[0]["second_episode"] == 2
    assert validated[1]["status"] == "staged"
    assert validated[1]["episode"] == 3


def test_thumbnail_collision_demotes_duplicate_track(tmp_path):
    # Create two thumbnail files with identical contents (MD5 collision)
    img1 = tmp_path / "t01.jpg"
    img2 = tmp_path / "t02.jpg"
    img1.write_bytes(b"SAME_IMAGE_DATA_12345")
    img2.write_bytes(b"SAME_IMAGE_DATA_12345")

    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 1398, "thumbnail_path": str(img1)},
        {"id": "t02", "track_index": 1, "duration_seconds": 1300, "thumbnail_path": str(img2)},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 1, "episode": 15, "title": "A Sucker for the Suck-O-Matic", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 1, "episode": 17, "title": "Carnival Knowledge", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    # Primary track stays staged
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 15

    # Secondary track with identical thumbnail is demoted to ignored
    assert validated[1]["status"] == "ignored"
    assert validated[1]["episode"] is None
    assert "Duplicate / Alternate Cut" in validated[1]["title"]
    assert "identical thumbnail image to Track #0" in validated[1]["reasoning"]


def test_full_paired_episode_beats_single_segment_cut():
    # Simulates Aaahh!!! Real Monsters S01E02: full 23.8m paired episode (1430s) vs 11.8m Segment B cut (711s)
    tracks = [
        {"id": "t01", "track_index": 1, "duration_seconds": 1430, "thumbnail_path": None},
        {"id": "t02", "track_index": 2, "duration_seconds": 711, "thumbnail_path": None},
        {"id": "t03", "track_index": 3, "duration_seconds": 710, "thumbnail_path": None},
        {"id": "t04", "track_index": 4, "duration_seconds": 1425, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 1, "episode": 2, "title": "Monsters, Get Real", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 1, "episode": 2, "title": "Snorched", "media_type": "tv"},
        {"track_id": "t03", "status": "staged", "season": 1, "episode": 3, "title": "Krumm Goes Hollywood", "media_type": "tv"},
        {"track_id": "t04", "status": "staged", "season": 1, "episode": 3, "title": "Curse of the Krumm", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    # Full 24m tracks stay staged in both orderings
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 2
    assert validated[1]["status"] == "ignored"
    assert "Single-Segment Cut" in validated[1]["title"]

    assert validated[2]["status"] == "ignored"
    assert "Single-Segment Cut" in validated[2]["title"]
    assert validated[3]["status"] == "staged"
    assert validated[3]["episode"] == 3


def test_same_length_duplicate_episodes_kept_staged_for_user_review():
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 710, "thumbnail_path": None},
        {"id": "t02", "track_index": 1, "duration_seconds": 708, "thumbnail_path": None},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 1, "episode": 2, "title": "Up All Night", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 1, "episode": 2, "title": "Up All Night", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 2
    assert validated[0]["title"] == "Up All Night"
    assert "Duplicate episode match" in validated[0]["reasoning"]

    assert validated[1]["status"] == "staged"
    assert validated[1]["episode"] == 2
    assert validated[1]["title"] == "Up All Night"
    assert "Duplicate episode match" in validated[1]["reasoning"]


def test_thumbnail_collision_ignored_when_midbody_scrub_frames_differ(tmp_path):
    intro1 = tmp_path / "t01.jpg"
    intro2 = tmp_path / "t02.jpg"
    intro1.write_bytes(b"SAME_INTRO_FRAME")
    intro2.write_bytes(b"SAME_INTRO_FRAME")
    (tmp_path / "t01_10.jpg").write_bytes(b"EPISODE_4_MID_FRAME")
    (tmp_path / "t02_10.jpg").write_bytes(b"EPISODE_6_MID_FRAME")

    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 714, "thumbnail_path": str(intro1)},
        {"id": "t02", "track_index": 1, "duration_seconds": 714, "thumbnail_path": str(intro2)},
    ]
    results = [
        {"track_id": "t01", "status": "staged", "season": 4, "episode": 4, "title": "Yak in the Sack", "media_type": "tv"},
        {"track_id": "t02", "status": "staged", "season": 4, "episode": 6, "title": "Driving Misses Daggett", "media_type": "tv"},
    ]
    validated = deduplicate_and_validate_disc_tracks(tracks, results)
    assert validated[0]["status"] == "staged"
    assert validated[0]["episode"] == 4
    assert validated[1]["status"] == "staged"
    assert validated[1]["episode"] == 6
    assert validated[1]["title"] == "Driving Misses Daggett"

