import tempfile
from pathlib import Path
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from backend.core.job_store import JobStore
from backend.config import AGRMSettings
from backend.api.main import app


@pytest.mark.asyncio
async def test_job_store_allowed_rerip_series():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "agrm.db"
        js = JobStore(db_path)
        await js.init_db()

        # Seed completed job for Star Trek: Deep Space Nine
        job_id = "ds9_job1"
        await js.create_job(job_id, "DS9S5D1", "DVD", "/dev/sr0")
        await js.update_job(job_id, status="completed")
        await js.add_track("ds9_t01", job_id, 0, 2700, "t00.mkv", "/staging/t00.mkv")
        await js.update_track(
            "ds9_t01",
            status="exported",
            canonical_show="Star Trek: Deep Space Nine",
            canonical_season=5,
            canonical_episode=1,
            canonical_title="Apocalypse Rising"
        )

        # Without allowed_rerip_series, get_disc_history finds the previous rip
        hist = await js.get_disc_history("DS9S5D1")
        assert hist is not None
        assert hist["canonical_show"] == "Star Trek: Deep Space Nine"
        assert hist["track_count"] == 1

        # With allowed_rerip_series containing 'Star Trek: Deep Space Nine', it bypasses and returns None
        hist_allowed = await js.get_disc_history("DS9S5D1", allowed_rerip_series=["Star Trek: Deep Space Nine"])
        assert hist_allowed is None

        # Partial / case-insensitive match should also work
        hist_case = await js.get_disc_history("DS9S5D1", allowed_rerip_series=["star trek: deep space nine"])
        assert hist_case is None

        # Unrelated series allowed should not bypass DS9
        hist_other = await js.get_disc_history("DS9S5D1", allowed_rerip_series=["Star Trek: Voyager"])
        assert hist_other is not None


@pytest.mark.asyncio
async def test_get_ripped_series_and_reset():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "agrm.db"
        js = JobStore(db_path)
        await js.init_db()

        # Seed Voyager and DS9
        await js.create_job("voy_1", "VOYAGER_S1_D1", "DVD", "/dev/sr0")
        await js.update_job("voy_1", status="completed")
        await js.add_track("voy_t1", "voy_1", 0, 2700, "t00.mkv", "/staging/t00.mkv")
        await js.update_track(
            "voy_t1",
            status="exported",
            canonical_show="Star Trek: Voyager",
            canonical_season=1,
            canonical_episode=1,
            canonical_title="Caretaker"
        )

        await js.create_job("ds9_1", "DS9S1D1", "DVD", "/dev/sr1")
        await js.update_job("ds9_1", status="completed")
        await js.add_track("ds9_t1", "ds9_1", 0, 2700, "t00.mkv", "/staging/t00.mkv")
        await js.update_track(
            "ds9_t1",
            status="exported",
            canonical_show="Star Trek: Deep Space Nine",
            canonical_season=1,
            canonical_episode=1,
            canonical_title="Emissary"
        )

        series = await js.get_ripped_series(allowed_rerip_series=["Star Trek: Voyager"])
        assert len(series) == 2
        titles = {s["show_title"]: s for s in series}
        assert "Star Trek: Voyager" in titles
        assert titles["Star Trek: Voyager"]["allowed_rerip"] is True
        assert titles["Star Trek: Voyager"]["disc_count"] == 1
        assert "Star Trek: Deep Space Nine" in titles
        assert titles["Star Trek: Deep Space Nine"]["allowed_rerip"] is False

        # Reset history for Voyager
        count = await js.reset_series_history("Star Trek: Voyager")
        assert count > 0

        # After reset, get_disc_history without allowed_rerip_series should also return None because tracks are archived
        hist = await js.get_disc_history("VOYAGER_S1_D1")
        assert hist is None


def test_series_api_endpoints():
    client = TestClient(app)

    # Test GET /api/series/ripped
    res = client.get("/api/series/ripped")
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, list)

    # Test POST /api/series/allow-rerip (enable)
    res_allow = client.post("/api/series/allow-rerip", json={
        "series": ["Star Trek: Deep Space Nine", "Star Trek: Voyager"],
        "allowed": True
    })
    assert res_allow.status_code == 200
    res_data = res_allow.json()
    assert "Star Trek: Deep Space Nine" in res_data["allowed_rerip_series"]
    assert "Star Trek: Voyager" in res_data["allowed_rerip_series"]

    # Verify GET /api/settings includes allowed_rerip_series
    res_settings = client.get("/api/settings")
    assert res_settings.status_code == 200
    assert "Star Trek: Deep Space Nine" in res_settings.json().get("allowed_rerip_series", [])

    # Test POST /api/series/allow-rerip (disable one)
    res_disable = client.post("/api/series/allow-rerip", json={
        "series": ["Star Trek: Voyager"],
        "allowed": False
    })
    assert res_disable.status_code == 200
    assert "Star Trek: Voyager" not in res_disable.json()["allowed_rerip_series"]
    assert "Star Trek: Deep Space Nine" in res_disable.json()["allowed_rerip_series"]

