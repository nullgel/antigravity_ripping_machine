import pytest
from pathlib import Path
from backend.intelligence.boxset_registry import BoxSetRegistry
from backend.intelligence.metadata_fetcher import MetadataFetcher


@pytest.fixture
def registry():
    data_dir = Path(__file__).parent.parent / "backend" / "data" / "boxsets"
    return BoxSetRegistry(data_dirs=[data_dir])


def test_registry_loaded_profiles(registry):
    loaded_series = {p["series_name"] for p in registry.profiles}
    assert "Star Trek: The Next Generation" in loaded_series
    assert "Star Trek: Deep Space Nine" in loaded_series
    assert "Star Trek: Voyager" in loaded_series


@pytest.mark.parametrize("hint,label,expected_series,expected_season,expected_disc", [
    ("Star Trek: Voyager", "VOYAGER_S1D1", "Star Trek: Voyager", 1, 1),
    ("VOY", "VOY_S5_D4", "Star Trek: Voyager", 5, 4),
    ("Star Trek: Voyager", "VOYAGER_S7D3", "Star Trek: Voyager", 7, 3),
    ("Star Trek: The Next Generation", "STNG_S1_D1", "Star Trek: The Next Generation", 1, 1),
    ("Star Trek: The Next Generation", "NEXTGEN", "Star Trek: The Next Generation", 1, 1),
    ("Star Trek: The Next Generation", "NEXTGEN2", "Star Trek: The Next Generation", 1, 2),
    ("Star Trek: The Next Generation", "STNGD3", "Star Trek: The Next Generation", 1, 3),
    ("TNG", "TNG_S7_D7", "Star Trek: The Next Generation", 7, 7),
    ("Star Trek: Deep Space Nine", "DS9_S1_D1", "Star Trek: Deep Space Nine", 1, 1),
    ("DS9", "DS9_S4_D1", "Star Trek: Deep Space Nine", 4, 1),
    ("Star Trek Deep Space Nine", "DS9_S7_D7", "Star Trek: Deep Space Nine", 7, 7),
])
def test_match_disc(registry, hint, label, expected_series, expected_season, expected_disc):
    matched = registry.match_disc(hint, label)
    assert matched is not None
    profile, s, d = matched
    assert profile["series_name"] == expected_series
    assert s == expected_season
    assert d == expected_disc


def test_voyager_s1d1_mapping(registry):
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5516},
        {"id": "t02", "track_index": 1, "duration_seconds": 2755},
        {"id": "t03", "track_index": 2, "duration_seconds": 2753},
    ]
    results = registry.map_tracks("Star Trek: Voyager", "VOYAGER_S1D1", 1, 1, tracks)
    assert len(results) == 3
    assert results[0]["canonical_episode"] == 1
    assert results[0]["canonical_title"] == "Caretaker"
    assert results[0]["second_episode"] is None
    assert results[0]["confidence"] == 1.0

    assert results[1]["canonical_episode"] == 2
    assert results[1]["canonical_title"] == "Parallax"

    assert results[2]["canonical_episode"] == 3
    assert results[2]["canonical_title"] == "Time and Again"


def test_voyager_s7d3_mapping(registry):
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5095},
        {"id": "t02", "track_index": 1, "duration_seconds": 2638},
        {"id": "t03", "track_index": 2, "duration_seconds": 2641},
    ]
    results = registry.map_tracks("Star Trek: Voyager", "VOYAGER_S7D3", 7, 3, tracks)
    assert len(results) == 3
    # Flesh and Blood is 2-part
    assert results[0]["canonical_episode"] == 9
    assert results[0]["second_episode"] == 10
    assert results[0]["canonical_title"] == "Flesh and Blood"

    # Shattered is episode 11
    assert results[1]["canonical_episode"] == 11
    assert results[1]["canonical_title"] == "Shattered"

    # Lineage is episode 12
    assert results[2]["canonical_episode"] == 12
    assert results[2]["canonical_title"] == "Lineage"


