"""Download task, options, and chunk persistence models."""

from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from universal_downloader.core.constants import ContentType, DownloadStatus


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class DownloadOptions(BaseModel):
    """User-selected download & post-processing options for a task."""

    category: str = "original"  # video | audio | image | original
    output_format: str | None = None  # e.g. mp4, mp3, png, or None for original
    target_resolution: str | None = None  # e.g. 1080p, best
    audio_bitrate: str | None = None  # e.g. 192, best
    source_format_id: str | None = None
    source_is_combined: bool = False
    download_thumbnail: bool = False
    download_subtitles: bool = False
    download_auto_captions: bool = False
    embed_subtitles: bool = False
    subtitle_languages: list[str] = Field(default_factory=list)
    video_only: bool = False
    audio_only: bool = False
    keep_original: bool = False
    max_chunks: int | None = None
    source_bitrate_kbps: float | None = None


class ChunkRecord(BaseModel):
    """Persistent byte-range chunk state."""

    task_id: str
    chunk_index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int = 0
    part_path: str
    status: str = "pending"  # pending | downloading | completed | failed

    @property
    def total_bytes(self) -> int:
        return (self.end_byte - self.start_byte) + 1

    @property
    def is_complete(self) -> bool:
        return self.status == "completed" and self.downloaded_bytes >= self.total_bytes


class DownloadTask(BaseModel):
    """Persistent representation of a single download task."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    url: str
    extractor: str
    content_type: ContentType
    title: str
    platform: str
    thumbnail_url: str | None = None
    selected_format: str | None = None
    selected_quality: str | None = None
    options: DownloadOptions = Field(default_factory=DownloadOptions)
    destination_dir: str
    destination_path: str | None = None
    temp_dir: str
    filename: str
    status: DownloadStatus = DownloadStatus.QUEUED
    total_bytes: int | None = None
    downloaded_bytes: int = 0
    progress_percent: float = 0.0
    speed_bps: float = 0.0
    eta_seconds: int | None = None
    active_connections: int = 0
    supports_resume: bool = False
    etag: str | None = None
    last_modified: str | None = None
    resolved_media_url: str | None = None
    media_url_expires_at: str | None = None
    playlist_id: str | None = None
    playlist_index: int | None = None
    queue_order: int = 0
    retry_count: int = 0
    status_note: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    error_details: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    completed_at: str | None = None

