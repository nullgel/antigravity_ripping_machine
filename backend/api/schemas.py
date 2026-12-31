from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator

from backend.core.ai_snapshot import (
    format_ai_snapshot_summary,
    parse_ai_match_snapshot,
    track_differs_from_ai_snapshot,
)


class DriveInfo(BaseModel):
    device_path: str
    sg_device: Optional[str] = None
    model: str = "Optical Drive"
    vendor: Optional[str] = None
    serial_number: Optional[str] = None
    firmware_revision: Optional[str] = None
    state: str
    disc_label: Optional[str] = None
    disc_type: Optional[str] = None
    is_locked: bool = False
    active_job_id: Optional[str] = None
    can_close_tray: bool = True
    already_ripped: bool = False
    already_ripped_info: Optional[dict] = None
    tower_slot: Optional[int] = None
    tray_label: Optional[str] = None
    tray_color: Optional[str] = None
    last_error: Optional[str] = None
    retry_selected_titles: Optional[list[int]] = None
    retry_title_backend: Optional[str] = None
    active_profile: Optional[str] = None
    profile_override: Optional[str] = None
    profile_confirmed: bool = True
    read_speed_multiplier: Optional[float] = None
    read_speed_mb: Optional[float] = None
    capabilities: list[str] = Field(default_factory=list)


class DriveStatusResponse(BaseModel):
    state: str
    disc_label: Optional[str] = None
    disc_type: Optional[str] = None
    device_path: str
    sg_device: Optional[str] = None
    model: Optional[str] = "Optical Drive"
    serial_number: Optional[str] = None
    firmware_revision: Optional[str] = None
    is_locked: bool = False
    can_close_tray: bool = True
    already_ripped: bool = False
    already_ripped_info: Optional[dict] = None
    active_profile: Optional[str] = None
    profile_override: Optional[str] = None
    profile_confirmed: bool = True
    tower_slot: Optional[int] = None
    tray_label: Optional[str] = None
    tray_color: Optional[str] = None
    last_error: Optional[str] = None
    retry_selected_titles: Optional[list[int]] = None
    retry_title_backend: Optional[str] = None
    active_profile: Optional[str] = None
    profile_override: Optional[str] = None
    read_speed_multiplier: Optional[float] = None
    read_speed_mb: Optional[float] = None
    capabilities: list[str] = Field(default_factory=list)


class DriveActionRequest(BaseModel):
    device_path: Optional[str] = None
    force: bool = False
    selected_titles: Optional[list[int]] = None
    title_backend: Optional[str] = None


class DriveRecentJob(BaseModel):
    id: str
    disc_label: Optional[str] = None
    disc_type: Optional[str] = None
    status: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error_message: Optional[str] = None
    read_speed_mult: Optional[float] = None
    read_speed_mb: Optional[float] = None
    duration_seconds: Optional[float] = None


class DriveStatsResponse(BaseModel):
    device_path: str
    model: Optional[str] = None
    serial_number: Optional[str] = None
    firmware_revision: Optional[str] = None
    vendor: Optional[str] = None
    tower_slot: Optional[int] = None
    tray_label: Optional[str] = None
    state: Optional[str] = None
    current_disc_label: Optional[str] = None
    current_read_speed_mult: Optional[float] = None
    current_read_speed_mb: Optional[float] = None
    total_rips: int = 0
    successful_rips: int = 0
    failed_rips: int = 0
    cancelled_rips: int = 0
    success_rate_pct: float = 0.0
    total_tracks_ripped: int = 0
    total_rip_seconds: float = 0.0
    max_speed_mult: Optional[float] = None
    max_speed_mb: Optional[float] = None
    avg_speed_mult: Optional[float] = None
    avg_speed_mb: Optional[float] = None
    last_ripped_disc: Optional[str] = None
    last_ripped_at: Optional[str] = None
    last_error: Optional[str] = None
    recent_jobs: list[DriveRecentJob] = Field(default_factory=list)


class DriveProfileOverrideRequest(BaseModel):
    device_path: str
    profile_id: Optional[str] = "auto"


class DriveLabelUpdateRequest(BaseModel):
    device_path: str
    tray_label: Optional[str] = Field(None, max_length=2, description="Any 1 or 2 characters for the drive tray label, or empty to reset to default")


