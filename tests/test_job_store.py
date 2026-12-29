import pytest
import asyncio
from pathlib import Path
from backend.core.job_store import JobStore


@pytest.mark.asyncio
async def test_job_store_lifecycle(tmp_path: Path):
    db_file = tmp_path / "test_agrm.db"
    store = JobStore(db_file)
    await store.init_db()

    # 1. Create a job
    job = await store.create_job(
        job_id="job_001",
        disc_label="RICK_AND_MORTY_S4_D1",
        disc_type="Blu-ray",
        device="/dev/sr0"
    )
    assert job["id"] == "job_001"
    assert job["status"] == "ripping"

    # 2. Add tracks
    await store.add_track(
        track_id="job_001_t01",
        job_id="job_001",
        track_index=0,
        duration_sec=1320,
        raw_filename="title_t00.mkv",
        raw_path=str(tmp_path / "title_t00.mkv")
    )

    # 3. Update track with Gemini identification
    await store.update_track(
        "job_001_t01",
        canonical_show="Rick and Morty",
        canonical_season=4,
        canonical_episode=8,
        canonical_title="The Vat of Acid Episode",
        second_episode=9,
        second_title="Childrick of Mort",
        confidence=0.98,
        reasoning="Visual title card verified at 01:15",
        status="identified"
    )

    # 4. Verify staged tracks retrieval
    staged = await store.get_staged_tracks()
    assert len(staged) == 1
    assert staged[0]["canonical_episode"] == 8
    assert staged[0]["canonical_title"] == "The Vat of Acid Episode"
    assert staged[0]["second_episode"] == 9
    assert staged[0]["second_title"] == "Childrick of Mort"
    assert staged[0]["confidence"] == 0.98

    # 5. Verify stale job cleanup
    cleanup_count = await store.cleanup_stale_jobs()
    assert cleanup_count == 1
    reloaded = await store.get_job("job_001")
    assert reloaded["status"] == "interrupted"


@pytest.mark.asyncio
async def test_get_disc_history(tmp_path: Path):
    db_file = tmp_path / "test_history.db"
    store = JobStore(db_file)
    await store.init_db()

    # Empty history
    hist = await store.get_disc_history("STAR_TREK_S1D1")
    assert hist is None

    # Completed job with tracks
    await store.create_job("job_100", "STAR_TREK_S1D1", "DVD", "/dev/sr0")
    await store.add_track("job_100_t01", "job_100", 0, 2700, "t01.mkv", "/tmp/t01.mkv")
    await store.update_track("job_100_t01", canonical_show="Star Trek", canonical_season=1, canonical_title="Pilot", status="staged")
    await store.update_job("job_100", status="completed")

    hist = await store.get_disc_history("STAR_TREK_S1D1")
    assert hist is not None
    assert hist["job_id"] == "job_100"
    assert hist["track_count"] == 1
    assert hist["canonical_show"] == "Star Trek"
    assert "Pilot" in hist["episodes"]


@pytest.mark.asyncio
async def test_clear_jobs(tmp_path: Path):
    db_file = tmp_path / "test_clear.db"
    store = JobStore(db_file)
    await store.init_db()

    # Create completed job and failed job
    await store.create_job("job_c", "DISC_C", "DVD", "/dev/sr0")
    await store.update_job("job_c", status="completed")
    await store.create_job("job_f", "DISC_F", "DVD", "/dev/sr1")
    await store.update_job("job_f", status="failed")

    jobs_before = await store.get_recent_jobs()
    assert len(jobs_before) == 2

    # Clear jobs
    await store.clear_jobs()
    jobs_after = await store.get_recent_jobs()
    assert len(jobs_after) == 0


