import pytest
from pathlib import Path
from backend.core.quality_profiles import (
    QualityProfile,
    resolve_quality_profile,
    list_quality_profiles,
    is_series_animated,
    PROFILES
)
from backend.core.transcoder import HandBrakeTranscoder


def test_is_series_animated():
    assert is_series_animated("Futurama") is True
    assert is_series_animated("Rockos Modern Life") is True
    assert is_series_animated("Rocko") is True
    assert is_series_animated("Avatar: The Last Airbender") is True
    assert is_series_animated("Avatar") is True
    assert is_series_animated("Avatar Airbender") is True
    assert is_series_animated("The Simpsons") is True
    assert is_series_animated("SpongeBob") is True
    assert is_series_animated("Batman: The Animated Series") is True
    assert is_series_animated("The Critic") is True
    assert is_series_animated("The Critic (Disc 1)") is True
    assert is_series_animated("The Venture Bros") is True
    assert is_series_animated("Invader Zim") is True
    assert is_series_animated("Zim") is True
    assert is_series_animated("Zim Vol 02 Disc 03") is True
    assert is_series_animated("Parks and Recreation") is False
    assert is_series_animated("Star Trek: Voyager") is False
    assert is_series_animated("Star Trek: Deep Space Nine") is False
    assert is_series_animated(None) is False
    assert is_series_animated("Vol") is False


def test_is_series_animated_rejects_short_and_partial_false_positives():
    for non_match in (
        "Ab",
        "AB_D1",
        "AB_S3_D2",
        "ER",
        "ER_S1_D1",
        "LA",
        "V",
        "Gravity",
        "Batman",
        "The Mike Douglas Show",
        "Critical Condition",
        "Home",
        "Space",
    ):
        assert is_series_animated(non_match) is False, f"Unexpected animation match for {non_match!r}"

    for valid_match in (
        "Angry Beavers",
        "The Angry Beavers",
        "RENSTIMPY_S1D1",
        "DRKATZ_S1D1",
        "Avatar Airbender",
        "AVATAR_B1_V4",
        "Zim Vol 02 Disc 03",
        "Batman: The Animated Series",
    ):
        assert is_series_animated(valid_match) is True, f"Expected animation match for {valid_match!r}"


def test_resolve_quality_profile_auto():
    # DVD Live action
    p_dvd_live = resolve_quality_profile("auto", disc_type="DVD", series_name="Parks and Recreation")
    assert p_dvd_live.id == "dvd_live_action"
    assert p_dvd_live.encoder_type == "cpu"
    assert p_dvd_live.encoder == "x265"
    assert p_dvd_live.detelecine is True
    assert p_dvd_live.encoder_tune is None
    assert p_dvd_live.audio_mode == "copy_primary"

    # DVD Animation
    p_dvd_anim = resolve_quality_profile("auto", disc_type="DVD", series_name="Futurama")
    assert p_dvd_anim.id == "dvd_animation"
    assert p_dvd_anim.encoder_type == "cpu"
    assert p_dvd_anim.encoder == "x265"
    assert p_dvd_anim.detelecine is False
    assert p_dvd_anim.comb_detect == "permissive"
    assert p_dvd_anim.decomb is False
    assert p_dvd_anim.bwdif is True
    assert p_dvd_anim.encoder_tune == "animation"

    # Blu-ray Live Action
    p_bd_live = resolve_quality_profile("auto", disc_type="Blu-ray", series_name="Star Trek: Voyager")
    assert p_bd_live.id == "bluray_live_action"
    assert p_bd_live.encoder_type == "nvenc"
    assert p_bd_live.encoder == "nvenc_h265"
    assert p_bd_live.detelecine is False
    assert p_bd_live.audio_mode == "ac3_640k"

    # Blu-ray Animation & CGI (10-bit NVENC)
    p_bd_anim = resolve_quality_profile("auto", disc_type="BD", series_name="Avatar: The Last Airbender")
    assert p_bd_anim.id == "bluray_animation"
    assert p_bd_anim.encoder_type == "nvenc"
    assert p_bd_anim.encoder == "nvenc_h265_10bit"
    assert p_bd_anim.quality == 20

    # CGI split rules: 3D CGI on Blu-ray -> bluray_animation (10-bit CQ 20);
    # 3D CGI on DVD -> dvd_live_action (clean 24p IVTC); 2D animation on DVD -> dvd_animation
    p_bd_cgi = resolve_quality_profile("auto", disc_type="BD", series_name="Toy Story", animation_style="3d_cgi")
    assert p_bd_cgi.id == "bluray_animation"
    assert p_bd_cgi.encoder == "nvenc_h265_10bit"
    p_dvd_cgi = resolve_quality_profile("auto", disc_type="DVD", series_name="Toy Story", animation_style="3d_cgi")
    assert p_dvd_cgi.id == "dvd_live_action"
    p_dvd_2d = resolve_quality_profile("auto", disc_type="DVD", series_name="Original Series", animation_style="2d")
    assert p_dvd_2d.id == "dvd_animation"

    # Auto resolution with disc_label fallback
    p_av_b1 = resolve_quality_profile("auto", disc_type="DVD", series_name="Avatar: The Last Airbender", disc_label="AVATAR_B1_V4")
    assert p_av_b1.id == "dvd_animation"
    p_av_label_only = resolve_quality_profile("auto", disc_type="DVD", disc_label="AVATAR_B1_V4")
    assert p_av_label_only.id == "dvd_animation"

    # Auto resolution with is_animated_hint
    p_hint = resolve_quality_profile("auto", disc_type="DVD", series_name="Custom Show", is_animated_hint=True)
    assert p_hint.id == "dvd_animation"
    p_hint_bd = resolve_quality_profile("auto", disc_type="BD", series_name="Custom Show", is_animated_hint=True)
    assert p_hint_bd.id == "bluray_animation"

    # 4K UHD Remux Passthrough
    p_4k = resolve_quality_profile("auto", disc_type="4K", series_name="Oppenheimer")
    assert p_4k.id == "uhd_4k"
    assert p_4k.encoder_type == "passthrough"
    assert p_4k.media_type == "4K"
    assert p_4k.audio_mode == "copy_all"

    p_uhd = resolve_quality_profile("auto", disc_type="UHD", disc_label="DUNE_PART_TWO_4K")
    assert p_uhd.id == "uhd_4k"