class TrackResponse(BaseModel):
    id: str
    job_id: str
    track_index: int
    duration_seconds: int
    raw_filename: str
    status: str
    canonical_show: Optional[str] = None
    canonical_season: Optional[int] = None
    canonical_episode: Optional[int] = None
    canonical_title: Optional[str] = None
    second_episode: Optional[int] = None
    second_title: Optional[str] = None
    media_type: Optional[str] = "tv"
    year: Optional[int] = None
    confidence: float = 0.0
    reasoning: Optional[str] = None
    thumbnail_path: Optional[str] = None
    thumbnails: Optional[list[str]] = None
    created_at: Optional[str] = None
    disc_label: Optional[str] = None
    disc_type: Optional[str] = None
    job_status: Optional[str] = None
    active_profile: Optional[str] = None
    profile_name: Optional[str] = None
    encoder_type: Optional[str] = None
    file_size_bytes: Optional[int] = None
    is_salvaged: bool = False
    frames_checked: bool = False
    anomalies_scanned: bool = False
    playback_anomalies_count: int = 0
    playback_anomalies_summary: Optional[str] = None
    first_anomaly_seek_sec: Optional[int] = None
    ai_matched: bool = False
    chapter_count: Optional[int] = None
    audio_summary: Optional[str] = None
    audio_channels: Optional[int] = None
    audio_track_count: Optional[int] = None
    subtitle_count: Optional[int] = None
    video_resolution: Optional[str] = None
    source_file: Optional[str] = None
    has_ai_snapshot: bool = False
    can_revert_ai_match: bool = False
    ai_snapshot_summary: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _populate_ai_snapshot_fields(cls, data):
        if isinstance(data, dict) and "ai_match_snapshot" in data:
            data = dict(data)
            snap = parse_ai_match_snapshot(data.get("ai_match_snapshot"))
            if snap is not None:
                data["has_ai_snapshot"] = True
                data["can_revert_ai_match"] = track_differs_from_ai_snapshot(data)
                data["ai_snapshot_summary"] = format_ai_snapshot_summary(snap)
        return data

    @field_validator("is_salvaged", "ai_matched", "frames_checked", mode="before")
    @classmethod
    def _coerce_bool_flags(cls, v):
        return bool(v)


class TrackFramesCheckedRequest(BaseModel):
    checked: bool = True


class JobResponse(BaseModel):
    id: str
    disc_label: Optional[str] = None
    disc_type: Optional[str] = None
    optical_device: str
    status: str
    progress: float = 0.0
    eta_seconds: int = 0
    track_eta: Optional[int] = None
    disc_eta: Optional[int] = None
    total_eta: Optional[int] = None
    tracks_progress: Optional[list[float]] = None
    tracks_eta: Optional[list[int]] = None
    tracks_duration: Optional[list[int]] = None
    tracks_weight: Optional[list[float]] = None
    tracks_resolution: Optional[list[Optional[str]]] = None
    tracks_size_bytes: Optional[list[int]] = None
    tracks_id: Optional[list[str]] = None
    tracks_filename: Optional[list[str]] = None
    tracks_ignored: Optional[list[bool]] = None
    fps: Optional[float] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error_message: Optional[str] = None
    tracks: list[TrackResponse] = []
    active_profile: Optional[str] = None
    profile_name: Optional[str] = None
    encoder_type: Optional[str] = None
    read_speed_multiplier: Optional[float] = None
    read_speed_mb: Optional[float] = None
    preview_thumbnails: Optional[list[str]] = None
    triage_reasoning: Optional[str] = None
    suggested_profile: Optional[str] = None


class ConfirmTranscodeProfileRequest(BaseModel):
    job_id: str
    profile_id: str


class ApprovalRequest(BaseModel):
    track_id: str
    show_title: Optional[str] = None
    season: Optional[int] = None
    episode: Optional[int] = None
    episode_title: Optional[str] = None
    second_episode: Optional[int] = None
    second_title: Optional[str] = None
    media_type: Optional[str] = None
    year: Optional[int] = None
    overwrite_existing: bool = False
    ignore_plex_ordering_mismatch: bool = False


class TrackUpdateRequest(BaseModel):
    track_id: str
    media_type: Optional[str] = None
    show_title: Optional[str] = None
    season: Optional[int] = None
    episode: Optional[int] = None
    episode_title: Optional[str] = None
    year: Optional[int] = None
    second_episode: Optional[int] = None
    second_title: Optional[str] = None


class DiscardTrackRequest(BaseModel):
    track_id: str


