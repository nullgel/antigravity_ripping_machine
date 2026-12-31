import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.core.job_store import JobStore
from backend.core.salvage_ripper import cluster_read_error_spots
from backend.intelligence.media_analyzer import (
    analyze_video_pts_gaps,
    format_timestamp_mmss,
    merge_playback_anomalies,
)


def test_format_timestamp_mmss():
    assert format_timestamp_mmss(0) == "0:00"
    assert format_timestamp_mmss(65.8) == "1:05"
    assert format_timestamp_mmss(1198.07) == "19:58"
    assert format_timestamp_mmss(3661) == "1:01:01"


def test_analyze_video_pts_gaps_clean_and_s18e22_cluster():
    dt = 1001.0 / 24000.0
    clean_pts = [i * dt for i in range(500)]
    assert analyze_video_pts_gaps(clean_pts) == []

    # Simulate B-frame unsorted PTS with S18E22-like drop cluster around 1198s
    pts = [1197.0 + i * dt for i in range(25)]
    base = 1198.07
    pts.extend([
        base,
        base + 0.63,
        base + 0.63 + 0.43,
        base + 0.63 + 0.43 + 0.64,
        base + 0.63 + 0.43 + 0.64 + 0.17,
        base + 0.63 + 0.43 + 0.64 + 0.17 + 0.13,
    ])
    tail_start = pts[-1]
    pts.extend([tail_start + (i + 1) * dt for i in range(25)])
    # Swap two entries to verify sorting handles B-frame PTS ordering
    pts[3], pts[4] = pts[4], pts[3]

    spots = analyze_video_pts_gaps(pts)
    assert len(spots) == 1
    spot = spots[0]
    assert spot["timestamp_label"] == "19:58"
    assert spot["seek_sec"] == 1194
    assert spot["count"] == 5
    assert spot["source"] == "pts_gap"
    assert abs(spot["duration_dropped_sec"] - (2.0 - 5 * dt)) < 0.05


def test_cluster_read_error_spots_and_cap():
    spots = cluster_read_error_spots([25.0, 25.5, 26.0, 90.0, 90.2], duration_sec=1000.0)
    assert len(spots) == 2
    assert spots[0]["timestamp_sec"] == 250.0
    assert spots[0]["seek_sec"] == 246
    assert spots[0]["count"] == 3
    assert spots[1]["timestamp_sec"] == 900.0
    assert spots[1]["count"] == 2

    # Cap at max_spots keeping highest counts re-sorted chronologically
    many_pcts = []
    for idx in range(20):
        # Clusters spaced 50s apart on a 1000s track -> 5% apart
        reps = 5 if idx in (1, 15) else 1
        many_pcts.extend([idx * 5.0] * reps)
    capped = cluster_read_error_spots(many_pcts, duration_sec=1000.0, max_spots=3)
    assert len(capped) == 3
    assert capped[0]["timestamp_sec"] <= capped[1]["timestamp_sec"] <= capped[2]["timestamp_sec"]
    assert any(s["count"] == 5 and s["timestamp_sec"] == 50.0 for s in capped)
    assert any(s["count"] == 5 and s["timestamp_sec"] == 750.0 for s in capped)


def test_merge_playback_anomalies():
    pts_spots = [
        {
            "timestamp_sec": 1198.1,
            "end_sec": 1208.5,
            "seek_sec": 1194,
            "timestamp_label": "19:58",
            "duration_dropped_sec": 1.8,
            "count": 5,
            "source": "pts_gap",
            "detail": "5 frame drops (~1.8s lost)",
        }
    ]
    read_spots = [
        {
            "timestamp_sec": 320.0,
            "end_sec": 330.0,
            "seek_sec": 316,
            "count": 4,
            "source": "read_error",
            "detail": "4 disc read errors during salvage",
        },
        {
            "timestamp_sec": 1202.0,
            "end_sec": 1210.0,
            "seek_sec": 1198,
            "count": 12,
            "source": "read_error",
            "detail": "12 disc read errors during salvage",
        },
    ]

    merged = merge_playback_anomalies(pts_spots, read_spots)
    assert len(merged) == 2
    assert merged[0]["timestamp_label"] == "5:20"
    assert merged[0]["source"] == "read_error"
    assert merged[1]["timestamp_label"] == "19:58"
    assert merged[1]["source"] == "pts_gap+read_error"
    assert merged[1]["read_error_count"] == 12
    assert "5 frame drops" in merged[1]["detail"]
    assert "12 disc read errors" in merged[1]["detail"]


