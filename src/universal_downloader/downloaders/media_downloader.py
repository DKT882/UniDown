"""Media downloader wrapping yt-dlp (HLS/DASH/streams) and gallery-dl items."""

import asyncio
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ALLOWED_CHUNK_COUNTS, ContentType
from universal_downloader.core.exceptions import (
    ContentUnavailableError,
    DownloadCancelledError,
    DownloadPausedError,
    ExpiredMediaURLError,
    NetworkDisconnectedError,
    RateLimitedError,
    RestrictedContentError,
)
from universal_downloader.downloaders.base import (
    BaseDownloader,
    DownloadResult,
    ProgressCallback,
    ProgressSnapshot,
)
from universal_downloader.downloaders.http_downloader import HttpDownloader
from universal_downloader.models.download import DownloadTask
from universal_downloader.utils.file_utils import sanitize_filename
from universal_downloader.utils.platform_utils import find_executable


class MediaDownloader(BaseDownloader):
    """Downloads media streams via yt-dlp with concurrent fragments and pause/cancel hooks."""

    def __init__(self, config: ConfigManager, http_downloader: HttpDownloader) -> None:
        self._config = config
        self._http_downloader = http_downloader

    async def download(
        self,
        task: DownloadTask,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> DownloadResult:
        if task.resolved_media_url and (
            task.extractor == "gallery_dl"
            or task.content_type
            in {
                ContentType.SINGLE_IMAGE,
                ContentType.GIF,
                ContentType.DOCUMENT,
                ContentType.ARCHIVE,
                ContentType.DIRECT_FILE,
            }
        ):
            return await self._http_downloader.download(
                task, progress_cb, cancel_event, pause_event
            )

        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")
        if pause_event.is_set():
            raise DownloadPausedError("Download paused by user.")

        loop = asyncio.get_running_loop()
        return await asyncio.to_thread(
            self._download_yt_dlp_sync,
            task,
            progress_cb,
            cancel_event,
            pause_event,
            loop,
        )

    def _download_yt_dlp_sync(
        self,
        task: DownloadTask,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
        loop: asyncio.AbstractEventLoop,
    ) -> DownloadResult:
        settings = self._config.settings
        temp_dir = Path(task.temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)
        stem = sanitize_filename(Path(task.filename).stem or task.title, strip_directory=True)

        chunks = task.options.max_chunks or settings.chunks_per_download
        if chunks not in ALLOWED_CHUNK_COUNTS:
            chunks = settings.chunks_per_download

        format_selector = self._build_format_selector(task)
        ffmpeg_exe = find_executable("ffmpeg", settings.ffmpeg_path)
        downloaded_files: list[Path] = []

        def progress_hook(data: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")
            if pause_event.is_set():
                raise DownloadPausedError("Download paused by user.")

            status = data.get("status")
            if status == "downloading":
                dl = int(data.get("downloaded_bytes") or 0)
                total = data.get("total_bytes") or data.get("total_bytes_estimate")
                total_int = int(total) if total else None
                speed = float(data.get("speed") or 0.0)
                eta = int(data.get("eta")) if data.get("eta") is not None else None
                snapshot = ProgressSnapshot(
                    downloaded_bytes=dl,
                    total_bytes=total_int,
                    speed_bps=speed,
                    eta_seconds=eta,
                    active_connections=chunks,
                    status_note=task.status_note,
                )
                loop.call_soon_threadsafe(progress_cb, snapshot)
            elif status == "finished":
                filepath = data.get("filename")
                if filepath:
                    downloaded_files.append(Path(filepath))

        ydl_opts: dict[str, Any] = {
            "format": format_selector,
            "outtmpl": str(temp_dir / f"{stem}.%(ext)s"),
            "paths": {"home": str(temp_dir), "temp": str(temp_dir)},
            "continuedl": True,
            "nopart": False,
            "overwrites": False,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "concurrent_fragment_downloads": chunks,
            "socket_timeout": settings.connection_timeout,
            "retries": 0,  # RetryManager handles retries & network interruption recovery
            "fragment_retries": 3,
            "progress_hooks": [progress_hook],
            "writesubtitles": task.options.download_subtitles,
            "writeautomaticsub": task.options.download_auto_captions,
            "writethumbnail": task.options.download_thumbnail,
        }

        if task.options.subtitle_languages:
            ydl_opts["subtitleslangs"] = task.options.subtitle_languages
        if ffmpeg_exe is not None:
            ydl_opts["ffmpeg_location"] = str(ffmpeg_exe.parent)
            if (
                not task.options.audio_only
                and not task.options.video_only
                and not task.options.keep_original
                and task.options.output_format
                and task.options.output_format.lower() in {"mp4", "mkv", "webm", "mov", "avi"}
            ):
                ydl_opts["merge_output_format"] = task.options.output_format.lower()
        if settings.proxy_url:
            ydl_opts["proxy"] = settings.proxy_url
        if settings.cookies_file and Path(settings.cookies_file).is_file():
            ydl_opts["cookiefile"] = settings.cookies_file
        if task.playlist_index is not None and "instagram.com/" in task.url.lower():
            ydl_opts["noplaylist"] = False
            ydl_opts["playlist_items"] = str(task.playlist_index)
            ydl_opts["ignore_no_formats_error"] = True
        if settings.speed_limit_kbps > 0:
            ydl_opts["ratelimit"] = settings.speed_limit_kbps * 1024

        # Prefer keeping raw streams here so ConversionService can perform explicit
        # MERGING / CONVERTING state transitions with full FFmpeg progress & cancellation!
        if task.options.keep_original or ffmpeg_exe is None:
            ydl_opts["keepvideo"] = False

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(task.url, download=True)
                if info is None:
                    raise ContentUnavailableError("Media could not be downloaded.")
                prepared = Path(ydl.prepare_filename(info))
        except (DownloadCancelledError, DownloadPausedError):
            raise
        except DownloadError as exc:
            raise self._map_download_error(str(exc)) from exc
        except Exception as exc:
            raise self._map_download_error(str(exc)) from exc

        # Identify produced media & auxiliary files inside temp_dir
        primary = prepared
        if not primary.exists():
            # Search for matching media file (e.g. merged container extension)
            candidates = [
                p
                for p in temp_dir.iterdir()
                if p.is_file()
                and not p.name.endswith(
                    (".part", ".ytdl", ".vtt", ".srt", ".ass", ".jpg", ".webp", ".png")
                )
            ]
            if candidates:
                primary = max(candidates, key=lambda p: p.stat().st_size)
            elif downloaded_files and downloaded_files[-1].exists():
                primary = downloaded_files[-1]

        aux = [
            p
            for p in temp_dir.iterdir()
            if p.is_file() and p != primary and not p.name.endswith((".part", ".ytdl"))
        ]
        needs_merge = len(downloaded_files) >= 2 and not primary.exists()
        size = primary.stat().st_size if primary.exists() else None

        return DownloadResult(
            primary_file=primary,
            total_bytes=size,
            auxiliary_files=aux,
            needs_ffmpeg_merge=needs_merge,
            media_files=downloaded_files if len(downloaded_files) >= 2 else None,
        )

    @staticmethod
    def _build_format_selector(task: DownloadTask) -> str:
        opts = task.options
        if opts.source_format_id:
            if opts.video_only or opts.audio_only or opts.source_is_combined:
                return opts.source_format_id
            return f"{opts.source_format_id}+bestaudio/{opts.source_format_id}/best"

        if opts.audio_only or opts.category == "audio":
            return "bestaudio/best"

        if opts.video_only:
            if opts.target_resolution and opts.target_resolution != "best":
                height = opts.target_resolution.rstrip("p")
                return f"bestvideo[height<={height}]/best[height<={height}]"
            return "bestvideo/best"

        if opts.target_resolution and opts.target_resolution != "best":
            height = opts.target_resolution.rstrip("p")
            return (
                f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
                f"/bestvideo+bestaudio/best"
            )
        return "bestvideo+bestaudio/best"

    @staticmethod
    def _map_download_error(msg: str) -> Exception:
        lower = msg.lower()
        if "429" in lower or "rate limit" in lower or "too many requests" in lower:
            return RateLimitedError(details=msg)
        if "403" in lower or "410" in lower or "expired" in lower:
            return ExpiredMediaURLError(
                "Media URL expired or forbidden; re-extracting source URL.", details=msg
            )
        if any(k in lower for k in ("drm", "private", "login", "sign in", "cookies")):
            return RestrictedContentError(
                "This content is private, requires login, or is DRM-protected.", details=msg
            )
        if any(
            k in lower
            for k in ("timed out", "connection", "network", "getaddrinfo", "reset by peer", "eof")
        ):
            return NetworkDisconnectedError("Network interruption during download.", details=msg)
        return ContentUnavailableError("Download failed because media is unavailable.", details=msg)
