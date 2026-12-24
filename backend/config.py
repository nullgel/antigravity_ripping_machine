import os
import yaml
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field, ConfigDict, field_validator


_REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_REMOTE_TRANSCODE_NODES: list[dict] = []


def _detect_local_numa_nodes_count() -> int:
    try:
        import glob
        numa_dirs = glob.glob("/sys/devices/system/node/node[0-9]*")
        if len(numa_dirs) >= 1:
            return len(numa_dirs)
    except Exception:
        pass
    return 1


def _count_enabled_remote_slots(remote_nodes: Optional[list[dict]] = None) -> int:
    nodes = remote_nodes if remote_nodes is not None else (
        DEFAULT_REMOTE_TRANSCODE_NODES if os.path.exists("/config") else []
    )
    total = 0
    for node in nodes or []:
        if isinstance(node, dict) and node.get("enabled", True):
            total += max(1, int(node.get("slots", 1) or 1))
    return total


def _detect_numa_nodes_count(
    remote_nodes: Optional[list[dict]] = None,
    local_cpu_enabled: bool = True,
) -> int:
    local_numa = _detect_local_numa_nodes_count() if local_cpu_enabled else 0
    remote_slots = _count_enabled_remote_slots(remote_nodes)
    return max(1, local_numa + remote_slots)


def _detect_default_cpu_transcodes(
    remote_nodes: Optional[list[dict]] = None,
    local_cpu_enabled: bool = True,
) -> int:
    env_val = os.getenv("MAX_CPU_TRANSCODES")
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            pass
    numa = _detect_numa_nodes_count(remote_nodes, local_cpu_enabled=local_cpu_enabled)
    return numa if numa >= 2 else 2


