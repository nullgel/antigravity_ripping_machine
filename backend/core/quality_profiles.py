from dataclasses import dataclass, field
from typing import Optional, List, Dict, Union, Any
import logging
import re

logger = logging.getLogger("agrm.quality_profiles")

# Canonical known animated series for zero-config smart detection
ANIMATED_SERIES = {
    "futurama",
    "dr. katz, professional therapist",
    "dr katz professional therapist",
    "dr. katz",
    "dr katz",
    "drkatz",
    "katz",
    "the critic",
    "the critic show",
    "critic",
    "the venture bros",
    "venture bros",
    "venture brothers",
    "aqua teen hunger force",
    "athf",
    "space ghost",
    "space ghost coast to coast",
    "harvey birdman",
    "harvey birdman, attorney at law",
    "sealab 2021",
    "metalocalypse",
    "the boondocks",
    "boondocks",
    "clone high",
    "frisky dingo",
    "home movies",
    "undergrads",
    "mission hill",
    "the oblongs",
    "oblongs",
    "dilbert",
    "drawn together",
    "home movies",
    "homemovies",
    "rocko",
    "rockos modern life",
    "rocko's modern life",
    "invader zim",
    "zim",
    "catdog",
    "angry beavers",
    "the angry beavers",
    "ahh real monsters",
    "wild thornberrys",
    "the wild thornberrys",
    "danny phantom",
    "fairly oddparents",
    "the fairly oddparents",
    "dexter's laboratory",
    "dexters laboratory",
    "powerpuff girls",
    "the powerpuff girls",
    "johnny bravo",
    "ed edd n eddy",
    "courage the cowardly dog",
    "spongebob",
    "spongebob squarepants",
    "rugrats",
    "animaniacs",
    "the simpsons",
    "simpsons",
    "south park",
    "family guy",
    "bob's burgers",
    "bobs burgers",
    "king of the hill",
    "archer",
    "hey arnold",
    "hey arnold!",
    "ren and stimpy",
    "the ren & stimpy show",
    "renstimpy",
    "doug",
    "avatar",
    "airbender",
    "avatar: the last airbender",
    "avatar the last airbender",
    "legend of korra",
    "the legend of korra",
    "korra",
    "rick and morty",
    "bojack horseman",
    "bojack",
    "batman: the animated series",
    "batman the animated series",
    "batman beyond",
    "superman: the animated series",
    "justice league",
    "justice league unlimited",
    "teen titans",
    "x-men",
    "x-men '97",
    "x-men 97",
    "x-men the animated series",
    "spider-man the animated series",
    "spiderman the animated series",
    "duckman",
    "daria",
    "beavis and butt-head",
    "beavis and butthead",
    "beavis",
    "butthead",
    "gravity falls",
    "adventure time",
    "regular show",
    "steven universe",
    "samurai jack",
    "primal",
    "castlevania",
    "invincible",
    "arcane",
    "harley quinn",
    "over the garden wall",
    "star wars: the clone wars",
    "clone wars",
    "the bad batch",
    "star wars rebels",
    "rebels",
    "sailor moon",
    "dragon ball",
    "dragon ball z",
    "dragon ball super",
    "dragonball",
    "dragonball z",
    "cowboy bebop",
    "neon genesis evangelion",
    "evangelion",
    "naruto",
    "naruto shippuden",
    "boruto",
    "bleach",
    "one piece",
    "pokemon",
    "pokémon",
    "digimon",
    "yu-gi-oh",
    "yugioh",
    "death note",
    "fullmetal alchemist",
    "attack on titan",
    "demon slayer",
    "jujutsu kaisen",
    "chainsaw man",
    "my hero academia",
    "hunter x hunter",
    "one punch man",
    "mob psycho 100",
    "spy x family",
    "inuyasha",
    "trigun",
    "looney tunes",
    "merrie melodies",
    "tom and jerry",
    "scooby-doo",
    "scooby doo",
    "flintstones",
    "the flintstones",
    "jetsons",
    "the jetsons",
    "phineas and ferb",
    "kim possible",
    "ducktales",
    "darkwing duck",
    "gargoyles",
    "tiny toon adventures",
    "tiny toons",
    "pinky and the brain",
    "freakazoid",
    "shrek",
    "studio ghibli",
    "ghibli",
}


