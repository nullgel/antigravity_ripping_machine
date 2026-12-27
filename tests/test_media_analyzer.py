import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.intelligence.media_analyzer import MediaAnalyzer


@pytest.mark.asyncio
async def test_extract_title_card_frames_episode_wide_sampling(tmp_path):
    ma = MediaAnalyzer()
    seen_ss = []

    async def _fake_exec(*cmd, **kwargs):
        if "-ss" in cmd:
            seen_ss.append(int(cmd[cmd.index("-ss") + 1]))
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    vid = tmp_path / "sample.mkv"
    vid.write_bytes(b"0")

    with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        with patch.object(ma, "get_duration", new=AsyncMock(return_value=1750)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out_half_hr")
            assert seen_ss == [90, 240, 540, 900, 1260]

        with patch.object(ma, "get_duration", new=AsyncMock(return_value=2600)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out_drama")
            assert seen_ss == [90, 300, 720, 1320, 1920]

        with patch.object(ma, "get_duration", new=AsyncMock(return_value=660)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out_short")
            assert seen_ss == [8, 20, 42, 60, 150, 320]


@pytest.mark.asyncio
async def test_extract_subtitles_sample_text_prefers_english_and_samples_mid_episode(tmp_path):
    ma = MediaAnalyzer()
    vid = tmp_path / "ep.mkv"
    vid.write_bytes(b"0")

    probe_data = {
        "format": {"duration": "1740.0"},
        "streams": [
            {"index": 2, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "spa"}},
            {"index": 3, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}},
        ],
    }

    ffmpeg_calls = []

    async def _fake_exec(*cmd, **kwargs):
        ss = cmd[cmd.index("-ss") + 1]
        mp = cmd[cmd.index("-map") + 1]
        ffmpeg_calls.append((ss, mp))
        proc = MagicMock()
        proc.returncode = 0
        if ss == "60":
            out = b"1\n00:01:02,000 --> 00:01:04,000\nEarly line after recap\n"
        else:
            out = b"1\n00:13:05,000 --> 00:13:07,000\nMid episode line\n"
        proc.communicate = AsyncMock(return_value=(out, b""))
        return proc

    with patch.object(ma, "probe", new=AsyncMock(return_value=probe_data)), \
         patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        text = await ma.extract_subtitles_sample(vid, max_duration_sec=300)

    assert ("60", "0:3") in ffmpeg_calls
    assert any(int(ss) >= 700 and mp == "0:3" for ss, mp in ffmpeg_calls)
    assert "Early line after recap" in text
    assert "Mid episode line" in text
    assert "..." in text


@pytest.mark.asyncio
async def test_extract_subtitles_sample_skips_srt_when_bitmap_only_and_uses_clean_canvas_ocr(tmp_path):
    ma = MediaAnalyzer()
    ma.has_tesseract = True
    vid = tmp_path / "vobsub_ep.mkv"
    vid.write_bytes(b"0")

    probe_data = {
        "format": {"duration": "1800.0"},
        "streams": [
            {"index": 2, "codec_type": "subtitle", "codec_name": "dvd_subtitle", "tags": {"language": "spa"}},
            {"index": 3, "codec_type": "subtitle", "codec_name": "dvd_subtitle", "tags": {"language": "eng"}},
        ],
    }

    packet_csv = "\n".join([
        "12.0,2.0",   # Should be skipped (<60s recap)
        "62.5,2.2",
        "95.0,1.8",
        "140.0,2.0",
        "320.0,2.4",
        "680.0,2.1",
        "950.0,2.0",
    ]).encode("utf-8")

    seen_cmds = []

    async def _fake_exec(*cmd, **kwargs):
        seen_cmds.append(list(cmd))
        proc = MagicMock()
        proc.returncode = 0
        exe = os.path.basename(cmd[0])
        if "ffprobe" in exe:
            proc.communicate = AsyncMock(return_value=(packet_csv, b""))
        elif "tesseract" in exe:
            img_name = os.path.basename(cmd[1])
            txt = f"OCR line from {img_name}".encode("utf-8")
            proc.communicate = AsyncMock(return_value=(txt, b""))
        else:
            # ffmpeg rendering clean canvas PNG
            out_img = cmd[-1]
            with open(out_img, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 300)
            proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch.object(ma, "probe", new=AsyncMock(return_value=probe_data)), \
         patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        text = await ma.extract_subtitles_sample(vid, max_duration_sec=300)

    # Never ran `-f srt` on a bitmap-only file
    assert not any("-f" in cmd and "srt" in cmd for cmd in seen_cmds)

    ffprobe_cmds = [c for c in seen_cmds if "ffprobe" in os.path.basename(c[0])]
    # With < 10 packets on s:1, probes s:0 as fallback check but keeps highest-ranked tie winner s:1
    assert ffprobe_cmds[0][ffprobe_cmds[0].index("-select_streams") + 1] == "s:1"

    ffmpeg_cmds = [c for c in seen_cmds if "ffmpeg" in os.path.basename(c[0])]
    assert len(ffmpeg_cmds) == 6
    assert all("-vn" in c and "-an" in c and "-copyts" in c for c in ffmpeg_cmds)
    assert all("color=c=black:s=720x480:r=5:d=3" in " ".join(c) for c in ffmpeg_cmds)
    assert all("[0:3]overlay=eof_action=pass" in " ".join(c) and "negate,format=gray" in " ".join(c) for c in ffmpeg_cmds)
    # Recap packet at 12.0s skipped
    assert not any("start=12." in " ".join(c) for c in ffmpeg_cmds)

    tesseract_cmds = [c for c in seen_cmds if "tesseract" in os.path.basename(c[0])]
    assert len(tesseract_cmds) == 6
    assert all("--psm" in c and "6" in c for c in tesseract_cmds)
    assert len(text.splitlines()) == 6


@pytest.mark.asyncio
async def test_extract_bitmap_subtitles_skips_forced_track_and_selects_full_dialogue(tmp_path):
    ma = MediaAnalyzer()
    ma.has_tesseract = True
    vid = tmp_path / "forced_first.mkv"
    vid.write_bytes(b"0")

    probe_data = {
        "format": {"duration": "1710.0"},
        "streams": [
            {
                "index": 2,
                "codec_type": "subtitle",
                "codec_name": "dvd_subtitle",
                "tags": {"language": "eng"},
                "disposition": {"forced": 1},
            },
            {
                "index": 3,
                "codec_type": "subtitle",
                "codec_name": "dvd_subtitle",
                "tags": {"language": "eng"},
                "disposition": {"forced": 0},
            },
        ],
    }

    forced_pkts = b"1707.9,1.8\n"
    full_pkts = "\n".join(f"{65.0 + i * 25.0:.1f},2.0" for i in range(20)).encode("utf-8")
    seen_probe_streams = []
    seen_ffmpeg_cmds = []

    async def _fake_exec(*cmd, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        exe = os.path.basename(cmd[0])
        if "ffprobe" in exe:
            sel = cmd[cmd.index("-select_streams") + 1]
            seen_probe_streams.append(sel)
            proc.communicate = AsyncMock(return_value=(forced_pkts if sel == "s:0" else full_pkts, b""))
        elif "tesseract" in exe:
            img_name = os.path.basename(cmd[1])
            proc.communicate = AsyncMock(return_value=(f"Dialogue {img_name}".encode("utf-8"), b""))
        else:
            seen_ffmpeg_cmds.append(list(cmd))
            out_img = cmd[-1]
            with open(out_img, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 300)
            proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch.object(ma, "probe", new=AsyncMock(return_value=probe_data)), \
         patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        text = await ma.extract_subtitles_sample(vid, max_duration_sec=300)

    # Non-forced English track (s:1 / index=3) ranked first and selected immediately
    assert seen_probe_streams == ["s:1"]
    assert len(seen_ffmpeg_cmds) == 14
    assert all("[0:3]overlay=eof_action=pass" in " ".join(c) for c in seen_ffmpeg_cmds)
    assert len(text.splitlines()) == 14


@pytest.mark.asyncio
async def test_extract_bitmap_subtitles_uses_bounded_read_intervals_and_filters_na_clear_packets(tmp_path):
    ma = MediaAnalyzer()
    ma.has_tesseract = True
    vid = tmp_path / "bluray_pgs.mkv"
    vid.write_bytes(b"0")

    probe_data = {
        "format": {"duration": "1800.0"},
        "streams": [
            {"index": 2, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "eng"}},
        ],
    }

    # Mix of empty PGS clear packets (N/A) and real timed dialogue packets
    packet_csv = "\n".join([
        "61.0,N/A",
        "61.3,2.1",
        "70.0,N/A",
        "70.2,1.9",
        "120.0,N/A",
        "120.4,2.3",
        "820.0,N/A",
        "820.5,2.0",
        "900.0,N/A",
        "900.4,1.8",
    ]).encode("utf-8")

    ffprobe_cmds = []
    ffmpeg_cmds = []

    async def _fake_exec(*cmd, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        exe = os.path.basename(cmd[0])
        if "ffprobe" in exe:
            ffprobe_cmds.append(list(cmd))
            proc.communicate = AsyncMock(return_value=(packet_csv, b""))
        elif "tesseract" in exe:
            img_name = os.path.basename(cmd[1])
            proc.communicate = AsyncMock(return_value=(f"PGS line {img_name}".encode("utf-8"), b""))
        else:
            ffmpeg_cmds.append(list(cmd))
            out_img = cmd[-1]
            with open(out_img, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 300)
            proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch.object(ma, "probe", new=AsyncMock(return_value=probe_data)), \
         patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        text = await ma.extract_subtitles_sample(vid, max_duration_sec=300)

    assert len(ffprobe_cmds) == 1
    ri_idx = ffprobe_cmds[0].index("-read_intervals")
    assert ffprobe_cmds[0][ri_idx + 1] == "60%+300,810%+300"
    # Only the 5 timed dialogue packets were OCR'd; all N/A clear packets were skipped
    assert len(ffmpeg_cmds) == 5
    joined_ffmpeg = "\n".join(" ".join(c) for c in ffmpeg_cmds)
    assert "start=61.000" not in joined_ffmpeg
    assert "start=61.6" in joined_ffmpeg
    assert "color=c=black:s=1920x1080:r=5:d=3" in joined_ffmpeg
    assert len(text.splitlines()) == 5


@pytest.mark.asyncio
async def test_extract_bitmap_subtitles_falls_back_to_secondary_interval_and_na_packets(tmp_path):
    ma = MediaAnalyzer()
    ma.has_tesseract = True
    vid = tmp_path / "bluray_pgs_sparse.mkv"
    vid.write_bytes(b"0")

    probe_data = {
        "format": {"duration": "1800.0"},
        "streams": [
            {"index": 2, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "eng"}},
        ],
    }

    primary_csv = b"65.0,N/A\n72.0,N/A\n"
    secondary_csv = b"1310.0,N/A\n1325.0,N/A\n1340.0,N/A\n"
    seen_intervals = []

    async def _fake_exec(*cmd, **kwargs):
        proc = MagicMock()
        proc.returncode = 0
        exe = os.path.basename(cmd[0])
        if "ffprobe" in exe:
            ri = cmd[cmd.index("-read_intervals") + 1]
            seen_intervals.append(ri)
            payload = primary_csv if len(seen_intervals) == 1 else secondary_csv
            proc.communicate = AsyncMock(return_value=(payload, b""))
        elif "tesseract" in exe:
            img_name = os.path.basename(cmd[1])
            proc.communicate = AsyncMock(return_value=(f"Fallback {img_name}".encode("utf-8"), b""))
        else:
            out_img = cmd[-1]
            with open(out_img, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 300)
            proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    with patch.object(ma, "probe", new=AsyncMock(return_value=probe_data)), \
         patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        text = await ma.extract_subtitles_sample(vid, max_duration_sec=300)

    assert seen_intervals == ["60%+300,810%+300", "0%+300,1296%+240"]
    assert len(text.splitlines()) == 5