def test_tng_s1d1_and_s7d7(registry):
    tracks_s1d1 = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5600},
        {"id": "t02", "track_index": 1, "duration_seconds": 2700},
        {"id": "t03", "track_index": 2, "duration_seconds": 2700},
    ]
    results_s1 = registry.map_tracks("Star Trek: The Next Generation", "STNG_S1_D1", 1, 1, tracks_s1d1)
    assert results_s1[0]["canonical_episode"] == 1
    assert results_s1[0]["canonical_title"] == "Encounter at Farpoint"
    assert results_s1[0]["second_episode"] is None
    assert results_s1[1]["canonical_episode"] == 2
    assert results_s1[1]["canonical_title"] == "The Naked Now"
    assert results_s1[2]["canonical_episode"] == 3

    tracks_s7d7 = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5400},
    ]
    results_s7 = registry.map_tracks("Star Trek: The Next Generation", "STNG_S7_D7", 7, 7, tracks_s7d7)
    assert len(results_s7) == 1
    assert results_s7[0]["canonical_episode"] == 25
    assert results_s7[0]["canonical_title"] == "All Good Things..."
    assert results_s7[0]["second_episode"] is None


def test_ds9_s1d1_and_s4d1(registry):
    tracks_s1 = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5500},
        {"id": "t02", "track_index": 1, "duration_seconds": 2700},
        {"id": "t03", "track_index": 2, "duration_seconds": 2700},
    ]
    results_s1 = registry.map_tracks("Star Trek: Deep Space Nine", "DS9_S1_D1", 1, 1, tracks_s1)
    assert results_s1[0]["canonical_episode"] == 1
    assert results_s1[0]["canonical_title"] == "Emissary"
    assert results_s1[0]["second_episode"] is None
    assert results_s1[1]["canonical_episode"] == 2
    assert results_s1[1]["canonical_title"] == "Past Prologue"

    tracks_s4 = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5500},
        {"id": "t02", "track_index": 1, "duration_seconds": 2700},
        {"id": "t03", "track_index": 2, "duration_seconds": 2700},
    ]
    results_s4 = registry.map_tracks("Star Trek: Deep Space Nine", "DS9_S4_D1", 4, 1, tracks_s4)
    assert results_s4[0]["canonical_episode"] == 1
    assert results_s4[0]["canonical_title"] == "The Way of the Warrior"
    assert results_s4[0]["second_episode"] is None
    assert results_s4[1]["canonical_episode"] == 2
    assert results_s4[1]["canonical_title"] == "The Visitor"


def test_rocko_modern_life_duplicate_cuts(registry):
    # Simulates Rocko S1D2 where MakeMKV extracts both A (even) and D (odd) cuts
    tracks = [
        {"id": "t00", "track_index": 0, "duration_seconds": 1398, "raw_filename": "A1_t00.mkv"},
        {"id": "t01", "track_index": 1, "duration_seconds": 1300, "raw_filename": "D1_t01.mkv"},
        {"id": "t02", "track_index": 2, "duration_seconds": 1398, "raw_filename": "A4_t02.mkv"},
        {"id": "t03", "track_index": 3, "duration_seconds": 1300, "raw_filename": "D1_t03.mkv"},
    ]
    results = registry.map_tracks("Rockos Modern Life", "ROCKOSMODERNLIFE_S1D2", 1, 2, tracks)
    assert len(results) == 4

    # t00 (track_index 0) -> E15-E16
    assert results[0]["canonical_episode"] == 15
    assert results[0]["second_episode"] == 16
    assert results[0]["canonical_title"] == "A Sucker for the Suck-O-Matic"
    assert results[0]["is_extra"] is False

    # t01 (track_index 1) -> Duplicate cut (not mapped to E17-E18!)
    assert results[1]["canonical_episode"] is None
    assert results[1]["canonical_title"] == "Duplicate / Alternate Cut"
    assert results[1]["is_extra"] is True

    # t02 (track_index 2) -> E17-E18
    assert results[2]["canonical_episode"] == 17
    assert results[2]["second_episode"] == 18
    assert results[2]["canonical_title"] == "Carnival Knowledge"
    assert results[2]["is_extra"] is False

    # t03 (track_index 3) -> Duplicate cut
    assert results[3]["canonical_episode"] is None
    assert results[3]["canonical_title"] == "Duplicate / Alternate Cut"
    assert results[3]["is_extra"] is True