@dataclass
class QualityProfile:
    id: str
    name: str
    description: str
    media_type: str  # "DVD", "BD", "4K", "ANY"
    content_type: str  # "live_action", "animation", "any"
    encoder_type: str  # "cpu", "nvenc", "passthrough"
    encoder: str  # "x265", "nvenc_h265", "nvenc_h265_10bit", "x264", "passthrough"
    preset: str  # HandBrake preset name, e.g. "H.265 MKV 1080p30", "H.265 NVENC 1080p"
    encoder_preset: str  # "medium", "slow", etc.
    quality: int  # CRF or CQ value
    encoder_tune: Optional[str] = None  # "animation", "film", or None
    detelecine: bool = True  # Inverse telecine filter
    comb_detect: Union[bool, str] = True  # Comb detection filter
    decomb: Union[bool, str] = True  # Decomb deinterlacer
    bwdif: Union[bool, str] = False  # FFmpeg bwdif motion-adaptive deinterlacer
    audio_mode: str = "copy_primary"  # "copy_primary" (drops commentary), "copy_all", "ac3_640k"
    estimated_size_per_hour_mb: int = 500
    icon: str = "film"  # "film", "sparkles", "cpu", "zap"


# Predefined "Easy Button" Quality Profiles
PROFILES: Dict[str, QualityProfile] = {
    "dvd_live_action": QualityProfile(
        id="dvd_live_action",
        name="DVD: Live Action (CPU x265)",
        description="Pristine 24p film IVTC detelecine, natural skin tones & grain preservation. Perfect for sitcoms, dramas, and movies.",
        media_type="DVD",
        content_type="live_action",
        encoder_type="cpu",
        encoder="x265",
        preset="H.265 MKV 1080p30",
        encoder_preset="medium",
        quality=20,
        encoder_tune=None,
        detelecine=True,
        comb_detect=True,
        decomb=True,
        audio_mode="copy_primary",
        estimated_size_per_hour_mb=600,
        icon="film",
    ),
    "dvd_animation": QualityProfile(
        id="dvd_animation",
        name="DVD: Animation (CPU x265)",
        description="BWDIF motion-adaptive deinterlacing with permissive comb detection & animation tune. Eliminates combing jaggies, flat-cel mosquito noise, and outline ringing at high CPU utilization.",
        media_type="DVD",
        content_type="animation",
        encoder_type="cpu",
        encoder="x265",
        preset="H.265 MKV 1080p30",
        encoder_preset="medium",
        quality=20,
        encoder_tune="animation",
        detelecine=False,  # TV animation has broken 3:2 pulldown cadences that cause combing when forced into IVTC
        comb_detect="permissive",  # Lower thresholds to catch thin cel outlines & pans
        decomb=False,
        bwdif=True,  # Motion-adaptive FFmpeg bwdif (selective via comb-detect; ~3-5x faster than eedi2)
        audio_mode="copy_primary",
        estimated_size_per_hour_mb=400,
        icon="sparkles",
    ),
    "bluray_live_action": QualityProfile(
        id="bluray_live_action",
        name="Blu-ray: Live Action (NVIDIA NVENC)",
        description="High-speed 1080p GPU transcode. Preserves full detail while keeping files manageable without overloading server CPUs.",
        media_type="BD",
        content_type="live_action",
        encoder_type="nvenc",
        encoder="nvenc_h265",
        preset="H.265 NVENC 1080p",
        encoder_preset="slow",
        quality=22,
        encoder_tune=None,
        detelecine=False,  # Blu-rays are native progressive 1080p
        comb_detect=True,
        decomb=True,
        audio_mode="ac3_640k",  # Avoids 5 Mbps TrueHD/DTS-HD bloat
        estimated_size_per_hour_mb=1400,
        icon="zap",
    ),
    "bluray_animation": QualityProfile(
        id="bluray_animation",
        name="Blu-ray: Animation & CGI (10-bit NVENC)",
        description="10-bit 1080p GPU transcode for 2D animation, anime, and 3D CGI (Pixar/DreamWorks) without sky/gradient banding.",
        media_type="BD",
        content_type="animation",
        encoder_type="nvenc",
        encoder="nvenc_h265_10bit",
        preset="H.265 NVENC 1080p",
        encoder_preset="slow",
        quality=20,
        encoder_tune=None,
        detelecine=False,
        comb_detect=True,
        decomb=True,
        audio_mode="ac3_640k",
        estimated_size_per_hour_mb=1100,
        icon="sparkles",
    ),
    "bluray_archival": QualityProfile(
        id="bluray_archival",
        name="Blu-ray: Archival (CPU x265)",
        description="Maximum compression efficiency for favorite movies and collector releases using CPU x265. Slower encode time.",
        media_type="BD",
        content_type="any",
        encoder_type="cpu",
        encoder="x265",
        preset="H.265 MKV 1080p30",
        encoder_preset="medium",
        quality=21,
        encoder_tune=None,
        detelecine=False,
        comb_detect=True,
        decomb=True,
        audio_mode="ac3_640k",
        estimated_size_per_hour_mb=1200,
        icon="cpu",
    ),
    "uhd_4k": QualityProfile(
        id="uhd_4k",
        name="4K UHD: Remux Passthrough (Original Quality)",
        description="Direct 1:1 lossless stream copy preserving native 4K 2160p resolution, HDR10/Dolby Vision dynamic metadata, and uncompressed TrueHD Atmos / DTS-HD Master Audio without re-encoding.",
        media_type="4K",
        content_type="any",
        encoder_type="passthrough",
        encoder="passthrough",
        preset="Passthrough",
        encoder_preset="none",
        quality=0,
        encoder_tune=None,
        detelecine=False,
        comb_detect=False,
        decomb=False,
        audio_mode="copy_all",
        estimated_size_per_hour_mb=25000,
        icon="zap",
    ),
    "uhd_4k_compressed": QualityProfile(
        id="uhd_4k_compressed",
        name="4K UHD: Compressed (NVIDIA NVENC 2160p)",
        description="Hardware-accelerated 2160p GPU encode preserving 4K resolution and HDR color spaces with reduced file sizes.",
        media_type="4K",
        content_type="any",
        encoder_type="nvenc",
        encoder="nvenc_h265_10bit",
        preset="H.265 NVENC 2160p 4K",
        encoder_preset="slow",
        quality=24,
        encoder_tune=None,
        detelecine=False,
        comb_detect=False,
        decomb=False,
        audio_mode="copy_primary",
        estimated_size_per_hour_mb=5000,
        icon="cpu",
    ),
}


