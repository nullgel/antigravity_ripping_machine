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


def test_generic_disc_label_does_not_false_match_parks_and_recreation(registry):
    # Simulates an unrelated 9-track Flintstones DVD with generic label "DISC"
    tracks = [
        {"id": f"trk_{i}", "track_index": i, "duration_seconds": 1570}
        for i in range(9)
    ]
    assert registry.find_disc_by_fingerprint("Disc", "DISC", tracks) is None
    assert registry.find_disc_by_fingerprint("", "DISC", tracks) is None
    assert registry.map_tracks("Disc", "DISC", None, None, tracks) is None
    assert registry.map_tracks("", "DISC", None, None, tracks) is None


@pytest.mark.asyncio
async def test_process_ripped_tracks_adopts_ai_triage_before_catalog_lookup_on_generic_disc(registry, tmp_path):
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    import backend.api.main as api_main
    from backend.core.job_store import JobStore
    from backend.intelligence.gemini_matcher import DiscTriageResult, IdentificationResult
    from backend.services.pipeline import process_ripped_tracks

    test_job_store = JobStore(tmp_path / "test_generic_disc.db")
    await test_job_store.init_db()

    flintstones_eps = [
        {"season": 2, "episode": 9, "title": "The House Guest", "runtime": 26},
        {"season": 2, "episode": 10, "title": "The X-Ray Story", "runtime": 26},
    ]

    for disc_lbl, job_id in (("DISC", "gen_disc_1"), ("7000080018_1", "num_disc_1")):
        raw_dir = tmp_path / "raw" / f"{job_id}_{disc_lbl}"
        raw_dir.mkdir(parents=True)
        for i in range(9):
            (raw_dir / f"title_t{i:02d}.mkv").write_bytes(b"0" * 1024)

        await test_job_store.create_job(job_id=job_id, disc_label=disc_lbl, disc_type="DVD", device="/dev/sr3")

        catalog_queries = []

        async def fake_get_canonical(show_title, season=None):
            catalog_queries.append(show_title)
            if "flintstones" in (show_title or "").lower():
                return flintstones_eps
            return [{"season": 1, "episode": i, "title": f"False Hit {i}"} for i in range(1, 20)]

        fake_triage = DiscTriageResult(
            media_type="tv",
            canonical_title="The Flintstones",
            year=1960,
            season=2,
            is_animated=True,
            animation_style="2d",
            confidence=0.95,
            reasoning="Classic 1960 cartoon frames showing Fred and Wilma.",
        )

        orig_staging = api_main.settings.staging_dir
        orig_transcode = api_main.settings.transcode_enabled
        orig_triage = api_main.settings.pre_transcode_ai_triage
        orig_auto_ai = api_main.settings.auto_ai_match_after_transcode
        orig_key = api_main.settings.gemini_api_key
        orig_review = api_main.settings.review_mode

        try:
            api_main.settings.staging_dir = tmp_path / "staging"
            api_main.settings.staging_dir.mkdir(parents=True, exist_ok=True)
            api_main.settings.transcode_enabled = False
            api_main.settings.pre_transcode_ai_triage = True
            api_main.settings.auto_ai_match_after_transcode = False
            api_main.settings.gemini_api_key = "test-gemini-key"
            api_main.settings.review_mode = True

            fake_matcher = SimpleNamespace(
                api_key="test-gemini-key",
                client=MagicMock(),
                model_name="gemini-test",
                triage_disc=AsyncMock(return_value=fake_triage),
                match_track=AsyncMock(
                    return_value=IdentificationResult(
                        show_title="The Flintstones",
                        season=2,
                        episode=9,
                        episode_title="The House Guest",
                        confidence=0.95,
                        media_type="tv",
                    )
                ),
            )

            with ExitStack() as stack:
                stack.enter_context(patch.object(api_main, "job_store", test_job_store))
                stack.enter_context(patch.object(api_main, "gemini_matcher", fake_matcher))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "boxset_registry", registry))
                stack.enter_context(patch.object(api_main.media_analyzer, "get_duration", new_callable=AsyncMock, return_value=1570))
                stack.enter_context(patch.object(api_main.media_analyzer, "probe", new_callable=AsyncMock, return_value={"streams": [{"codec_type": "video", "width": 720, "height": 480}]}))
                stack.enter_context(patch.object(api_main.media_analyzer, "extract_thumbnail", new_callable=AsyncMock))
                stack.enter_context(patch.object(api_main.media_analyzer, "extract_title_card_frames", new_callable=AsyncMock, return_value=[]))
                stack.enter_context(patch.object(api_main.media_analyzer, "extract_subtitles_sample", new_callable=AsyncMock, return_value=""))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "get_canonical_episodes", side_effect=fake_get_canonical))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "search_show", new_callable=AsyncMock, return_value={"title": "The Flintstones", "year": 1960}))
                stack.enter_context(patch.object(api_main.metadata_fetcher, "is_show_animated", new_callable=AsyncMock, return_value=True))
                stack.enter_context(patch.object(api_main, "broadcast_ws", new_callable=AsyncMock))
                stack.enter_context(patch.object(api_main, "emit_log", new_callable=AsyncMock))

                await process_ripped_tracks(job_id, disc_lbl, "DVD", raw_dir, device_path="/dev/sr3")

            assert catalog_queries == ["The Flintstones"]
            tracks = await test_job_store.get_tracks_for_job(job_id)
            assert tracks
            assert all(t["canonical_show"] != "Parks and Recreation" for t in tracks)
            assert all(t["canonical_show"] == "The Flintstones" for t in tracks)
        finally:
            api_main.settings.staging_dir = orig_staging
            api_main.settings.transcode_enabled = orig_transcode
            api_main.settings.pre_transcode_ai_triage = orig_triage
            api_main.settings.auto_ai_match_after_transcode = orig_auto_ai
            api_main.settings.gemini_api_key = orig_key
            api_main.settings.review_mode = orig_review


