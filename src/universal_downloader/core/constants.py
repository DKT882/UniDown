"""Application-wide constants and enumerations."""

from enum import StrEnum

APP_NAME = "Universal Downloader"
APP_IDENTIFIER = "universal-downloader"
APP_VERSION = "1.0.07"
GITHUB_REPO = "DKT882/UniDown"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"

DEFAULT_MAX_CONCURRENT_DOWNLOADS = 2
DEFAULT_CHUNKS_PER_DOWNLOAD = 4
ALLOWED_CHUNK_COUNTS = (1, 2, 4, 8, 16)
DEFAULT_CONNECT_TIMEOUT_SECONDS = 20.0
DEFAULT_READ_TIMEOUT_SECONDS = 60.0
MIN_MULTIPART_SIZE_BYTES = 512 * 1024  # 512 KiB
STREAM_CHUNK_SIZE_BYTES = 64 * 1024  # 64 KiB
PROGRESS_FLUSH_INTERVAL_BYTES = 256 * 1024  # 256 KiB
UI_PROGRESS_THROTTLE_SECONDS = 0.1

DEFAULT_RETRY_ATTEMPTS = 5
DEFAULT_RETRY_BASE_DELAY = 2.0
DEFAULT_RETRY_MAX_DELAY = 60.0
NETWORK_CHECK_INTERVAL_SECONDS = 5.0

VIDEO_FORMATS = ("mp4", "webm", "mkv", "mov", "avi")
VIDEO_RESOLUTIONS = (
    "best",
    "4320p",  # 8K
    "2160p",  # 4K
    "1440p",
    "1080p",
    "720p",
    "480p",
    "360p",
    "240p",
    "144p",
)
RESOLUTION_LABELS = {
    "best": "Best available quality",
    "4320p": "8K (4320p)",
    "2160p": "4K (2160p)",
    "1440p": "1440p (QHD)",
    "1080p": "1080p (Full HD)",
    "720p": "720p (HD)",
    "480p": "480p (SD)",
    "360p": "360p",
    "240p": "240p",
    "144p": "144p",
}

AUDIO_FORMATS = ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus")
AUDIO_BITRATES = ("best", "320", "256", "192", "128", "96", "64")

IMAGE_FORMATS = ("original", "jpg", "jpeg", "png", "webp", "gif", "bmp")

CATEGORY_FOLDERS = {
    "video": "Videos",
    "audio": "Audio",
    "image": "Images",
    "gif": "Images",
    "gallery": "Images",
    "document": "Documents",
    "playlist": "Playlists",
    "archive": "Archives",
    "other": "Others",
}

ARCHIVE_EXTENSIONS = frozenset({".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"})
DOCUMENT_EXTENSIONS = frozenset(
    {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".epub", ".rtf"}
)
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".svg", ".tiff"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".webm", ".mkv", ".mov", ".avi", ".flv", ".m4v", ".ts"})
AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma"})


class DownloadStatus(StrEnum):
    """Explicit download state machine states."""

    QUEUED = "QUEUED"
    ANALYZING = "ANALYZING"
    DOWNLOADING = "DOWNLOADING"
    PAUSED = "PAUSED"
    WAITING_FOR_NETWORK = "WAITING_FOR_NETWORK"
    RETRYING = "RETRYING"
    MERGING = "MERGING"
    CONVERTING = "CONVERTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


ACTIVE_DOWNLOAD_STATUSES = frozenset(
    {
        DownloadStatus.ANALYZING,
        DownloadStatus.DOWNLOADING,
        DownloadStatus.RETRYING,
        DownloadStatus.MERGING,
        DownloadStatus.CONVERTING,
        DownloadStatus.VERIFYING,
    }
)

RESUMABLE_ON_RESTART_STATUSES = frozenset(
    {
        DownloadStatus.QUEUED,
        DownloadStatus.ANALYZING,
        DownloadStatus.DOWNLOADING,
        DownloadStatus.WAITING_FOR_NETWORK,
        DownloadStatus.RETRYING,
        DownloadStatus.PAUSED,
    }
)


class ContentType(StrEnum):
    """Detected media or file content classification."""

    SINGLE_VIDEO = "video"
    SINGLE_AUDIO = "audio"
    SINGLE_IMAGE = "image"
    GIF = "gif"
    GALLERY = "gallery"
    PLAYLIST = "playlist"
    DOCUMENT = "document"
    ARCHIVE = "archive"
    DIRECT_FILE = "other"
    MEDIA_STREAM = "stream"
    UNSUPPORTED = "unsupported"


class DuplicatePolicy(StrEnum):
    """How to handle duplicate destination filenames."""

    RENAME = "rename"
    SKIP = "skip"
    ASK = "ask"


class ThemeMode(StrEnum):
    """Application theme options."""

    LIGHT = "light"
    DARK = "dark"
    SYSTEM = "system"


class FallbackPreference(StrEnum):
    """Quality fallback strategy when preferred resolution is unavailable."""

    CLOSEST_LOWER = "closest_lower"
    CLOSEST_ANY = "closest_any"
    ASK_USER = "ask_user"

