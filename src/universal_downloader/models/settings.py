"""Pydantic settings model with strict validation."""

from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from universal_downloader.core.constants import (
    ALLOWED_CHUNK_COUNTS,
    AUDIO_BITRATES,
    AUDIO_FORMATS,
    DEFAULT_CHUNKS_PER_DOWNLOAD,
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    DEFAULT_MAX_CONCURRENT_DOWNLOADS,
    DEFAULT_RETRY_ATTEMPTS,
    VIDEO_RESOLUTIONS,
    DuplicatePolicy,
    FallbackPreference,
    ThemeMode,
)
from universal_downloader.utils.platform_utils import get_default_download_dir, get_default_temp_dir


class AppSettings(BaseModel):
    """Validated user configuration persisted in SQLite."""

    # General
    theme: ThemeMode = ThemeMode.SYSTEM
    glass_effect: bool = True
    animations_enabled: bool = True
    custom_background_path: str = ""
    default_download_dir: str = Field(
        default_factory=lambda: str(get_default_download_dir())
    )
    auto_categorize: bool = True
    clipboard_monitoring: bool = False
    desktop_notifications: bool = True
    notify_on_complete: bool = True
    notify_on_failed: bool = True
    auto_check_updates: bool = True
    start_minimized: bool = False
    minimize_to_tray: bool = False
    filename_template: str = "{title}"
    duplicate_policy: DuplicatePolicy = DuplicatePolicy.RENAME
    create_playlist_folders: bool = True

    # Download settings
    max_concurrent_downloads: int = Field(
        default=DEFAULT_MAX_CONCURRENT_DOWNLOADS, ge=1, le=8
    )
    chunks_per_download: int = Field(default=DEFAULT_CHUNKS_PER_DOWNLOAD)
    speed_limit_kbps: int = Field(default=0, ge=0, le=1_000_000)  # 0 = unlimited
    default_video_quality: str = "best"
    default_audio_format: str = "mp3"
    default_audio_bitrate: str = "192"
    max_retries: int = Field(default=DEFAULT_RETRY_ATTEMPTS, ge=0, le=20)
    connection_timeout: float = Field(
        default=DEFAULT_CONNECT_TIMEOUT_SECONDS, ge=5.0, le=120.0
    )
    auto_resume_on_startup: bool = True
    quality_fallback: FallbackPreference = FallbackPreference.CLOSEST_LOWER

    # Advanced
    ffmpeg_path: str = ""
    proxy_url: str = ""
    cookies_file: str = ""
    temp_dir: str = Field(default_factory=lambda: str(get_default_temp_dir()))
    log_level: str = "INFO"

    @field_validator("chunks_per_download")
    @classmethod
    def validate_chunks(cls, value: int) -> int:
        if value not in ALLOWED_CHUNK_COUNTS:
            raise ValueError(f"chunks_per_download must be one of {ALLOWED_CHUNK_COUNTS}")
        return value

    @field_validator("default_video_quality")
    @classmethod
    def validate_video_quality(cls, value: str) -> str:
        if value not in VIDEO_RESOLUTIONS:
            raise ValueError(f"Unsupported default video quality: {value}")
        return value

    @field_validator("default_audio_format")
    @classmethod
    def validate_audio_format(cls, value: str) -> str:
        if value not in AUDIO_FORMATS:
            raise ValueError(f"Unsupported audio format: {value}")
        return value

    @field_validator("default_audio_bitrate")
    @classmethod
    def validate_audio_bitrate(cls, value: str) -> str:
        if value not in AUDIO_BITRATES:
            raise ValueError(f"Unsupported audio bitrate: {value}")
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("log_level must be DEBUG, INFO, WARNING, or ERROR")
        return upper

    @field_validator("proxy_url")
    @classmethod
    def validate_proxy_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        if not cleaned.startswith(("http://", "https://", "socks5://", "socks5h://")):
            raise ValueError("Proxy URL must start with http://, https://, or socks5://")
        return cleaned

    @field_validator("cookies_file")
    @classmethod
    def validate_cookies_file(cls, value: str) -> str:
        return value.strip()

    @field_validator("custom_background_path")
    @classmethod
    def validate_custom_background_path(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        return str(Path(cleaned).expanduser())

    @field_validator("default_download_dir", "temp_dir")
    @classmethod
    def validate_directory_string(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Directory path cannot be empty")
        return str(Path(cleaned).expanduser())