@pytest.mark.asyncio
async def test_drive_stats_recording_and_retrieval(tmp_path: Path):
    db_file = tmp_path / "test_drive_stats.db"
    store = JobStore(db_file)
    await store.init_db()

    # Initial stats for empty drive
    stats = await store.get_drive_stats("/dev/sr2", "R60668BC219779")
    assert stats["device_path"] == "/dev/sr2"
    assert stats["serial_number"] == "R60668BC219779"
    assert stats["total_rips"] == 0
    assert stats["successful_rips"] == 0
    assert stats["failed_rips"] == 0
    assert stats["success_rate_pct"] == 0.0

    # Create past job and track to simulate historical data
    await store.create_job("job_hist_1", "ANCIENT_ALIENS_D1", "DVD", "/dev/sr2")
    await store.add_track("hist_t1", "job_hist_1", 0, 2400, "t00.mkv", "/tmp/t00.mkv")
    await store.update_job("job_hist_1", status="completed")

    # Record first new rip result
    await store.record_drive_rip_result(
        device_path="/dev/sr2",
        serial_number="R60668BC219779",
        model="TSSTcorp DVD-ROM TS-H353C",
        success=True,
        job_id="job_hist_1",
        disc_label="ANCIENT_ALIENS_D1",
        disc_type="DVD",
        duration_seconds=950.5,
        max_speed_mult=14.2,
        max_speed_mb=19.6,
        avg_speed_mult=10.0,
        avg_speed_mb=13.8,
        track_count=1
    )

    stats1 = await store.get_drive_stats("/dev/sr2", "R60668BC219779")
    assert stats1["successful_rips"] == 1
    assert stats1["failed_rips"] == 0
    assert stats1["total_rips"] == 1
    assert stats1["success_rate_pct"] == 100.0
    assert stats1["max_speed_mult"] == 14.2
    assert stats1["avg_speed_mult"] == 10.0
    assert stats1["last_ripped_disc"] == "ANCIENT_ALIENS_D1"

    # Record a failed rip
    await store.create_job("job_hist_2", "BAD_DISC", "DVD", "/dev/sr2")
    await store.record_drive_rip_result(
        device_path="/dev/sr2",
        serial_number="R60668BC219779",
        model="TSSTcorp DVD-ROM TS-H353C",
        success=False,
        job_id="job_hist_2",
        disc_label="BAD_DISC",
        disc_type="DVD",
        duration_seconds=120.0,
        max_speed_mult=4.0,
        max_speed_mb=5.5,
        avg_speed_mult=2.0,
        avg_speed_mb=2.7,
        error_message="Read of scrambled sector failed"
    )

    stats2 = await store.get_drive_stats("/dev/sr2", "R60668BC219779")
    assert stats2["successful_rips"] == 1
    assert stats2["failed_rips"] == 1
    assert stats2["total_rips"] == 2
    assert stats2["success_rate_pct"] == 50.0
    assert stats2["max_speed_mult"] == 14.2
    assert stats2["last_error"] == "Read of scrambled sector failed"
    assert len(stats2["recent_jobs"]) == 2