class IgnoreTranscodeTrackRequest(BaseModel):
    track_id: str
    job_id: Optional[str] = None
    reason: Optional[str] = None


class SettingsUpdateRequest(BaseModel):
    gemini_api_key: Optional[str] = None
    gemini_model: Optional[str] = None
    tmdb_api_key: Optional[str] = None
    auto_rip_on_insert: Optional[bool] = None
    auto_eject_on_finish: Optional[bool] = None
    auto_eject_already_ripped: Optional[bool] = None
    plex_url: Optional[str] = None
    plex_token: Optional[str] = None
    auto_export_threshold: Optional[float] = None
    review_mode: Optional[bool] = None
    transcode_enabled: Optional[bool] = None
    quality_profile: Optional[str] = None
    handbrake_preset: Optional[str] = None
    encoder_type: Optional[str] = None
    handbrake_quality: Optional[int] = None
    video_quality: Optional[int] = None
    audio_passthrough: Optional[bool] = None
    include_commentary_tracks: Optional[bool] = None
    makemkv_key: Optional[str] = None
    makemkv_sdf_stop: Optional[str] = None
    plex_refresh_on_export: Optional[bool] = None
    min_title_length_seconds: Optional[int] = None
    max_concurrent_transcodes: Optional[int] = None
    max_cpu_transcodes: Optional[int] = None
    max_gpu_transcodes: Optional[int] = None
    local_cpu_enabled: Optional[bool] = None
    remote_transcode_nodes: Optional[list[dict]] = None
    local_cpu_threads: Optional[int] = None
    local_cpu_encopts: Optional[str] = None
    local_cpu_nice: Optional[int] = None
    cluster_thermal_guard_enabled: Optional[bool] = None
    cluster_thermal_pause_c: Optional[int] = None
    cluster_thermal_resume_c: Optional[int] = None
    exclude_extras: Optional[bool] = None
    skip_play_all_tracks: Optional[bool] = None
    pre_transcode_ai_triage: Optional[bool] = None
    auto_ai_match_after_transcode: Optional[bool] = None
    pause_on_uncertain_profile: Optional[bool] = None
    allowed_rerip_series: Optional[list[str]] = None
    max_read_speed: Optional[int] = None
    drive_labels: Optional[dict[str, str]] = None
    drive_order: Optional[list[str]] = None

    # Unknown keys (e.g. the dashboard echoing read-only settings back) are ignored rather than
    # blindly applied to the live settings object.
    model_config = {"extra": "ignore"}


class DriveOrderUpdateRequest(BaseModel):
    order: list[str] = Field(default_factory=list)


class QualityProfileItem(BaseModel):
    id: str
    name: str
    description: str
    media_type: str
    content_type: str
    encoder_type: str
    encoder: Optional[str] = None
    quality: Optional[int] = None
    encoder_tune: Optional[str] = None
    detelecine: Optional[bool] = None
    audio_mode: Optional[str] = None
    estimated_size_per_hour_mb: Optional[int] = None
    icon: str = "film"
    is_auto: bool = False


class AllowReripRequest(BaseModel):
    series: list[str]
    allowed: bool = True


class ResetSeriesHistoryRequest(BaseModel):
    series: str


class RippedSeriesInfo(BaseModel):
    show_title: str
    disc_count: int
    track_count: int
    seasons: list[int]
    last_ripped_at: Optional[str] = None
    allowed_rerip: bool = False


class ReidentifyRequest(BaseModel):
    track_id: Optional[str] = None
    disc_label: Optional[str] = None
    job_id: Optional[str] = None
    use_ai: bool = False
    only_unmatched: Optional[bool] = None
    season_override: Optional[int] = None


class RevertAiMatchRequest(BaseModel):
    track_id: Optional[str] = None
    job_id: Optional[str] = None
    disc_label: Optional[str] = None


class BulkAssignRequest(BaseModel):
    disc_label: Optional[str] = None
    job_id: Optional[str] = None
    track_ids: Optional[list[str]] = None
    show_title: Optional[str] = None
    season: Optional[int] = None
    start_episode: int = 1
    media_type: Optional[str] = None
    year: Optional[int] = None


class BulkApproveRequest(BaseModel):
    disc_label: Optional[str] = None
    job_id: Optional[str] = None
    track_ids: Optional[list[str]] = None
    overwrite_existing: bool = False
    overwrite_track_ids: Optional[list[str]] = None
    skip_existing: bool = False
    ignore_plex_ordering_mismatch: bool = False


