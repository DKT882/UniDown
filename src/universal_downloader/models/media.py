"""Media metadata and format selection models."""

from pydantic import BaseModel, Field

from universal_downloader.core.constants import ContentType


class FormatOption(BaseModel):
    """Represents a real format/stream reported by an extractor or server."""

    format_id: str
    ext: str
    quality_label: str
    resolution: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    video_bitrate_kbps: float | None = None
    audio_bitrate_kbps: float | None = None
    filesize_bytes: int | None = None
    filesize_is_estimate: bool = False
    has_video: bool = False
    has_audio: bool = False
    protocol: str | None = None
    media_url: str | None = None
    is_audio_only: bool = False
    is_video_only: bool = False

    @property
    def display_size(self) -> str:
        if self.filesize_bytes is None or self.filesize_bytes <= 0:
            return "Unknown size"
        prefix = "~" if self.filesize_is_estimate else ""
        size = float(self.filesize_bytes)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024.0:
                return f"{prefix}{size:.1f} {unit}" if unit != "B" else f"{prefix}{int(size)} B"
            size /= 1024.0
        return f"{prefix}{size:.1f} PB"


class SubtitleTrack(BaseModel):
    """Available subtitle or automatic caption track."""

    language: str
    language_name: str = ""
    ext: str = "vtt"
    is_auto_generated: bool = False
    url: str | None = None


class MediaMetadata(BaseModel):
    """Normalized metadata for a single analyzed URL or playlist entry."""

    url: str
    extractor: str
    platform: str
    content_type: ContentType
    title: str
    description: str | None = None
    uploader: str | None = None
    duration_seconds: float | None = None
    thumbnail_url: str | None = None
    original_ext: str | None = None
    formats: list[FormatOption] = Field(default_factory=list)
    subtitles: list[SubtitleTrack] = Field(default_factory=list)
    available_resolutions: list[str] = Field(default_factory=list)
    supports_range: bool = False
    etag: str | None = None
    last_modified: str | None = None
    content_length: int | None = None
    direct_url: str | None = None
    filename_hint: str | None = None
    is_live: bool = False
    extra: dict[str, object] = Field(default_factory=dict)

    @property
    def has_subtitles(self) -> bool:
        return any(not s.is_auto_generated for s in self.subtitles)

    @property
    def has_auto_captions(self) -> bool:
        return any(s.is_auto_generated for s in self.subtitles)

