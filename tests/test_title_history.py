from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.api import main as api_main
from backend.api.schemas import DriveInfo
from backend.core.drive_manager import DriveState
from backend.core.job_store import JobStore
from backend.services.title_history import annotate_titles_with_rip_history


def _rs_s4_eps():
    return [
        {"season": 4, "episode": 14, "title": "Ace Balthazar Lives"},
        {"season": 4, "episode": 15, "title": "Do or Diaper"},
        {"season": 4, "episode": 16, "title": "Quips"},
        {"season": 4, "episode": 17, "title": "Caveman"},
        {"season": 4, "episode": 18, "title": "That's My Television"},
        {"season": 4, "episode": 19, "title": "A Bunch of Full Grown Geese"},
        {"season": 4, "episode": 20, "title": "Fool Me Twice"},
        {"season": 4, "episode": 21, "title": "Limousine Lunchtime"},
        {"season": 4, "episode": 22, "title": "Picking Up Margaret"},
        {"season": 4, "episode": 23, "title": "K.I.L.I.T. Radio"},
        {"season": 4, "episode": 24, "title": "Carter and Briggs"},
        {"season": 4, "episode": 25, "title": "Skips' Stress"},
    ]


@pytest.mark.asyncio
async def test_annotate_regular_show_s4_disc2_missing_titles_and_followup_rerip(tmp_path):
    store = JobStore(tmp_path / "hist.db")
    await store.init_db()

    await store.create_job("f1b8d0ad", "REGULAR_SHOW_SEASON_4_DISC_2", "DVD", "/dev/sr5")
    specs = [
        ("f1b8d0ad_t01", 0, 8216, "E1_t00.mkv", "ignored", None, None, "Play All Compilation (Skipped)", "Auto-detected redundant 'Play All' compilation"),
        ("f1b8d0ad_t02", 1, 684, "C1_t01.mkv", "staged", 4, 14, "Ace Balthazar Lives", "AI match"),
        ("f1b8d0ad_t03", 2, 684, "C2_t02.mkv", "staged", 4, 15, "Do or Diaper", "AI match"),
        ("f1b8d0ad_t04", 3, 684, "C3_t03.mkv", "ignored", 4, None, "Duplicate Play-All Track (C3_t03.mkv)", "Duplicate DVD title cut (C3_t03.mkv, 11m 24s) detected"),
        ("f1b8d0ad_t05", 4, 685, "C4_t04.mkv", "ignored", 4, None, "Duplicate Play-All Track (C4_t04.mkv)", "Duplicate DVD title cut (C4_t04.mkv, 11m 25s) detected"),
        ("f1b8d0ad_t06", 5, 685, "C5_t05.mkv", "staged", 4, 18, "That's My Television", "AI match"),
        ("f1b8d0ad_t07", 6, 685, "C6_t06.mkv", "staged", 4, 19, "A Bunch of Full Grown Geese", "AI match"),
        ("f1b8d0ad_t08", 7, 684, "D1_t07.mkv", "staged", 4, 20, "Fool Me Twice", "AI match"),
        ("f1b8d0ad_t09", 8, 685, "D2_t08.mkv", "staged", 4, 21, "Limousine Lunchtime", "AI match"),
        ("f1b8d0ad_t10", 9, 684, "D3_t09.mkv", "staged", 4, 22, "Picking Up Margaret", "AI match"),
        ("f1b8d0ad_t11", 10, 682, "D4_t10.mkv", "staged", 4, 23, "K.I.L.I.T. Radio", "AI match"),
        ("f1b8d0ad_t12", 11, 684, "D5_t11.mkv", "staged", 4, 24, "Carter and Briggs", "AI match"),
        ("f1b8d0ad_t13", 12, 684, "D6_t12.mkv", "ignored", 4, None, "Duplicate Play-All Track (D6_t12.mkv)", "Duplicate DVD title cut (D6_t12.mkv, 11m 24s) detected"),
    ]
    for tid, idx, dur, fn, st, sea, ep, title, reason in specs:
        await store.add_track(tid, "f1b8d0ad", idx, dur, fn, str(tmp_path / fn))
        await store.update_track(
            tid,
            status=st,
            canonical_show="Regular Show" if st != "ignored" or ep is not None else None,
            canonical_season=sea,
            canonical_episode=ep,
            canonical_title=title,
            reasoning=reason,
        )

    scanned_titles = [
        {"index": 0, "name": "Title 0", "duration_seconds": 8216, "filename": "E1_t00.mkv", "is_play_all": True},
        {"index": 1, "name": "Title 1", "duration_seconds": 683, "filename": "C1_t01.mkv", "is_play_all": False},
        {"index": 2, "name": "Title 2", "duration_seconds": 684, "filename": "C2_t02.mkv", "is_play_all": False},
        {"index": 3, "name": "Title 3", "duration_seconds": 683, "filename": "C3_t03.mkv", "is_play_all": False},
        {"index": 4, "name": "Title 4", "duration_seconds": 684, "filename": "C4_t04.mkv", "is_play_all": False},
        {"index": 5, "name": "Title 5", "duration_seconds": 685, "filename": "C5_t05.mkv", "is_play_all": False},
        {"index": 6, "name": "Title 6", "duration_seconds": 684, "filename": "C6_t06.mkv", "is_play_all": False},
        {"index": 7, "name": "Title 7", "duration_seconds": 684, "filename": "D1_t07.mkv", "is_play_all": False},
        {"index": 8, "name": "Title 8", "duration_seconds": 684, "filename": "D2_t08.mkv", "is_play_all": False},
        {"index": 9, "name": "Title 9", "duration_seconds": 683, "filename": "D3_t09.mkv", "is_play_all": False},
        {"index": 10, "name": "Title 10", "duration_seconds": 681, "filename": "D4_t10.mkv", "is_play_all": False},
        {"index": 11, "name": "Title 11", "duration_seconds": 683, "filename": "D5_t11.mkv", "is_play_all": False},
        {"index": 12, "name": "Title 12", "duration_seconds": 684, "filename": "D6_t12.mkv", "is_play_all": False},
    ]

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=_rs_s4_eps())), \
         patch.object(api_main.settings, "media_dir", tmp_path / "empty_plex"):
        meta = await annotate_titles_with_rip_history(api_main, "REGULAR_SHOW_SEASON_4_DISC_2", scanned_titles)

    assert meta == {"has_prior_rip": True, "missing_count": 3, "prior_job_id": "f1b8d0ad"}
    assert scanned_titles[0]["rip_status"] == "play_all"
    assert scanned_titles[0]["is_missing"] is False
    assert scanned_titles[1]["rip_status"] == "staged"
    assert scanned_titles[1]["matched_label"] == 'S04E14 "Ace Balthazar Lives"'

    assert scanned_titles[3]["is_missing"] is True
    assert scanned_titles[3]["rip_status"] == "missing"
    assert scanned_titles[3]["likely_episode"] == 'Likely S04E16 "Quips"'

    assert scanned_titles[4]["is_missing"] is True
    assert scanned_titles[4]["likely_episode"] == 'Likely S04E17 "Caveman"'

    assert scanned_titles[12]["is_missing"] is True
    assert scanned_titles[12]["likely_episode"] == 'Likely S04E25 "Skips\' Stress"'

    # Selective follow-up rip exports C3_t03.mkv -> missing_count drops to 2 and Title #3 becomes in_plex
    await store.create_job("sel_01", "REGULAR_SHOW_SEASON_4_DISC_2", "DVD", "/dev/sr5")
    await store.add_track("sel_01_t01", "sel_01", 0, 684, "C3_t03.mkv", str(tmp_path / "sel_c3.mkv"))
    await store.update_track(
        "sel_01_t01",
        status="exported",
        canonical_show="Regular Show",
        canonical_season=4,
        canonical_episode=16,
        canonical_title="Quips",
    )

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=_rs_s4_eps())), \
         patch.object(api_main.settings, "media_dir", tmp_path / "empty_plex"):
        meta_after = await annotate_titles_with_rip_history(api_main, "REGULAR_SHOW_SEASON_4_DISC_2", scanned_titles)

    assert meta_after["missing_count"] == 2
    assert scanned_titles[3]["is_missing"] is False
    assert scanned_titles[3]["rip_status"] == "in_plex"
    assert scanned_titles[3]["matched_label"] == 'S04E16 "Quips"'