def is_series_animated(series_name: Optional[str]) -> bool:
    """Checks whether a series name or disc label matches known animated show catalog titles."""
    if not series_name:
        return False
    norm = series_name.lower().strip()
    norm_clean = " ".join(re.sub(r"[^a-z0-9\s]", " ", norm).split())
    if not norm_clean:
        return False
    norm_words = set(norm_clean.split())

    # Direct animated keywords in the title as whole words (e.g. "Animation", "Anime", "Cartoon")
    if norm_words & {"animation", "animated", "anime", "cartoon", "cartoons"}:
        return True

    stop_words = {"the", "and", "of", "a", "an", "in", "on", "at", "to", "for"}
    norm_sig = norm_words - stop_words
    norm_compact = "".join(w for w in norm_clean.split() if w not in stop_words)

    for anim in ANIMATED_SERIES:
        anim_clean = " ".join(re.sub(r"[^a-z0-9\s]", " ", anim.lower()).split())
        if norm_clean == anim_clean:
            return True
        if re.search(rf"\b{re.escape(anim_clean)}\b", norm_clean):
            return True
        anim_words = set(anim_clean.split())
        anim_sig = anim_words - stop_words
        if anim_sig and norm_sig and anim_sig.issubset(norm_sig):
            return True
        if anim_sig and len(norm_sig) >= 2 and norm_sig.issubset(anim_sig):
            return True
        anim_compact = "".join(w for w in anim_clean.split() if w not in stop_words)
        if len(anim_sig) >= 2 and len(anim_compact) >= 6 and anim_compact in norm_compact:
            return True

    return False


