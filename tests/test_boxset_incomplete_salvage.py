from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend.api import main as api_main


@pytest.mark.asyncio
async def test_validate_or_salvage_triggers_handbrake_when_boxset_short(tmp_path):
    f1 = tmp_path / "B1_t00.mkv"
    f2 = tmp_path / "B2_t01.mkv"
    s1 = tmp_path / "salvaged_t02.mkv"
    s2 = tmp_path / "salvaged_t03.mkv"
    for p in (f1, f2, s1, s2):
        p.write_bytes(b"x" * 1024)

    salvaged_filenames: set[str] = set()
    fake_profile = SimpleNamespace(name="DVD Animation", preset="HQ", quality=20)
    logs: list[tuple[str, str]] = []

    async def fake_emit(msg: str, level: str = "info"):
        logs.append((msg, level))

    async def fake_resolve():
        return fake_profile, "Invader Zim"

    fake_registry = SimpleNamespace(
        get_chapter_splits=lambda *a, **kw: None,
        match_disc=lambda *a, **kw: (
            {
                "seasons": {
                    "2": {
                        "4": [
                            {"episode": 15, "is_extra": False},
                            {"episode": 16, "is_extra": False},
                            {"episode": 17, "is_extra": False},
                            {"episode": 18, "is_extra": False},
                        ]
                    }
                }
            },
            2,
            4,
        ),
    )

    with patch.object(api_main, "metadata_fetcher", SimpleNamespace(boxset_registry=fake_registry)):
        with patch.object(api_main, "_probe_duration_seconds", AsyncMock(return_value=1350)):
            with patch.object(api_main.transcoder, "salvage_failed_dvd_titles", AsyncMock(return_value=[s1, s2])) as mock_salvage:
                res = await api_main._validate_or_salvage_boxset_rip(
                    dev="/dev/sr4",
                    disc_label="Zim Vol 02 Disc 04",
                    disc_type="DVD",
                    raw_output_dir=tmp_path,
                    ripped_files=[f1, f2],
                    salvaged_filenames=salvaged_filenames,
                    resolve_profile_fn=fake_resolve,
                    progress_callback=lambda *a: None,
                    emit_log_fn=fake_emit,
                    is_drive_ejected_fn=lambda _: False,
                )

    assert len(res) == 4
    assert salvaged_filenames == {"salvaged_t02.mkv", "salvaged_t03.mkv"}
    mock_salvage.assert_awaited_once()
    assert any("HandBrake salvaged 2 missing episode(s)" in m for m, _ in logs)


@pytest.mark.asyncio
async def test_validate_or_salvage_accepts_unconfigured_marathon_track(tmp_path):
    f1 = tmp_path / "B1_t00.mkv"
    f1.write_bytes(b"m" * 1024)
    salvaged_filenames: set[str] = set()
    fake_profile = SimpleNamespace(name="DVD Animation", preset="HQ", quality=20)

    async def fake_resolve():
        return fake_profile, "Invader Zim"

    fake_registry = SimpleNamespace(
        get_chapter_splits=lambda *a, **kw: None,
        match_disc=lambda *a, **kw: (
            {"seasons": {"1": {"2": [{"episode": i} for i in range(6, 10)]}}},
            1,
            2,
        ),
    )

    with patch.object(api_main, "metadata_fetcher", SimpleNamespace(boxset_registry=fake_registry)):
        with patch.object(api_main, "_probe_duration_seconds", AsyncMock(return_value=5833)):
            with patch.object(api_main.transcoder, "salvage_failed_dvd_titles", AsyncMock()) as mock_salvage:
                res = await api_main._validate_or_salvage_boxset_rip(
                    dev="/dev/sr3",
                    disc_label="Zim Vol 01 Disc 02",
                    disc_type="DVD",
                    raw_output_dir=tmp_path,
                    ripped_files=[f1],
                    salvaged_filenames=salvaged_filenames,
                    resolve_profile_fn=fake_resolve,
                    progress_callback=lambda *a: None,
                    emit_log_fn=AsyncMock(),
                    is_drive_ejected_fn=lambda _: False,
                )

    assert res == [f1]
    mock_salvage.assert_not_called()
    # Verify real invader_zim.json now returns chapter splits for Disc 2 and Disc 4 too
    from backend.intelligence.boxset_registry import BoxSetRegistry
    reg = BoxSetRegistry()
    s1d2 = reg.get_chapter_splits("Zim Vol 01 Disc 02", "Zim Vol 01 Disc 02")
    s2d4 = reg.get_chapter_splits("Zim Vol 02 Disc 04", "Zim Vol 02 Disc 04")
    assert s1d2 is not None and len(s1d2) == 4
    assert s2d4 is not None and len(s2d4) == 4