class AGRMSettings(BaseModel):
    model_config = ConfigDict(validate_assignment=True, extra="allow")

    # System Paths
    config_dir: Path = Field(default_factory=lambda: Path(os.getenv("AGRM_CONFIG_DIR", "/config")))
    staging_dir: Path = Field(default_factory=lambda: Path(os.getenv("AGRM_STAGING_DIR", "/staging")))
    media_dir: Path = Field(default_factory=lambda: Path(os.getenv("AGRM_MEDIA_DIR", "/media")))
    db_path: Path = Field(default_factory=lambda: Path(os.getenv("AGRM_DB_PATH", "/config/agrm.db")))

    @field_validator("config_dir", "staging_dir", "media_dir", "db_path", mode="before")
    @classmethod
    def coerce_to_path(cls, v):
        if v is not None and not isinstance(v, Path):
            return Path(v)
        return v

    # Hardware & Optical Drive
    optical_device: str = os.getenv("OPTICAL_DEVICE", "/dev/sr0")
    sg_device: str = os.getenv("SG_DEVICE", "/dev/sg0")
    drive_poll_interval_sec: float = 2.0
    auto_eject_on_finish: bool = True
    auto_rip_on_insert: bool = False
    auto_eject_already_ripped: bool = False
    max_read_speed: int = int(os.getenv("MAX_READ_SPEED", "0"))
    drive_labels: dict[str, str] = Field(default_factory=dict)
    drive_order: list[str] = Field(default_factory=list)

    # MakeMKV & HandBrake
    makemkvcon_path: str = os.getenv("MAKEMKVCON_PATH", "makemkvcon")
    makemkv_key: str = os.getenv("MAKEMKV_KEY", "")
    makemkv_sdf_stop: str = os.getenv("MAKEMKV_SDF_STOP", "")
    handbrake_path: str = os.getenv("HANDBRAKE_PATH", "HandBrakeCLI")
    transcode_enabled: bool = os.getenv("TRANSCODE_ENABLED", "false").lower() in ("true", "1", "yes")
    quality_profile: str = os.getenv("QUALITY_PROFILE", "auto")  # auto, dvd_live_action, dvd_animation, bluray_live_action, bluray_animation, bluray_archival
    handbrake_preset: str = os.getenv("HANDBRAKE_PRESET", "H.265 NVENC 1080p")
    encoder_type: str = os.getenv("ENCODER_TYPE", "nvenc")  # nvenc, qsv, cpu
    handbrake_quality: int = int(os.getenv("HANDBRAKE_QUALITY", os.getenv("VIDEO_QUALITY", "20")))
    audio_passthrough: bool = os.getenv("AUDIO_PASSTHROUGH", "true").lower() in ("true", "1", "yes")
    include_commentary_tracks: bool = os.getenv("INCLUDE_COMMENTARY_TRACKS", "false").lower() in ("true", "1", "yes")
    min_title_length_seconds: int = int(os.getenv("MIN_TITLE_LENGTH_SECONDS", "120"))
    max_concurrent_transcodes: int = int(os.getenv("MAX_CONCURRENT_TRANSCODES", "3"))
    max_cpu_transcodes: int = Field(default_factory=_detect_default_cpu_transcodes)
    max_gpu_transcodes: int = int(os.getenv("MAX_GPU_TRANSCODES", "3"))
    local_cpu_enabled: bool = True
    numa_nodes_count: int = Field(default_factory=_detect_numa_nodes_count)
    remote_transcode_nodes: list[dict] = Field(
        default_factory=lambda: [dict(n) for n in DEFAULT_REMOTE_TRANSCODE_NODES]
    )
    local_cpu_threads: int = int(os.getenv("LOCAL_CPU_THREADS", "0"))
    local_cpu_encopts: str = os.getenv("LOCAL_CPU_ENCOPTS", "")
    local_cpu_nice: int = int(os.getenv("LOCAL_CPU_NICE", "0"))
    cluster_thermal_guard_enabled: bool = (
        os.getenv("CLUSTER_THERMAL_GUARD_ENABLED", "false").lower() in ("true", "1", "yes")
    )
    cluster_thermal_pause_c: int = int(os.getenv("CLUSTER_THERMAL_PAUSE_C", "85"))
    cluster_thermal_resume_c: int = int(os.getenv("CLUSTER_THERMAL_RESUME_C", "75"))

    # Gemini AI & Metadata Intelligence
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    tmdb_api_key: str = os.getenv("TMDB_API_KEY", "")
    auto_export_threshold: float = float(os.getenv("AUTO_EXPORT_THRESHOLD", "0.95"))
    review_mode: bool = os.getenv("REVIEW_MODE", "true").lower() in ("true", "1", "yes")
    exclude_extras: bool = os.getenv("EXCLUDE_EXTRAS", "true").lower() in ("true", "1", "yes")
    skip_play_all_tracks: bool = os.getenv("SKIP_PLAY_ALL_TRACKS", "true").lower() in ("true", "1", "yes")
    pre_transcode_ai_triage: bool = os.getenv("PRE_TRANSCODE_AI_TRIAGE", "true").lower() in ("true", "1", "yes")
    auto_ai_match_after_transcode: bool = os.getenv("AUTO_AI_MATCH_AFTER_TRANSCODE", "false").lower() in ("true", "1", "yes")
    pause_on_uncertain_profile: bool = os.getenv("PAUSE_ON_UNCERTAIN_PROFILE", "true").lower() in ("true", "1", "yes")

    # Plex & Media Server Integration
    plex_url: str = os.getenv("PLEX_URL", "http://localhost:32400")
    plex_token: str = os.getenv("PLEX_TOKEN", "")
    plex_refresh_on_export: bool = True

    # Re-Ripping & Box Set Configuration
    allowed_rerip_series: list[str] = []

    # API / Web Server
    web_host: str = "0.0.0.0"
    web_port: int = 8088
    # Optional shared secret for the API/WebSocket. Empty = auth disabled (legacy behaviour).
    api_token: str = os.getenv("AGRM_API_TOKEN", "")
    # Allow local area network (RFC1918 / loopback) clients without token auth.
    allow_lan_bypass: bool = os.getenv("AGRM_ALLOW_LAN_BYPASS", "true").lower() in ("true", "1", "yes")
    # Browser origins allowed for cross-origin API calls. The bundled dashboard is same-origin
    # and needs none; the defaults only cover the Vite dev server. Override with a
    # comma-separated AGRM_CORS_ORIGINS.
    cors_origins: list[str] = Field(default_factory=lambda: [
        o.strip() for o in os.getenv(
            "AGRM_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",") if o.strip()
    ])


def load_settings() -> AGRMSettings:
    """Loads settings from settings.yaml if present, falling back to defaults/env vars."""
    default_config_dir = _REPO_ROOT / "config" if not os.path.exists("/config") else Path("/config")
    config_dir = Path(os.getenv("AGRM_CONFIG_DIR", str(default_config_dir)))
    yaml_file = config_dir / "settings.yaml"

    data = {}
    if yaml_file.exists():
        try:
            with open(yaml_file, "r") as f:
                data = yaml.safe_load(f) or {}
        except Exception as e:
            print(f"Warning: Failed to parse {yaml_file}: {e}")

    remote_nodes = data.get("remote_transcode_nodes")
    local_cpu_enabled = bool(data.get("local_cpu_enabled", True))
    if "max_concurrent_transcodes" in data:
        data.setdefault("max_gpu_transcodes", data["max_concurrent_transcodes"])
    if "max_cpu_transcodes" not in data:
        data["max_cpu_transcodes"] = _detect_default_cpu_transcodes(
            remote_nodes, local_cpu_enabled=local_cpu_enabled
        )
    data["numa_nodes_count"] = _detect_numa_nodes_count(
        remote_nodes, local_cpu_enabled=local_cpu_enabled
    )

    # Allow local paths when running outside container
    if not os.path.exists("/config"):
        data.setdefault("config_dir", _REPO_ROOT / "config")
        data.setdefault("staging_dir", _REPO_ROOT / "staging")
        data.setdefault("media_dir", _REPO_ROOT / "media")
        data.setdefault("db_path", _REPO_ROOT / "config" / "agrm.db")

    return AGRMSettings(**data)


def save_settings(settings: AGRMSettings) -> None:
    config_dir = Path(settings.config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    yaml_file = config_dir / "settings.yaml"
    with open(yaml_file, "w") as f:
        yaml.safe_dump(settings.model_dump(mode="json"), f)