def resolve_quality_profile(
    requested_profile: Optional[str] = None,
    disc_type: Optional[str] = None,
    series_name: Optional[str] = None,
    disc_label: Optional[str] = None,
    is_animated_hint: Optional[bool] = None,
    animation_style: Optional[str] = None,
) -> QualityProfile:
    """
    Resolves the effective QualityProfile to use for transcoding.
    If requested_profile is 'auto' (or omitted), it intelligently selects the optimal
    profile based on optical media type (DVD vs. BD vs. 4K) and content genre
    (Animation/2D vs. 3D CGI vs. Live Action).
    """
    req = (requested_profile or "auto").lower().strip()

    # Direct profile override if specific profile requested
    if req in PROFILES:
        profile = PROFILES[req]
        # If user explicitly picked an animation profile or animated hint is true, ensure tune is set
        if is_animated_hint is not None and is_animated_hint and profile.encoder_type == "cpu":
            profile = QualityProfile(**{**profile.__dict__, "encoder_tune": "animation"})
        return profile

    # 'auto' mode: Smart Auto-Resolution
    is_4k = bool(disc_type and disc_type.upper() in ("4K", "UHD", "4K UHD", "4K-UHD"))
    is_bd = bool(disc_type and disc_type.upper() in ("BD", "BLURAY", "BLU-RAY", "BD-ROM"))
    style = (animation_style or "").strip().lower() or None
    if style not in ("2d", "3d_cgi", "none"):
        style = None

    is_anim = (
        is_animated_hint
        if is_animated_hint is not None
        else (is_series_animated(series_name) or is_series_animated(disc_label))
    )

    if is_4k:
        resolved_id = "uhd_4k"
    elif is_bd:
        if style in ("2d", "3d_cgi") or (style is None and is_anim):
            resolved_id = "bluray_animation"
        else:
            resolved_id = "bluray_live_action"
    else:
        # DVDs: 3D CGI films are clean 24p transfers with fine shading/fur -> dvd_live_action;
        # 2D cel / anime / TV cartoons benefit from BWDIF deinterlacing + animation tune -> dvd_animation.
        if style == "3d_cgi":
            resolved_id = "dvd_live_action"
        elif style == "2d" or (style is None and is_anim):
            resolved_id = "dvd_animation"
        else:
            resolved_id = "dvd_live_action"

    resolved = PROFILES[resolved_id]
    logger.debug(
        "Resolved Quality Profile 'auto' -> '%s' (disc_type=%s, series=%s, disc_label=%s, animated=%s, style=%s)",
        resolved.name,
        disc_type,
        series_name,
        disc_label,
        is_anim,
        style,
    )
    return resolved


def list_quality_profiles() -> List[Dict]:
    """Returns a serializable list of all available quality profiles for UI consumption."""
    profiles_list = [
        {
            "id": "auto",
            "name": "Auto (Smart Detect - Recommended)",
            "description": "Automatically inspects media type (DVD vs. Blu-ray) and show genre (Animation vs. Live Action) to pick the perfect profile.",
            "media_type": "ANY",
            "content_type": "any",
            "encoder_type": "auto",
            "icon": "sparkles",
            "is_auto": True,
        }
    ]
    for p in PROFILES.values():
        profiles_list.append({
            "id": p.id,
            "name": p.name,
            "description": p.description,
            "media_type": p.media_type,
            "content_type": p.content_type,
            "encoder_type": p.encoder_type,
            "encoder": p.encoder,
            "quality": p.quality,
            "encoder_tune": p.encoder_tune,
            "detelecine": p.detelecine,
            "audio_mode": p.audio_mode,
            "estimated_size_per_hour_mb": p.estimated_size_per_hour_mb,
            "icon": p.icon,
            "is_auto": False,
        })
    return profiles_list