class PlexShowOrderingUpdateRequest(BaseModel):
    rating_key: str
    ordering: str = "tmdbAiring"
    refresh_metadata: bool = True


class SeriesTrackerShowRequest(BaseModel):
    show_title: str
    year: Optional[int] = None


class StorageFileItem(BaseModel):
    name: str
    relative_path: str
    size_bytes: int
    size_formatted: str
    modified_at: str
    is_dir: bool = False
    cleanup_status: Optional[str] = None
    cleanable: bool = False


class StorageFolderInfo(BaseModel):
    id: str
    name: str
    description: str
    path: str
    exists: bool
    total_size_bytes: int
    total_size_formatted: str
    file_count: int
    purgeable: bool = False
    cleanable_file_count: int = 0
    cleanable_size_bytes: int = 0
    cleanable_size_formatted: str = "0 B"
    files: list[StorageFileItem] = []


class StorageOverviewResponse(BaseModel):
    folders: list[StorageFolderInfo]


class StoragePurgeFolderRequest(BaseModel):
    folder_id: str


class StorageCleanupRequest(BaseModel):
    folder_id: Optional[str] = None


class StorageDeleteFileRequest(BaseModel):
    folder_id: str
    relative_path: str


class GeminiModelItem(BaseModel):
    id: str
    name: str
    display_name: str
    description: Optional[str] = None
    is_recommended: bool = False


class ChapterInfo(BaseModel):
    index: int
    title: str
    start_seconds: float
    end_seconds: float
    start_time: str
    end_time: str
    duration_seconds: float
    duration_display: str


class SplitSegment(BaseModel):
    start_chapter: int
    end_chapter: int
    start_time: str
    end_time: str
    duration_seconds: Optional[float] = None
    duration_display: Optional[str] = None
    canonical_season: int = 1
    canonical_episode: int = 1
    canonical_title: str
    second_episode: Optional[int] = None
    second_title: Optional[str] = None


class TrackChaptersResponse(BaseModel):
    track_id: str
    job_id: str
    disc_label: Optional[str] = None
    canonical_show: Optional[str] = None
    canonical_season: Optional[int] = None
    canonical_episode: Optional[int] = None
    canonical_title: Optional[str] = None
    duration_seconds: int
    duration_display: str
    total_chapters: int
    chapters: list[ChapterInfo]
    preliminary_splits: list[SplitSegment]
    is_boxset_matched: bool = False


class SplitTrackRequest(BaseModel):
    segments: list[SplitSegment]


class SplitTrackResponse(BaseModel):
    status: str = "ok"
    original_track_id: str
    split_count: int
    created_tracks: list[dict]


class ClusterGpuInfo(BaseModel):
    gpu: Optional[str] = None
    utilization: Optional[int] = None
    encoder_utilization: Optional[int] = None
    temp: Optional[int] = None
    memory_used: Optional[int] = None
    memory_total: Optional[int] = None


class ClusterNodeStatus(BaseModel):
    id: str
    name: str
    host: str
    hostname: Optional[str] = None
    role: str = "worker"
    enabled: bool = True
    online: bool = False
    status: str = "offline"
    model: Optional[str] = None
    cores: Optional[int] = None
    utilization: Optional[int] = None
    temp: Optional[int] = None
    load_1m: Optional[float] = None
    load_5m: Optional[float] = None
    load_15m: Optional[float] = None
    memory_used_gb: Optional[float] = None
    memory_total_gb: Optional[float] = None
    slots: int = 1
    active_encodes: int = 0
    encopts: Optional[str] = None
    cpu_limit: Optional[float] = None
    x265_threads: Optional[int] = None
    nice_level: int = 0
    thermal_paused: bool = False
    thermal_cpu_limit: Optional[float] = None
    gpu: Optional[ClusterGpuInfo] = None
    error: Optional[str] = None


class ClusterTelemetryResponse(BaseModel):
    updated_at: str
    nodes: list[ClusterNodeStatus]


class ClusterNodeToggleRequest(BaseModel):
    node_id: str
    enabled: bool


class TmdbKeyTestRequest(BaseModel):
    api_key: Optional[str] = None


class TmdbKeyTestResponse(BaseModel):
    valid: bool
    auth_type: Optional[str] = None
    message: str





