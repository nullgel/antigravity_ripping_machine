import pytest

from backend.api.main import (
    compute_track_transcode_weight,
    compute_weighted_overall_progress,
)
from backend.api.schemas import JobResponse


def test_compute_track_transcode_weight_dvd_duration_ratio():
    short_ep = compute_track_transcode_weight(1440, width=720, height=480, disc_type="DVD")
    double_ep = compute_track_transcode_weight(2880, width=720, height=480, disc_type="DVD")
    assert double_ep == pytest.approx(short_ep * 2.0, rel=1e-3)


def test_compute_track_transcode_weight_mixed_bluray_resolutions():
    # Equal 20-minute tracks: 1080p vs 480i SD extra -> 6x pixel ratio
    w_1080p = compute_track_transcode_weight(1200, width=1920, height=1080, disc_type="BD")
    w_480i = compute_track_transcode_weight(1200, width=720, height=480, disc_type="BD")
    assert w_1080p == pytest.approx(w_480i * 6.0, rel=1e-3)


def test_compute_track_transcode_weight_disc_type_fallback():
    w_dvd = compute_track_transcode_weight(1200, width=0, height=0, disc_type="DVD")
    w_bd = compute_track_transcode_weight(1200, width=0, height=0, disc_type="BD")
    w_4k = compute_track_transcode_weight(1200, width=0, height=0, disc_type="4K")
    assert w_bd == pytest.approx(1200.0, rel=1e-3)
    assert w_dvd == pytest.approx(1200.0 / 6.0, rel=1e-3)
    assert w_4k == pytest.approx(1200.0 * 4.0, rel=1e-3)


def test_compute_weighted_overall_progress_two_extras_and_feature():
    # Two 5m (300s) extras done + one 2h (7200s) main feature at 0% -> 600 / 7800 = 7.69%
    weights = [
        compute_track_transcode_weight(300, 1920, 1080, "BD"),
        compute_track_transcode_weight(300, 1920, 1080, "BD"),
        compute_track_transcode_weight(7200, 1920, 1080, "BD"),
    ]
    progresses = {0: 100.0, 1: 100.0, 2: 0.0}
    pct = compute_weighted_overall_progress(progresses, weights)
    assert pct == pytest.approx(7.6923, abs=0.05)


def test_compute_weighted_overall_progress_excludes_skipped_playall():
    # Skipped 2h Play-All at 100% must not inflate progress when real 24m episode is 0%
    weights = [
        compute_track_transcode_weight(7200, 720, 480, "DVD"),
        compute_track_transcode_weight(1440, 720, 480, "DVD"),
    ]
    progresses = {0: 100.0, 1: 0.0}
    pct = compute_weighted_overall_progress(progresses, weights, skipped_indices={0})
    assert pct == pytest.approx(0.0)

    # All tracks skipped -> 100%
    all_skipped = compute_weighted_overall_progress({0: 100.0}, [weights[0]], skipped_indices={0})
    assert all_skipped == pytest.approx(100.0)


def test_job_response_accepts_per_track_weight_metadata():
    resp = JobResponse(
        id="job123",
        optical_device="/dev/sr0",
        status="transcoding",
        progress=12.5,
        tracks_progress=[100.0, 0.0],
        tracks_eta=[0, 180],
        tracks_duration=[300, 1440],
        tracks_weight=[50.0, 1440.0],
        tracks_resolution=["720x480", "1920x1080"],
        tracks_size_bytes=[150_000_000, 3_500_000_000],
    )
    assert resp.tracks_duration == [300, 1440]
    assert resp.tracks_weight == [50.0, 1440.0]
    assert resp.tracks_resolution == ["720x480", "1920x1080"]
    assert resp.tracks_size_bytes == [150_000_000, 3_500_000_000]