@pytest.mark.asyncio
async def test_shared_label_disambiguation_and_extra_skipped(tmp_path):
    store = JobStore(tmp_path / "shared.db")
    await store.init_db()

    # Two discs share identical label 'REGULAR SHOW SEASON 3' with different track counts & filenames
    await store.create_job("disc1", "REGULAR SHOW SEASON 3", "DVD", "/dev/sr0")
    await store.add_track("disc1_t01", "disc1", 0, 8155, "REGULAR SHOW SEASON 3 DISC 1-B1_t00.mkv", "/tmp/d1_0")
    await store.add_track("disc1_t02", "disc1", 1, 680, "REGULAR SHOW SEASON 3 DISC 1-C1_t01.mkv", "/tmp/d1_1")
    await store.add_track("disc1_t03", "disc1", 2, 300, "REGULAR SHOW SEASON 3 DISC 1-E2_t02.mkv", "/tmp/d1_2")
    await store.update_track("disc1_t01", status="ignored", canonical_title="Play All Compilation")
    await store.update_track("disc1_t02", status="staged", canonical_show="Regular Show", canonical_season=3, canonical_episode=1, canonical_title="Stick Hockey")
    await store.update_track("disc1_t03", status="ignored", canonical_show="Regular Show", canonical_season=3, canonical_episode=None, canonical_title="Special Feature (Skipped)")

    await store.create_job("disc3", "REGULAR SHOW SEASON 3", "DVD", "/dev/sr1")
    await store.add_track("disc3_t01", "disc3", 0, 6792, "REGULAR SHOW SEASON 3 DISC 3-B1_t00.mkv", "/tmp/d3_0")
    await store.add_track("disc3_t02", "disc3", 1, 679, "REGULAR SHOW SEASON 3 DISC 3-C1_t01.mkv", "/tmp/d3_1")
    await store.update_track("disc3_t01", status="ignored", canonical_title="Play All Compilation")
    await store.update_track("disc3_t02", status="staged", canonical_show="Regular Show", canonical_season=3, canonical_episode=30, canonical_title="Trucker Hall of Fame")

    # Scanning Disc 1 (suffixed DB filenames vs raw MakeMKV filenames B1_t00.mkv / C1_t01.mkv / E2_t02.mkv)
    titles_d1 = [
        {"index": 0, "name": "Title 0", "duration_seconds": 8155, "filename": "B1_t00.mkv", "is_play_all": True},
        {"index": 1, "name": "Title 1", "duration_seconds": 680, "filename": "C1_t01.mkv", "is_play_all": False},
        {"index": 2, "name": "Title 2", "duration_seconds": 300, "filename": "E2_t02.mkv", "is_play_all": False},
    ]

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=[])), \
         patch.object(api_main.settings, "media_dir", tmp_path / "empty_plex"):
        meta = await annotate_titles_with_rip_history(api_main, "REGULAR SHOW SEASON 3", titles_d1)

    assert meta["prior_job_id"] == "disc1"
    assert meta["missing_count"] == 0
    assert titles_d1[1]["rip_status"] == "staged"
    assert titles_d1[1]["matched_label"] == 'S03E01 "Stick Hockey"'
    # Short ignored extra (<65% median episode runtime) is tagged extra_skipped, NOT missing
    assert titles_d1[2]["rip_status"] == "extra_skipped"
    assert titles_d1[2]["is_missing"] is False


