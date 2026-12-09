"""Playlist and gallery collection models."""

from pydantic import BaseModel, Field

from universal_downloader.core.constants import ContentType
from universal_downloader.models.media import MediaMetadata


class PlaylistItem(BaseModel):
    """Single item inside a playlist or image gallery."""

    index: int
    url: str
    title: str
    duration_seconds: float | None = None
    thumbnail_url: str | None = None
    uploader: str | None = None
    is_available: bool = True
    unavailable_reason: str | None = None
    selected: bool = True
    # Optional per-item overrides; None means inherit global playlist preference
    override_format: str | None = None
    override_quality: str | None = None
    override_category: str | None = None
    metadata: MediaMetadata | None = None


class PlaylistInfo(BaseModel):
    """Normalized playlist or gallery collection metadata."""

    url: str
    extractor: str
    platform: str
    content_type: ContentType = ContentType.PLAYLIST
    title: str
    uploader: str | None = None
    thumbnail_url: str | None = None
    item_count: int
    estimated_total_bytes: int | None = None
    items: list[PlaylistItem] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    """Top-level result returned by AnalysisService."""

    url: str
    extractor: str
    is_collection: bool = False
    media: MediaMetadata | None = None
    playlist: PlaylistInfo | None = None