@pytest.mark.asyncio
async def test_media_info_auto_scans_salvaged_and_on_demand_for_normal(tmp_path: Path, monkeypatch):
    staging = tmp_path / "staging"
    tx_dir = staging / "transcoded"
    tx_dir.mkdir(parents=True)
    salvaged_mkv = tx_dir / "j1_salvaged_t04_h265.mkv"
    salvaged_mkv.write_bytes(b"salvaged-bytes")
    normal_mkv = tx_dir / "j2_title_t00_h265.mkv"
    normal_mkv.write_bytes(b"normal-bytes")

    store = JobStore(tmp_path / "agrm.db")
    await store.init_db()
    await store.create_job("j1", "SIMPSONS_SEASON_18_D4", "DVD", "/dev/sr4")
    await store.add_track("j1_t05", "j1", 4, 1305, "salvaged_t04.mkv", "", is_salvaged=True)
    await store.update_track(
        "j1_t05",
        transcode_path=str(salvaged_mkv),
        status="staged",
        salvage_issues_json=json.dumps([
            {
                "timestamp_sec": 1200.0,
                "end_sec": 1205.0,
                "seek_sec": 1196,
                "count": 8,
                "source": "read_error",
                "detail": "8 disc read errors during salvage",
            }
        ]),
    )
    await store.create_job("j2", "NORMAL_DISC", "DVD", "/dev/sr0")
    await store.add_track("j2_t01", "j2", 0, 1300, "title_t00.mkv", "", is_salvaged=False)
    await store.update_track("j2_t01", transcode_path=str(normal_mkv), status="staged")

    fake_detect = AsyncMock(return_value=[
        {
            "timestamp_sec": 1198.1,
            "end_sec": 1208.5,
            "seek_sec": 1194,
            "timestamp_label": "19:58",
            "duration_dropped_sec": 1.8,
            "count": 5,
            "source": "pts_gap",
            "detail": "5 frame drops (~1.8s lost)",
        }
    ])

    monkeypatch.setattr(api_main.settings, "staging_dir", staging)
    monkeypatch.setattr(api_main, "job_store", store)

    client = TestClient(api_main.app)
    with (
        patch.object(api_main.media_analyzer, "detect_playback_anomalies", fake_detect),
        patch("backend.core.chapter_splitter.extract_chapters", new=AsyncMock(return_value=[])),
        patch("backend.api.routers.staging._get_cached_stream_meta", new=AsyncMock(return_value={})),
    ):
        # Salvaged track auto-scans and merges stored salvage_issues_json
        res_salv = client.get("/api/staging/j1_t05/media-info")
        assert res_salv.status_code == 200
        body_salv = res_salv.json()
        assert body_salv["is_salvaged"] is True
        assert body_salv["anomalies_scanned"] is True
        assert len(body_salv["playback_anomalies"]) == 1
        assert body_salv["playback_anomalies"][0]["source"] == "pts_gap+read_error"
        assert fake_detect.await_count == 1

        # Normal track does NOT scan by default
        res_norm = client.get("/api/staging/j2_t01/media-info")
        assert res_norm.status_code == 200
        body_norm = res_norm.json()
        assert body_norm["is_salvaged"] is False
        assert body_norm["anomalies_scanned"] is False
        assert body_norm["playback_anomalies"] == []
        assert fake_detect.await_count == 1

        # Normal track scans when scan_anomalies=true
        res_scan = client.get("/api/staging/j2_t01/media-info?scan_anomalies=true")
        assert res_scan.status_code == 200
        body_scan = res_scan.json()
        assert body_scan["anomalies_scanned"] is True
        assert len(body_scan["playback_anomalies"]) == 1
        assert fake_detect.await_count == 2