def test_metadata_fetcher_integration():
    fetcher = MetadataFetcher()
    assert fetcher.boxset_registry is not None

    tracks = [
        {"id": "job1_t01", "track_index": 0, "duration_seconds": 5500},
        {"id": "job1_t02", "track_index": 1, "duration_seconds": 2700},
        {"id": "job1_t03", "track_index": 2, "duration_seconds": 2700},
    ]
    # Call map_disc_tracks_deterministically with Star Trek: Voyager
    mapped = fetcher.map_disc_tracks_deterministically(
        show_name="Star Trek: Voyager",
        season=1,
        disc_number=1,
        tracks=tracks,
        canonical_episodes=[],
        raw_label="VOYAGER_S1D1"
    )
    assert len(mapped) == 3
    assert mapped[0]["confidence"] == 1.0
    assert mapped[0]["canonical_episode"] == 1
    assert mapped[0]["canonical_title"] == "Caretaker"
    assert mapped[1]["canonical_episode"] == 2
    assert mapped[1]["canonical_title"] == "Parallax"
    assert mapped[2]["canonical_episode"] == 3
    assert mapped[2]["canonical_title"] == "Time and Again"


def test_fingerprint_parks_and_recreation_generic_label(registry):
    # Simulates disc with generic label "PARKS_AND_RECREATION" and S1D1 track indices
    tracks = [
        {"id": "t00", "track_index": 0, "duration_seconds": 1300},
        {"id": "t01", "track_index": 1, "duration_seconds": 1300},
        {"id": "t02", "track_index": 2, "duration_seconds": 1300},
        {"id": "t03", "track_index": 3, "duration_seconds": 1300},
        {"id": "t04", "track_index": 4, "duration_seconds": 1300},
        {"id": "t06", "track_index": 6, "duration_seconds": 1300},
    ]
    # No season, no disc number in label or arguments
    mapped = registry.map_tracks("", "PARKS_AND_RECREATION", None, None, tracks)
    assert mapped is not None
    assert len(mapped) == 6
    assert mapped[0]["canonical_show"] == "Parks and Recreation"
    assert mapped[0]["canonical_season"] == 1
    assert mapped[0]["canonical_episode"] == 1
    assert mapped[0]["canonical_title"] == "Make My Pit a Park"
    assert mapped[5]["canonical_episode"] == 6
    assert mapped[5]["canonical_title"] == "Rock Show"


def test_fingerprint_parks_and_recreation_s4d4(registry):
    # Season 4 Disc 4 has tracks [6, 7, 8]
    tracks = [
        {"id": "t06", "track_index": 6, "duration_seconds": 1300},
        {"id": "t07", "track_index": 7, "duration_seconds": 1300},
        {"id": "t08", "track_index": 8, "duration_seconds": 1300},
    ]
    mapped = registry.map_tracks("Parks and Rec", "PARKS_AND_REC", None, None, tracks)
    assert mapped is not None
    assert len(mapped) == 3
    assert mapped[0]["canonical_season"] == 4
    assert mapped[0]["canonical_episode"] == 20
    assert mapped[2]["canonical_episode"] == 22


def test_fingerprint_voyager_duration_signature(registry):
    # Voyager S1D1 has track 0 (Caretaker) > 4800s and two ~45m episodes
    tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 5516},
        {"id": "t02", "track_index": 1, "duration_seconds": 2755},
        {"id": "t03", "track_index": 2, "duration_seconds": 2753},
    ]
    mapped = registry.map_tracks("Star Trek: Voyager", "VOYAGER", 1, None, tracks)
    assert mapped is not None
    assert len(mapped) == 3
    assert mapped[0]["canonical_episode"] == 1
    assert mapped[0]["canonical_title"] == "Caretaker"


