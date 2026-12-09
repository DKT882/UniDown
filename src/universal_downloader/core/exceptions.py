"""Structured exception hierarchy with user-friendly messages and diagnostic codes."""


class DownloaderError(Exception):
    """Base exception for all Universal Downloader errors."""

    code: str = "UNKNOWN_ERROR"

    def __init__(
        self,
        user_message: str,
        *,
        code: str | None = None,
        details: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        if code is not None:
            self.code = code
        self.details = details or user_message


class InvalidURLError(DownloaderError):
    code = "INVALID_URL"


class UnsupportedURLError(DownloaderError):
    code = "UNSUPPORTED_URL"


class RestrictedContentError(DownloaderError):
    code = "RESTRICTED_CONTENT"


class ContentUnavailableError(DownloaderError):
    code = "CONTENT_UNAVAILABLE"


class AnalysisCancelledError(DownloaderError):
    code = "ANALYSIS_CANCELLED"


class NetworkDisconnectedError(DownloaderError):
    code = "NETWORK_DISCONNECTED"


class RateLimitedError(DownloaderError):
    code = "RATE_LIMITED"

    def __init__(
        self,
        user_message: str = "The server is rate limiting requests. Retrying shortly.",
        *,
        retry_after: float | None = None,
        details: str | None = None,
    ) -> None:
        super().__init__(user_message, details=details)
        self.retry_after = retry_after


class ExpiredMediaURLError(DownloaderError):
    code = "EXPIRED_MEDIA_URL"


class InsufficientDiskSpaceError(DownloaderError):
    code = "INSUFFICIENT_DISK_SPACE"


class FileIntegrityError(DownloaderError):
    code = "FILE_INTEGRITY_FAILED"


class FFmpegUnavailableError(DownloaderError):
    code = "FFMPEG_UNAVAILABLE"


class ConversionError(DownloaderError):
    code = "CONVERSION_FAILED"


class InvalidStateTransitionError(DownloaderError):
    code = "INVALID_STATE_TRANSITION"


class DownloadCancelledError(DownloaderError):
    code = "DOWNLOAD_CANCELLED"


class DownloadPausedError(DownloaderError):
    code = "DOWNLOAD_PAUSED"


class UnsafePathError(DownloaderError):
    code = "UNSAFE_PATH"