@pytest.mark.asyncio
async def test_staging_queue_enriches_anomalies_and_frames_checked_endpoint(tmp_path: Path, monkeypatch):
    from backend.api.routers import staging as staging_router

    staging = tmp_path / "staging"
    tx_dir = staging / "transcoded"
    tx_dir.mkdir(parents=True)
    salvaged_mkv = tx_dir / "jf1_salvaged_t04_h265.mkv"
    salvaged_mkv.write_bytes(b"salvaged-bytes-fc")
    clean_mkv = tx_dir / "jf2_title_t00_h265.mkv"
    clean_mkv.write_bytes(b"clean-bytes-fc")

    store = JobStore(tmp_path / "agrm_fc.db")
    await store.init_db()
    await store.create_job("jf1", "SIMPSONS_SEASON_18_D4", "DVD", "/dev/sr4")
    await store.add_track("jf1_t05", "jf1", 4, 1305, "salvaged_t04.mkv", "", is_salvaged=True)
    await store.update_track("jf1_t05", transcode_path=str(salvaged_mkv), status="staged")

    await store.create_job("jf2", "NORMAL_DISC", "DVD", "/dev/sr0")
    await store.add_track("jf2_t01", "jf2", 0, 1300, "title_t00.mkv", "", is_salvaged=False)
    await store.update_track("jf2_t01", transcode_path=str(clean_mkv), status="staged")

    staging_router._PLAYBACK_ANOMALY_CACHE.clear()
    fake_detect = AsyncMock(return_value=[
        {
            "timestamp_sec": 1198.1,
            "end_sec": 1208.5,
            "seek_sec": 1194,
            "timestamp_label": "19:58",
            "duration_dropped_sec": 1.8,
            "count": 5,
            "source": "pts_gap",
            "detail": "5 frame drops (~1.8s lost)",
        }
    ])
    fake_broadcast = AsyncMock()

    monkeypatch.setattr(api_main.settings, "staging_dir", staging)
    monkeypatch.setattr(api_main, "job_store", store)

    client = TestClient(api_main.app)
    with (
        patch.object(api_main.media_analyzer, "detect_playback_anomalies", fake_detect),
        patch.object(api_main, "broadcast_ws", fake_broadcast),
        patch("backend.core.chapter_splitter.extract_chapters", new=AsyncMock(return_value=[])),
        patch("backend.api.routers.staging._get_cached_stream_meta", new=AsyncMock(return_value={})),
    ):
        # 1. GET /api/staging auto-scans salvaged track and skips normal track
        items = {t["id"]: t for t in client.get("/api/staging").json()}
        assert items["jf1_t05"]["anomalies_scanned"] is True
        assert items["jf1_t05"]["playback_anomalies_count"] == 1
        assert items["jf1_t05"]["first_anomaly_seek_sec"] == 1194
        assert "19:58" in items["jf1_t05"]["playback_anomalies_summary"]
        assert items["jf1_t05"]["frames_checked"] is False

        assert items["jf2_t01"]["anomalies_scanned"] is False
        assert items["jf2_t01"]["playback_anomalies_count"] == 0
        assert fake_detect.await_count == 1

        # 2. Mark frames checked -> persists and broadcasts staging_update
        res_check = client.post("/api/staging/jf1_t05/frames-checked", json={"checked": True})
        assert res_check.status_code == 200
        assert res_check.json()["frames_checked"] is True
        assert fake_broadcast.await_count == 1
        assert fake_broadcast.await_args.args[0] == "staging_update"

        # 3. Persists in both /api/staging (using cache -> no extra ffprobe call) and /media-info
        items_after = {t["id"]: t for t in client.get("/api/staging").json()}
        assert items_after["jf1_t05"]["frames_checked"] is True
        mi = client.get("/api/staging/jf1_t05/media-info").json()
        assert mi["frames_checked"] is True
        assert fake_detect.await_count == 1

        # 4. Toggle back to unchecked
        res_uncheck = client.post("/api/staging/jf1_t05/frames-checked", json={"checked": False})
        assert res_uncheck.status_code == 200
        assert res_uncheck.json()["frames_checked"] is False
        assert (await store.get_track("jf1_t05"))["frames_checked"] == 0

        # 5. Missing track returns 404
        assert client.post("/api/staging/does_not_exist/frames-checked", json={"checked": True}).status_code == 404