def test_boxset_rejects_shifted_pressing_with_leading_copyright_reel():
    registry = BoxSetRegistry()

    # Exact Over the Garden Wall Blu-ray pressing layout with 341s copyright reel at t00
    shifted_tracks = [
        {"id": "t01", "track_index": 0, "duration_seconds": 341},
        {"id": "t02", "track_index": 1, "duration_seconds": 676},
        {"id": "t03", "track_index": 2, "duration_seconds": 694},
        {"id": "t04", "track_index": 3, "duration_seconds": 696},
        {"id": "t05", "track_index": 4, "duration_seconds": 696},
        {"id": "t06", "track_index": 5, "duration_seconds": 695},
        {"id": "t07", "track_index": 6, "duration_seconds": 695},
        {"id": "t08", "track_index": 7, "duration_seconds": 696},
        {"id": "t09", "track_index": 8, "duration_seconds": 695},
        {"id": "t10", "track_index": 9, "duration_seconds": 695},
        {"id": "t11", "track_index": 10, "duration_seconds": 695},
        {"id": "t12", "track_index": 11, "duration_seconds": 500},
        {"id": "t13", "track_index": 12, "duration_seconds": 540},
    ]
    assert registry.map_tracks("Over the Garden Wall", "OVER_THE_GARDEN_WALL", 1, 1, shifted_tracks) is None

    # Clean pressing without leading reel still maps deterministically S01E01-S01E10
    clean_tracks = [
        {"id": f"c{i+1:02d}", "track_index": i, "duration_seconds": d}
        for i, d in enumerate([676, 694, 696, 696, 695, 695, 696, 695, 695, 695, 540, 500])
    ]
    mapped = registry.map_tracks("Over the Garden Wall", "OVER_THE_GARDEN_WALL", 1, 1, clean_tracks)
    assert mapped is not None
    eps = [m for m in mapped if not m["is_extra"]]
    assert [m["canonical_episode"] for m in eps] == list(range(1, 11))
    assert all(m["confidence"] == 1.0 for m in eps)


def test_futurama_boxset_maps_all_volumes_to_tmdb_aired_order(registry):
    from collections import Counter

    profile = next(p for p in registry.profiles if p.get("series_name") == "Futurama")
    seen_episodes = set()
    season_counts = Counter()

    for vol_str, discs in sorted(profile["seasons"].items(), key=lambda kv: int(kv[0])):
        for disc_str, entries in sorted(discs.items(), key=lambda kv: int(kv[0])):
            raw_tracks = [
                {
                    "id": f"fut_v{vol_str}_d{disc_str}_t{entry['index']}",
                    "track_index": entry["index"],
                    "duration_seconds": 1350,
                }
                for entry in entries
            ]
            mapped = registry.map_tracks(
                "Futurama",
                f"FUTURAMA_S{vol_str}D{disc_str}",
                int(vol_str),
                int(disc_str),
                raw_tracks,
            )
            assert mapped is not None, f"Failed to map Futurama Vol {vol_str} Disc {disc_str}"
            for m in mapped:
                if m["is_extra"]:
                    continue
                pair = (m["canonical_season"], m["canonical_episode"])
                assert pair not in seen_episodes, f"Duplicate episode mapping {pair}"
                seen_episodes.add(pair)
                season_counts[m["canonical_season"]] += 1

    assert dict(sorted(season_counts.items())) == {
        1: 9,
        2: 20,
        3: 15,
        4: 12,
        5: 16,
        6: 26,
        7: 26,
    }
    assert len(seen_episodes) == 124

    # Specific key disc checks
    s1d3 = registry.map_tracks(
        "Futurama",
        "FUTURAMA_S1_D3",
        1,
        3,
        [{"id": f"t{i}", "track_index": i, "duration_seconds": 1352} for i in range(4)],
    )
    assert s1d3 is not None
    assert [(m["canonical_season"], m["canonical_episode"], m["canonical_title"]) for m in s1d3] == [
        (2, 1, "A Flight to Remember"),
        (2, 2, "Mars University"),
        (2, 3, "When Aliens Attack"),
        (2, 4, "Fry & the Slurm Factory"),
    ]

    s2d2 = registry.map_tracks(
        "Futurama",
        "FUTURAMA_S2D2",
        2,
        2,
        [{"id": f"t{i}", "track_index": i, "duration_seconds": 1354} for i in range(5)],
    )
    assert s2d2 is not None
    assert [(m["canonical_season"], m["canonical_episode"]) for m in s2d2] == [
        (2, 11),
        (2, 10),
        (2, 12),
        (2, 13),
        (2, 15),
    ]

    s2d4 = registry.map_tracks(
        "Futurama",
        "FUTURAMA_S2D4",
        2,
        4,
        [{"id": f"t{i}", "track_index": i, "duration_seconds": 1355} for i in range(4)],
    )
    assert s2d4 is not None
    assert [(m["canonical_season"], m["canonical_episode"], m["canonical_title"]) for m in s2d4] == [
        (2, 20, "Anthology of Interest I"),
        (3, 2, "War Is the H-Word"),
        (3, 1, "The Honking"),
        (3, 3, "The Cryonic Woman"),
    ]