@pytest.mark.asyncio
async def test_brand_new_disc_and_handbrake_position_matching_endpoint(tmp_path):
    store = JobStore(tmp_path / "hb.db")
    await store.init_db()

    # 1. Brand-new disc -> no prior rip
    drv_new = DriveInfo(device_path="/dev/sr8", state=DriveState.DISC_DETECTED.value, disc_label="BRAND_NEW_DISC", disc_type="DVD")
    scanned_new = [
        {"index": 1, "name": "Title 1", "duration_seconds": 1360, "chapters": 4, "no_dvdnav": True},
        {"index": 2, "name": "Title 2", "duration_seconds": 1355, "chapters": 4, "no_dvdnav": True},
    ]

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(api_main.drive_manager, "_drives", {"/dev/sr8": drv_new}), \
         patch.object(api_main.transcoder, "scan_dvd_titles_fast", new=AsyncMock(return_value=scanned_new)), \
         patch.object(api_main.transcoder.salvage_ripper, "_needs_scsi_css_unlock", return_value=False):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_main.app), base_url="http://test") as ac:
            res_new = await ac.get("/api/drive/titles?device_path=/dev/sr8")

    assert res_new.status_code == 200
    body_new = res_new.json()
    assert body_new["has_prior_rip"] is False
    assert body_new["missing_count"] == 0
    assert all(t["is_missing"] is False and t["rip_status"] is None for t in body_new["titles"])

    # 2. HandBrake 1-based title indices (no MakeMKV filenames) match prior tracks by position + duration
    await store.create_job("hb_job", "HANDBRAKE_SHOW_D1", "DVD", "/dev/sr8")
    await store.add_track("hb_t0", "hb_job", 0, 1360, "hb_title_01.mkv", "/tmp/hb0")
    await store.add_track("hb_t1", "hb_job", 1, 1355, "hb_title_02.mkv", "/tmp/hb1")
    await store.update_track("hb_t0", status="staged", canonical_show="Test Show", canonical_season=1, canonical_episode=1, canonical_title="Pilot")
    await store.update_track("hb_t1", status="ignored", canonical_title="Duplicate Title", reasoning="Duplicate track")

    drv_hb = DriveInfo(device_path="/dev/sr8", state=DriveState.DISC_DETECTED.value, disc_label="HANDBRAKE_SHOW_D1", disc_type="DVD")
    with patch.object(api_main, "job_store", store), \
         patch.object(api_main, "active_pipeline_drives", set()), \
         patch.object(api_main.drive_manager, "_drives", {"/dev/sr8": drv_hb}), \
         patch.object(api_main.transcoder, "scan_dvd_titles_fast", new=AsyncMock(return_value=scanned_new)), \
         patch.object(api_main.transcoder.salvage_ripper, "_needs_scsi_css_unlock", return_value=False), \
         patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=[{"season": 1, "episode": 1, "title": "Pilot"}, {"season": 1, "episode": 2, "title": "Second Story"}])), \
         patch.object(api_main.settings, "media_dir", tmp_path / "empty_plex"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api_main.app), base_url="http://test") as ac:
            res_hb = await ac.get("/api/drive/titles?device_path=/dev/sr8")

    assert res_hb.status_code == 200
    body_hb = res_hb.json()
    assert body_hb["has_prior_rip"] is True
    assert body_hb["missing_count"] == 1
    assert body_hb["titles"][0]["rip_status"] == "staged"
    assert body_hb["titles"][0]["matched_label"] == 'S01E01 "Pilot"'
    assert body_hb["titles"][1]["is_missing"] is True
    assert body_hb["titles"][1]["likely_episode"] == 'Likely S01E02 "Second Story"'