def test_invader_zim_clean_title_and_profile():
    from backend.intelligence.metadata_fetcher import MetadataFetcher
    from backend.api.main import resolve_drive_active_profile
    mf = MetadataFetcher()
    title, season, disc = mf.clean_disc_title("Zim Vol 02 Disc 03")
    assert title == "Invader Zim"
    assert season == 2
    assert disc == 3

    prof_id = resolve_drive_active_profile("DVD", "Zim Vol 02 Disc 03")
    assert prof_id == "dvd_animation"


def test_resolve_quality_profile_explicit_override():
    p_archival = resolve_quality_profile("bluray_archival")
    assert p_archival.id == "bluray_archival"
    assert p_archival.encoder_type == "cpu"
    assert p_archival.encoder == "x265"

    p_4k_comp = resolve_quality_profile("uhd_4k_compressed")
    assert p_4k_comp.id == "uhd_4k_compressed"
    assert p_4k_comp.encoder_type == "nvenc"
    assert p_4k_comp.encoder == "nvenc_h265_10bit"
    assert p_4k_comp.preset == "H.265 NVENC 2160p 4K"

    p_forced_anim = resolve_quality_profile("dvd_animation", series_name="Parks and Recreation")
    assert p_forced_anim.id == "dvd_animation"
    assert p_forced_anim.encoder_tune == "animation"


def test_list_quality_profiles():
    profiles = list_quality_profiles()
    ids = [p["id"] for p in profiles]
    assert "auto" in ids
    assert "dvd_live_action" in ids
    assert "dvd_animation" in ids
    assert "bluray_live_action" in ids
    assert "bluray_animation" in ids
    assert "bluray_archival" in ids
    assert "uhd_4k" in ids
    assert "uhd_4k_compressed" in ids


@pytest.mark.asyncio
async def test_transcode_track_passthrough(tmp_path: Path):
    in_file = tmp_path / "in.mkv"
    in_file.write_bytes(b"TEST 4K RAW MKV CONTENT")
    out_file = tmp_path / "out.mkv"
    tx = HandBrakeTranscoder()
    res = await tx.transcode_track(in_file, out_file, profile=PROFILES["uhd_4k"])
    assert res == out_file
    assert out_file.exists()
    assert out_file.read_bytes() == b"TEST 4K RAW MKV CONTENT"