@pytest.mark.asyncio
async def test_drive_stats_isolated_by_serial_number_on_drive_swap(tmp_path: Path):
    """
    Verifies that when drives are swapped in and out of the same bay (/dev/sr7),
    each drive's statistics and recent jobs are strictly partitioned by serial number,
    preventing one drive's failed rips from polluting a newly installed drive.
    """
    db_file = tmp_path / "test_swap_stats.db"
    store = JobStore(db_file)
    await store.init_db()

    # Old drive (BH16NS40, SN: K9QF6NA5713) was in /dev/sr7
    # It rips and fails BAD_DISC
    await store.create_job("job_old_1", "BAD_DISC", "DVD", "/dev/sr7", serial_number="K9QF6NA5713")
    await store.record_drive_rip_result(
        device_path="/dev/sr7",
        serial_number="K9QF6NA5713",
        model="HL-DT-ST BD-RE BH16NS40",
        success=False,
        job_id="job_old_1",
        disc_label="BAD_DISC",
        disc_type="DVD",
        duration_seconds=300.0,
        error_message="Disc read error"
    )

    old_stats = await store.get_drive_stats("/dev/sr7", "K9QF6NA5713")
    assert old_stats["total_rips"] == 1
    assert old_stats["failed_rips"] == 1
    assert old_stats["successful_rips"] == 0
    assert len(old_stats["recent_jobs"]) == 1
    assert old_stats["recent_jobs"][0]["id"] == "job_old_1"

    # User replaces drive in /dev/sr7 with new drive (WH16NS60, SN: SIK99G8JI095)
    # Old drive is moved to /dev/sr6.
    # New drive does a successful rip of GOOD_DISC on /dev/sr7
    await store.create_job("job_new_1", "GOOD_DISC", "DVD", "/dev/sr7", serial_number="SIK99G8JI095")
    await store.record_drive_rip_result(
        device_path="/dev/sr7",
        serial_number="SIK99G8JI095",
        model="HL-DT-ST BD-RE WH16NS60",
        success=True,
        job_id="job_new_1",
        disc_label="GOOD_DISC",
        disc_type="DVD",
        duration_seconds=1200.0,
        max_speed_mult=6.0,
        avg_speed_mult=4.0,
        track_count=2
    )

    # Check new drive stats on /dev/sr7:
    # Must NOT have old drive's failure! Must have 1 rip, 1 success, 100% success rate!
    new_stats = await store.get_drive_stats("/dev/sr7", "SIK99G8JI095")
    assert new_stats["total_rips"] == 1
    assert new_stats["successful_rips"] == 1
    assert new_stats["failed_rips"] == 0
    assert new_stats["success_rate_pct"] == 100.0
    assert new_stats["last_ripped_disc"] == "GOOD_DISC"
    assert new_stats["last_error"] is None
    assert len(new_stats["recent_jobs"]) == 1
    assert new_stats["recent_jobs"][0]["id"] == "job_new_1"

    # Check old drive stats (now queried on /dev/sr6):
    old_moved_stats = await store.get_drive_stats("/dev/sr6", "K9QF6NA5713")
    assert old_moved_stats["total_rips"] == 1
    assert old_moved_stats["successful_rips"] == 0
    assert old_moved_stats["failed_rips"] == 1
    assert old_moved_stats["model"] == "HL-DT-ST BD-RE BH16NS40"
    assert len(old_moved_stats["recent_jobs"]) == 1
    assert old_moved_stats["recent_jobs"][0]["id"] == "job_old_1"


@pytest.mark.asyncio
async def test_get_staged_tracks_includes_job_profile_metadata(tmp_path: Path):
    db_file = tmp_path / "test_staged_profile.db"
    store = JobStore(db_file)
    await store.init_db()

    await store.create_job("job_moana", "MOANA", "BD", "/dev/sr5", active_profile="bluray_animation")
    await store.add_track(
        track_id="job_moana_t01",
        job_id="job_moana",
        track_index=0,
        duration_sec=6420,
        raw_filename="Moana_t00.mkv",
        raw_path="/tmp/moana.mkv",
    )
    await store.update_track("job_moana_t01", status="staged")

    await store.create_job("job_noprof", "MYSTERY", "DVD", "/dev/sr0")
    await store.add_track(
        track_id="job_noprof_t01",
        job_id="job_noprof",
        track_index=0,
        duration_sec=1320,
        raw_filename="title_t00.mkv",
        raw_path="/tmp/m.mkv",
    )
    await store.update_track("job_noprof_t01", status="staged")

    staged = {t["id"]: t for t in await store.get_staged_tracks()}
    moana = staged["job_moana_t01"]
    assert moana["active_profile"] == "bluray_animation"
    assert moana["profile_name"] == "Blu-ray: Animation & CGI (10-bit NVENC)"
    assert moana["encoder_type"] == "nvenc"

    noprof = staged["job_noprof_t01"]
    assert noprof["active_profile"] is None
    assert noprof["profile_name"] is None
    assert noprof["encoder_type"] is None