def test_invader_zim_match_and_chapter_splits(registry):
    # Match Zim Vol 02 Disc 03
    matched = registry.match_disc("Invader Zim", "Zim Vol 02 Disc 03")
    assert matched is not None
    profile, s, d = matched
    assert profile["series_name"] == "Invader Zim"
    assert s == 2
    assert d == 3

    # Chapter splits test
    splits = registry.get_chapter_splits("Invader Zim", "Zim Vol 02 Disc 03")
    assert splits is not None
    assert len(splits) == 5
    assert splits[0]["episode"] == 18
    assert splits[0]["second_episode"] == 19
    assert splits[0]["season"] == 1
    assert splits[0]["title"] == "Plague of Babies"
    assert splits[0]["second_title"] == "Bloaty's Pizza Hog"
    assert splits[0]["chapters"] == [1, 6]
    assert splits[4]["episode"] == 22
    assert splits[4]["title"] == "Halloween Spectacular of Spooky Doom"

    # Match Zim Vol 01 Disc 01
    matched1 = registry.match_disc("Invader Zim", "Zim Vol 01 Disc 01")
    assert matched1 is not None
    p1, s1, d1 = matched1
    assert s1 == 1
    assert d1 == 1

    # Match Zim Vol 02 Disc 06 (Label says Vol 02, Disc 06 has final Season 2 Aired Order episodes)
    matched6 = registry.match_disc("Invader Zim", "Zim Vol 02 Disc 06")
    assert matched6 is not None
    p6, s6, d6 = matched6
    assert p6["series_name"] == "Invader Zim"
    assert d6 == 6
    splits6 = registry.get_chapter_splits("Invader Zim", "Zim Vol 02 Disc 06")
    assert splits6 is not None
    assert len(splits6) == 4
    assert splits6[0]["episode"] == 10
    assert splits6[0]["season"] == 2
    assert splits6[0]["title"] == "The Frycook What Came from All That Space"
    assert splits6[0]["chapters"] == [1, 6]
    assert splits6[3]["season"] == 2
    assert splits6[3]["episode"] == 7
    assert splits6[3]["second_episode"] == 8
    assert splits6[3]["title"] == "Vindicated!"
    assert splits6[3]["second_title"] == "The Voting of the Doomed"


def test_invader_zim_disc5_fingerprint_override_and_chapter_splits(registry):
    from backend.core.chapter_splitter import generate_preliminary_splits

    # Without fingerprint override, Zim Vol 02 Disc 03 matches Disc 3
    fp3 = "ZIM VOL 02 DISC 03:16378304"
    m3 = registry.match_disc("Invader Zim", "Zim Vol 02 Disc 03", disc_fingerprint=fp3)
    assert m3 is not None
    assert (m3[1], m3[2]) == (2, 3)

    # Studio-mislabeled Disc 5 shares the label but has distinct sector fingerprint 16310976 -> Volume 3 Disc 5
    fp5 = "ZIM VOL 02 DISC 03:16310976"
    assert registry.has_fingerprint_override(fp5) is True
    assert registry.has_fingerprint_override(fp3) is False

    m5 = registry.match_disc("Invader Zim", "Zim Vol 02 Disc 03", disc_fingerprint=fp5)
    assert m5 is not None
    assert (m5[1], m5[2]) == (3, 5)

    mapped5 = registry.map_tracks(
        "Invader Zim",
        "Zim Vol 02 Disc 03",
        season=2,
        disc_number=3,
        tracks=[{"id": "t01", "duration_seconds": 7301, "track_index": 0}],
        disc_fingerprint=fp5,
    )
    assert mapped5 is not None
    assert mapped5[0]["canonical_season"] == 1
    assert mapped5[0]["canonical_episode"] == 33
    assert mapped5[0]["second_episode"] == 34
    assert mapped5[0]["canonical_title"] == "GIR Goes Crazy and Stuff"
    assert mapped5[0]["second_title"] == "Dib's Wonderful Life of Doom"

    splits5 = registry.get_chapter_splits("Invader Zim", "Zim Vol 02 Disc 03", disc_fingerprint=fp5)
    assert splits5 is not None
    assert len(splits5) == 5
    assert [(s["season"], s["episode"], s.get("second_episode")) for s in splits5] == [
        (1, 33, 34),
        (1, 32, None),
        (2, 2, None),
        (2, 3, 4),
        (2, 5, 6),
    ]
    assert splits5[0]["chapters"] == [1, 6]
    assert splits5[4]["chapters"] == [25, 31]

    # Chapter splitter uses canonical_season + canonical_episode to select Disc 5 even after disc ejection
    fake_chapters = [
        {"chapter_number": idx + 1, "start_seconds": idx * 240.0, "end_seconds": (idx + 1) * 240.0}
        for idx in range(31)
    ]
    pre_splits, is_boxset = generate_preliminary_splits(
        track={
            "disc_label": "Zim Vol 02 Disc 03",
            "canonical_show": "Invader Zim",
            "canonical_season": 1,
            "canonical_episode": 33,
            "canonical_title": "GIR Goes Crazy and Stuff",
        },
        chapters=fake_chapters,
        disc_label="Zim Vol 02 Disc 03",
        boxset_registry=registry,
    )
    assert is_boxset is True
    assert len(pre_splits) == 5
    assert [(s["canonical_season"], s["canonical_episode"], s.get("second_episode")) for s in pre_splits] == [
        (1, 33, 34),
        (1, 32, None),
        (2, 2, None),
        (2, 3, 4),
        (2, 5, 6),
    ]