def test_build_command_with_quality_profile(tmp_path: Path):
    in_file = tmp_path / "in.mkv"
    out_file = tmp_path / "out.mkv"
    tx = HandBrakeTranscoder()

    # Profile 1: DVD Live Action
    prof_dvd_live = PROFILES["dvd_live_action"]
    cmd_dvd_live = tx.build_command(in_file, out_file, profile=prof_dvd_live, include_commentary=False)
    assert "--detelecine" in cmd_dvd_live
    assert "--comb-detect" in cmd_dvd_live
    assert "--decomb" in cmd_dvd_live
    assert "--encoder" in cmd_dvd_live
    idx_enc = cmd_dvd_live.index("--encoder")
    assert cmd_dvd_live[idx_enc + 1] == "x265"
    assert "--encoder-tune" not in cmd_dvd_live
    # Primary audio track only (commentary excluded)
    assert "--audio-lang-list" in cmd_dvd_live
    assert "--first-audio" in cmd_dvd_live
    assert "--all-audio" not in cmd_dvd_live

    # Profile 2: DVD Animation
    prof_dvd_anim = PROFILES["dvd_animation"]
    cmd_dvd_anim = tx.build_command(in_file, out_file, profile=prof_dvd_anim, include_commentary=False)
    assert "--detelecine" not in cmd_dvd_anim
    assert "--comb-detect=permissive" in cmd_dvd_anim
    assert "--bwdif" in cmd_dvd_anim
    assert "--decomb" not in cmd_dvd_anim
    assert "--decomb=eedi2" not in cmd_dvd_anim
    assert "--encoder-tune" in cmd_dvd_anim
    idx_tune = cmd_dvd_anim.index("--encoder-tune")
    assert cmd_dvd_anim[idx_tune + 1] == "animation"

    # Profile 3: Blu-ray Live Action
    prof_bd_live = PROFILES["bluray_live_action"]
    cmd_bd_live = tx.build_command(in_file, out_file, profile=prof_bd_live, include_commentary=False)
    assert "--detelecine" not in cmd_bd_live
    assert "--comb-detect" in cmd_bd_live
    assert "--encoder" in cmd_bd_live
    idx_bd_enc = cmd_bd_live.index("--encoder")
    assert cmd_bd_live[idx_bd_enc + 1] == "nvenc_h265"
    assert "--quality" in cmd_bd_live
    idx_q = cmd_bd_live.index("--quality")
    assert cmd_bd_live[idx_q + 1] == "22"
    # Core audio 640k bitrate
    assert "--ab" in cmd_bd_live
    idx_ab = cmd_bd_live.index("--ab")
    assert cmd_bd_live[idx_ab + 1] == "640"

    # Commentary tracks included when explicitly enabled
    cmd_with_comm = tx.build_command(in_file, out_file, profile=prof_dvd_anim, include_commentary=True)
    assert "--all-audio" in cmd_with_comm

    # Profile 4: 4K UHD Compressed (10-bit NVENC)
    prof_4k_comp = PROFILES["uhd_4k_compressed"]
    cmd_4k_comp = tx.build_command(in_file, out_file, profile=prof_4k_comp, include_commentary=False)
    assert "--preset" in cmd_4k_comp
    assert cmd_4k_comp[cmd_4k_comp.index("--preset") + 1] == "H.265 NVENC 2160p 4K"
    assert "--encoder" in cmd_4k_comp
    assert cmd_4k_comp[cmd_4k_comp.index("--encoder") + 1] == "nvenc_h265_10bit"
    assert "--detelecine" not in cmd_4k_comp
    assert "--comb-detect" not in cmd_4k_comp
    assert "--decomb" not in cmd_4k_comp


def test_drive_manager_profile_resolver():
    from backend.core.drive_manager import DriveManager, DriveState
    from backend.api.schemas import DriveInfo

    dm = DriveManager(default_device="/dev/sr0")
    dm._drives["/dev/sr0"] = DriveInfo(
        device_path="/dev/sr0",
        state=DriveState.DISC_DETECTED.value,
        disc_label="FUTURAMA_D1",
        disc_type="DVD"
    )

    def resolver(disc_type, disc_label):
        return resolve_quality_profile("auto", disc_type=disc_type, series_name="Futurama").id

    dm.set_profile_resolver(resolver)
    drives = dm.get_drives()
    assert len(drives) > 0
    target_in_all = next((d for d in drives if d.device_path == "/dev/sr0"), None)
    assert target_in_all is not None
    assert target_in_all.active_profile == "dvd_animation"

    single = dm.get_drive("/dev/sr0")
    assert single is not None
    assert single.active_profile == "dvd_animation"