@pytest.mark.asyncio
async def test_handbrake_scan_aligns_shifted_makemkv_episode_gap_and_extras(tmp_path):
    store = JobStore(tmp_path / "simpsons_s9d4.db")
    await store.init_db()

    # Reproduce SIMPSONS_S9D4: MakeMKV skipped Title #4 (S09E24 "Lost Our Lisa"), shifting subsequent track_index down by 1
    await store.create_job("6d81192f", "SIMPSONS_S9D4", "DVD", "/dev/sr4")
    prior_specs = [
        ("6d81192f_t01", 0, 1368, "title_t00.mkv", "staged", 9, 21, "Girly Edition", "AI match"),
        ("6d81192f_t02", 1, 1368, "title_t01.mkv", "staged", 9, 22, "Trash of the Titans", "AI match"),
        ("6d81192f_t03", 2, 1369, "title_t02.mkv", "staged", 9, 23, "King of the Hill", "AI match"),
        ("6d81192f_t04", 3, 1371, "title_t03.mkv", "staged", 9, 25, "Natural Born Kissers", "AI match"),
        ("6d81192f_t05", 4, 960, "title_t04.mkv", "ignored", 9, None, "Deleted Scenes", "Bonus feature / deleted scenes compilation"),
        ("6d81192f_t06", 5, 515, "title_t05.mkv", "ignored", 9, None, "Storyboard Animatic Special Feature", "Black-and-white storyboard animatics"),
        ("6d81192f_t08", 7, 723, "title_t07.mkv", "ignored", 9, None, "Special Feature (Illustrated Commentary)", "Illustrated commentary extra"),
    ]
    for tid, idx, dur, fn, st, sea, ep, title, reason in prior_specs:
        await store.add_track(tid, "6d81192f", idx, dur, fn, str(tmp_path / fn))
        await store.update_track(
            tid,
            status=st,
            canonical_show="The Simpsons",
            canonical_season=sea,
            canonical_episode=ep,
            canonical_title=title,
            reasoning=reason,
        )

    # HandBrake/lsdvd scan has NO filenames and sees all 8 titles (including missing Title #4!)
    scanned_titles = [
        {"index": 1, "name": "Title 1", "duration_seconds": 1367, "chapters": 7, "is_play_all": False},
        {"index": 2, "name": "Title 2", "duration_seconds": 1367, "chapters": 7, "is_play_all": False},
        {"index": 3, "name": "Title 3", "duration_seconds": 1368, "chapters": 7, "is_play_all": False},
        {"index": 4, "name": "Title 4", "duration_seconds": 1368, "chapters": 7, "is_play_all": False},
        {"index": 5, "name": "Title 5", "duration_seconds": 1370, "chapters": 7, "is_play_all": False},
        {"index": 7, "name": "Title 7", "duration_seconds": 964, "chapters": 37, "is_play_all": False},
        {"index": 8, "name": "Title 8", "duration_seconds": 514, "chapters": 1, "is_play_all": False},
        {"index": 10, "name": "Title 10", "duration_seconds": 722, "chapters": 2, "is_play_all": False},
    ]
    canonical = [
        {"season": 9, "episode": 21, "title": "Girly Edition"},
        {"season": 9, "episode": 22, "title": "Trash of the Titans"},
        {"season": 9, "episode": 23, "title": "King of the Hill"},
        {"season": 9, "episode": 24, "title": "Lost Our Lisa"},
        {"season": 9, "episode": 25, "title": "Natural Born Kissers"},
    ]

    with patch.object(api_main, "job_store", store), \
         patch.object(api_main.metadata_fetcher, "get_canonical_episodes", new=AsyncMock(return_value=canonical)), \
         patch.object(api_main.settings, "media_dir", tmp_path / "empty_plex"):
        meta = await annotate_titles_with_rip_history(api_main, "SIMPSONS_S9D4", scanned_titles)

    assert meta == {"has_prior_rip": True, "missing_count": 1, "prior_job_id": "6d81192f"}
    assert [scanned_titles[i]["matched_label"] for i in range(3)] == [
        'S09E21 "Girly Edition"',
        'S09E22 "Trash of the Titans"',
        'S09E23 "King of the Hill"',
    ]
    assert scanned_titles[3]["rip_status"] == "missing"
    assert scanned_titles[3]["is_missing"] is True
    assert scanned_titles[3]["likely_episode"] == 'Likely S09E24 "Lost Our Lisa"'

    assert scanned_titles[4]["rip_status"] == "staged"
    assert scanned_titles[4]["is_missing"] is False
    assert scanned_titles[4]["matched_label"] == 'S09E25 "Natural Born Kissers"'

    # All 3 bonus features (including 16m Deleted Scenes) are classified extra_skipped, NOT missing
    for idx in (5, 6, 7):
        assert scanned_titles[idx]["rip_status"] == "extra_skipped"
        assert scanned_titles[idx]["is_missing"] is False