def test_prepare_boxset_reidentify_tracks_and_persisted_fingerprint(registry):
    from unittest.mock import patch
    from backend.api.main import _prepare_boxset_reidentify_tracks
    from backend.core.drive_manager import DriveManager

    raw_tracks = [
        {"id": "d0cc862c_t01", "job_id": "d0cc862c", "track_index": 0, "duration_seconds": 7308, "status": "staged", "raw_filename": "B1_t00.mkv"},
        {"id": "d0cc862c_s01e19", "job_id": "d0cc862c", "track_index": 0, "duration_seconds": 1464, "status": "staged", "raw_filename": "d0cc862c_t01_s01e19.mkv"},
        {"id": "d0cc862c_s01e20", "job_id": "d0cc862c", "track_index": 1, "duration_seconds": 1466, "status": "staged", "raw_filename": "d0cc862c_t02_s01e20.mkv"},
        {"id": "d0cc862c_s02e01", "job_id": "d0cc862c", "track_index": 2, "duration_seconds": 1467, "status": "staged", "raw_filename": "d0cc862c_t03_s02e01.mkv"},
        {"id": "d0cc862c_s02e02", "job_id": "d0cc862c", "track_index": 3, "duration_seconds": 1462, "status": "staged", "raw_filename": "d0cc862c_t04_s02e02.mkv"},
        {"id": "d0cc862c_s02e03", "job_id": "d0cc862c", "track_index": 4, "duration_seconds": 1450, "status": "staged", "raw_filename": "d0cc862c_t05_s02e03.mkv"},
        {"id": "d0cc862c_t99", "job_id": "d0cc862c", "track_index": 5, "duration_seconds": 600, "status": "ignored", "raw_filename": "C5_t05.mkv"},
    ]
    prepared = _prepare_boxset_reidentify_tracks(raw_tracks)
    assert [t["id"] for t in prepared] == [
        "d0cc862c_s01e19",
        "d0cc862c_s01e20",
        "d0cc862c_s02e01",
        "d0cc862c_s02e02",
        "d0cc862c_s02e03",
    ]

    dm = DriveManager.__new__(DriveManager)
    dm._completed_disc_fingerprints = {
        "ZIM VOL 02 DISC 03:16310976": {
            "job_id": "d0cc862c",
            "disc_label": "Zim Vol 02 Disc 03",
            "fingerprint": "ZIM VOL 02 DISC 03:16310976",
        }
    }
    with patch.object(dm, "_load_completed_fingerprints"):
        saved_fp = dm.get_fingerprint_for_job("d0cc862c")
    assert saved_fp == "ZIM VOL 02 DISC 03:16310976"

    mapped = registry.map_tracks(
        "Invader Zim",
        "Zim Vol 02 Disc 03",
        season=2,
        disc_number=3,
        tracks=prepared,
        disc_fingerprint=saved_fp,
    )
    assert mapped is not None
    assert [(m["canonical_season"], m["canonical_episode"], m["second_episode"]) for m in mapped] == [
        (1, 33, 34),
        (1, 32, None),
        (2, 2, None),
        (2, 3, 4),
        (2, 5, 6),
    ]




