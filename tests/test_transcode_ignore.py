import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend.api import main as api_main
from backend.api.main import app
from backend.core.job_store import JobStore
from backend.services.pipeline import process_ripped_tracks


def _setup_raw_files(staging_dir: Path, job_id: str, disc_label: str, count: int) -> Path:
    raw_dir = staging_dir / "raw" / f"{job_id}_{disc_label}"
    raw_dir.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        f = raw_dir / f"{disc_label}_t{i:02d}.mkv"
        f.write_bytes(b"raw_video_data" * 100)
    return raw_dir


@pytest.mark.asyncio
async def test_ignore_queued_track_skips_transcode_and_completes_job(tmp_path: Path):
    test_store = JobStore(tmp_path / "test_q.db")
    await test_store.init_db()
    job_id = "job_ig_q1"
    disc_label = "FINAL_SPACE_TEST"
    staging_dir = tmp_path / "staging"
    raw_dir = _setup_raw_files(staging_dir, job_id, disc_label, 3)
    durations = {
        f"{disc_label}_t00.mkv": 600,
        f"{disc_label}_t01.mkv": 6600,
        f"{disc_label}_t02.mkv": 600,
    }

    await test_store.create_job(job_id, disc_label, "BD", "/dev/sr7")

    sem = asyncio.Semaphore(1)
    t0_started = asyncio.Event()
    t0_release = asyncio.Event()
    transcoded_names: list[str] = []

    async def fake_transcode_track(
        input_file: Path,
        output_file: Path,
        preset: str = "",
        progress_callback=None,
        on_start=None,
        **kwargs,
    ) -> Path:
        if not input_file.name.endswith("_t00.mkv"):
            await t0_started.wait()
        async with sem:
            if on_start:
                await on_start({"remote": False})
            transcoded_names.append(input_file.name)
            if input_file.name.endswith("_t00.mkv"):
                if progress_callback:
                    progress_callback(50.0, 120.0, 5)
                t0_started.set()
                await t0_release.wait()
            if progress_callback:
                progress_callback(100.0, 120.0, 0)
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_bytes(b"encoded_video")
            return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock()

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(side_effect=lambda p: durations.get(p.name, 600))
    fake_analyzer.probe = AsyncMock(
        return_value={"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}]}
    )
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Final Space Test", 1, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value={"year": 2018})
    fake_fetcher.is_show_animated = AsyncMock(return_value=True)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    with (
        patch.object(api_main, "job_store", test_store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "skip_play_all_tracks", False),
        patch.object(api_main.settings, "exclude_extras", False),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(1920, 1080)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        pipeline_task = asyncio.create_task(
            process_ripped_tracks(job_id, disc_label, "BD", raw_dir, "/dev/sr7")
        )
        await asyncio.wait_for(t0_started.wait(), timeout=3.0)

        assert job_id in api_main.active_transcode_controllers
        res = await api_main.active_transcode_controllers[job_id]["ignore_track"](
            f"{job_id}_t02", reason="Manual Play-All skip"
        )

        assert res["status"] == "ignored"
        assert not (raw_dir / f"{disc_label}_t01.mkv").exists()

        db_track = await test_store.get_track(f"{job_id}_t02")
        assert db_track is not None
        assert db_track["status"] == "ignored"
        assert "Play-All" in (db_track.get("reasoning") or "")

        cached = api_main.active_job_progress_cache.get(job_id)
        assert cached is not None
        assert cached["tracks_ignored"] == [False, True, False]
        assert cached["tracks_id"] == [f"{job_id}_t01", f"{job_id}_t02", f"{job_id}_t03"]

        t0_release.set()
        await asyncio.wait_for(pipeline_task, timeout=5.0)

        assert sorted(transcoded_names) == [f"{disc_label}_t00.mkv", f"{disc_label}_t02.mkv"]
        assert f"{disc_label}_t01.mkv" not in transcoded_names
        final_job = await test_store.get_job(job_id)
        assert final_job["status"] == "completed"


@pytest.mark.asyncio
async def test_ignore_actively_encoding_track_cancels_encode_and_completes(tmp_path: Path):
    test_store = JobStore(tmp_path / "test_a.db")
    await test_store.init_db()
    job_id = "job_ig_a1"
    disc_label = "ACTIVE_CANCEL_TEST"
    staging_dir = tmp_path / "staging"
    raw_dir = _setup_raw_files(staging_dir, job_id, disc_label, 2)
    await test_store.create_job(job_id, disc_label, "DVD", "/dev/sr0")

    sem = asyncio.Semaphore(1)
    t0_started = asyncio.Event()
    t0_cancel_event = asyncio.Event()
    cancelled_paths: list[str] = []

    async def fake_cancel(input_file=None):
        if input_file:
            cancelled_paths.append(str(input_file))
            if Path(input_file).name.endswith("_t00.mkv"):
                t0_cancel_event.set()

    async def fake_transcode_track(
        input_file: Path,
        output_file: Path,
        preset: str = "",
        progress_callback=None,
        on_start=None,
        **kwargs,
    ) -> Path:
        async with sem:
            if on_start:
                await on_start({"remote": False})
            if input_file.name.endswith("_t00.mkv"):
                if progress_callback:
                    progress_callback(18.0, 28.0, 200)
                t0_started.set()
                await t0_cancel_event.wait()
                raise RuntimeError("HandBrake cancelled by test")
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_bytes(b"encoded_t01")
            return output_file

    fake_transcoder = MagicMock()
    fake_transcoder.transcode_track = fake_transcode_track
    fake_transcoder.cancel = AsyncMock(side_effect=fake_cancel)

    fake_analyzer = MagicMock()
    fake_analyzer.get_duration = AsyncMock(return_value=1400)
    fake_analyzer.probe = AsyncMock(
        return_value={"streams": [{"codec_type": "video", "codec_name": "mpeg2video", "width": 720, "height": 480}]}
    )
    fake_analyzer.extract_thumbnail = AsyncMock(return_value=None)

    fake_fetcher = MagicMock()
    fake_fetcher.clean_disc_title.return_value = ("Active Cancel Test", 1, 1)
    fake_fetcher.get_canonical_episodes = AsyncMock(return_value=[])
    fake_fetcher.search_show = AsyncMock(return_value=None)
    fake_fetcher.is_show_animated = AsyncMock(return_value=False)
    fake_fetcher.map_disc_tracks_deterministically.return_value = []
    fake_fetcher.boxset_registry = None

    with (
        patch.object(api_main, "job_store", test_store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.settings, "transcode_enabled", True),
        patch.object(api_main.settings, "review_mode", True),
        patch.object(api_main.settings, "skip_play_all_tracks", False),
        patch.object(api_main.settings, "exclude_extras", False),
        patch.object(api_main, "transcoder", fake_transcoder),
        patch.object(api_main, "media_analyzer", fake_analyzer),
        patch.object(api_main, "metadata_fetcher", fake_fetcher),
        patch.object(api_main, "_probe_video_size", return_value=(720, 480)),
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        pipeline_task = asyncio.create_task(
            process_ripped_tracks(job_id, disc_label, "DVD", raw_dir, "/dev/sr0")
        )
        await asyncio.wait_for(t0_started.wait(), timeout=3.0)

        res = await api_main.active_transcode_controllers[job_id]["ignore_track"](
            f"{job_id}_t01", reason="Stop active marathon encode"
        )
        assert res["status"] == "ignored"
        assert any(p.endswith("_t00.mkv") for p in cancelled_paths)

        await asyncio.wait_for(pipeline_task, timeout=5.0)

        t1_row = await test_store.get_track(f"{job_id}_t01")
        t2_row = await test_store.get_track(f"{job_id}_t02")
        assert t1_row["status"] == "ignored"
        assert t2_row["status"] == "staged"
        final_job = await test_store.get_job(job_id)
        assert final_job["status"] == "completed"


@pytest.mark.asyncio
async def test_api_transcoding_ignore_endpoint_fallback_and_guards(tmp_path: Path):
    test_store = JobStore(tmp_path / "test_api.db")
    await test_store.init_db()
    job_id = "job_ig_api"
    staging_dir = tmp_path / "staging"
    raw_file = staging_dir / "raw" / f"{job_id}_DISC" / "DISC_t00.mkv"
    partial_file = staging_dir / "transcoded" / f"{job_id}_DISC_t00_h265.mkv.part"
    raw_file.parent.mkdir(parents=True, exist_ok=True)
    partial_file.parent.mkdir(parents=True, exist_ok=True)
    raw_file.write_bytes(b"raw")
    partial_file.write_bytes(b"partial")

    ripped_track_id = f"{job_id}_t01"
    exported_track_id = f"{job_id}_t02"

    await test_store.create_job(job_id, "DISC", "DVD", "/dev/sr0")
    await test_store.add_track(ripped_track_id, job_id, 0, 5400, "DISC_t00.mkv", str(raw_file))
    await test_store.add_track(exported_track_id, job_id, 1, 1400, "DISC_t01.mkv", str(raw_file))
    await test_store.update_track(exported_track_id, status="exported")

    with (
        patch.object(api_main, "job_store", test_store),
        patch.object(api_main.settings, "staging_dir", staging_dir),
        patch.object(api_main.transcoder, "cancel", new=AsyncMock()) as cancel_mock,
        patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        patch.object(api_main, "emit_log", new=AsyncMock()),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as async_client:
            missing_res = await async_client.post(
                "/api/transcoding/ignore", json={"track_id": "nonexistent_track"}
            )
            assert missing_res.status_code == 404

            exported_res = await async_client.post(
                "/api/transcoding/ignore", json={"track_id": exported_track_id}
            )
            assert exported_res.status_code == 409

            ok_res = await async_client.post(
                "/api/transcoding/ignore",
                json={"track_id": ripped_track_id, "reason": "Suspected Play-All"},
            )
            assert ok_res.status_code == 200
            assert ok_res.json()["status"] == "ignored"
            cancel_mock.assert_awaited_once()

            assert not raw_file.exists()
            assert not partial_file.exists()
            row = await test_store.get_track(ripped_track_id)
            assert row["status"] == "ignored"
            assert row["reasoning"] == "Suspected Play-All"

            dup_res = await async_client.post(
                "/api/transcoding/ignore", json={"track_id": ripped_track_id}
            )
            assert dup_res.status_code == 200
            assert dup_res.json()["status"] == "already_ignored"
