"""yt-dlp extractor integration with metadata normalization and playlist support."""

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError

from universal_downloader.core.constants import ContentType
from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    ContentUnavailableError,
    NetworkDisconnectedError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.extractors.instagram_utils import clean_instagram_url, is_instagram_url
from universal_downloader.models.media import FormatOption, MediaMetadata, SubtitleTrack
from universal_downloader.models.playlist import AnalysisResult, PlaylistInfo, PlaylistItem
from universal_downloader.utils.file_utils import sanitize_filename
from universal_downloader.utils.validators import extract_domain


class YtDlpExtractor(BaseExtractor):
    """Extracts single media, streams, and playlists using yt-dlp."""

    name = "yt_dlp"
    priority = 100

    def __init__(self) -> None:
        self._ie_cache: tuple[Any, ...] | None = None

    def can_handle(self, url: str) -> bool:
        """Return True if a non-generic yt-dlp extractor recognizes this URL."""
        try:
            if self._ie_cache is None:
                self._ie_cache = tuple(
                    ie
                    for ie in yt_dlp.extractor.gen_extractors()
                    if getattr(ie, "IE_NAME", "") != "generic"
                )
            return any(ie.suitable(url) for ie in self._ie_cache)
        except Exception:
            return False

    async def analyze(
        self,
        url: str,
        *,
        cancel_event: asyncio.Event | None = None,
        proxy_url: str = "",
        timeout: float = 20.0,
        cookies_file: str = "",
    ) -> AnalysisResult:
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")

        info = await asyncio.to_thread(
            self._extract_sync, url, cancel_event, proxy_url, timeout, cookies_file
        )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")

        if info is None:
            raise ContentUnavailableError("No metadata returned for this URL.")

        return self.normalize_info(url, info)

    def _extract_sync(
        self,
        url: str,
        cancel_event: asyncio.Event | None,
        proxy_url: str,
        timeout: float,
        cookies_file: str = "",
    ) -> dict[str, Any]:
        clean_url = clean_instagram_url(url)
        is_instagram = is_instagram_url(clean_url)
        ydl_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "ignoreerrors": True,
            "ignore_no_formats_error": is_instagram,
            "extract_flat": "in_playlist",
            "socket_timeout": timeout,
            "noplaylist": False,
        }
        if proxy_url:
            ydl_opts["proxy"] = proxy_url
        if cookies_file and Path(cookies_file).is_file():
            ydl_opts["cookiefile"] = cookies_file

        captured_errors: list[str] = []

        class _SilentLogger:
            def debug(self, msg: str) -> None:
                if cancel_event and cancel_event.is_set():
                    raise AnalysisCancelledError("URL analysis was cancelled.")

            def warning(self, msg: str) -> None:
                pass

            def error(self, msg: str) -> None:
                if is_instagram and (
                    "no video formats found" in msg.lower()
                    or "no video in this post" in msg.lower()
                ):
                    return
                captured_errors.append(msg)

        ydl_opts["logger"] = _SilentLogger()

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=False)
        except AnalysisCancelledError:
            raise
        except DownloadError as exc:
            raise self._map_ydl_error(str(exc)) from exc
        except Exception as exc:
            raise self._map_ydl_error(str(exc)) from exc

        if not info:
            if captured_errors:
                raise self._map_ydl_error(captured_errors[-1])
            raise ContentUnavailableError(
                "This content is unavailable, removed, or could not be extracted."
            )
        return info

    def normalize_info(self, url: str, info: dict[str, Any]) -> AnalysisResult:
        """Convert raw yt-dlp info dictionary into normalized AnalysisResult."""
        platform = str(info.get("extractor_key") or info.get("extractor") or extract_domain(url))
        if info.get("_type") == "playlist" or (
            "entries" in info and info.get("entries") is not None
        ):
            playlist = self._build_playlist(url, platform, info)
            return AnalysisResult(
                url=url,
                extractor=self.name,
                is_collection=True,
                playlist=playlist,
            )

        media = self._build_media(url, platform, info)
        return AnalysisResult(
            url=url,
            extractor=self.name,
            is_collection=False,
            media=media,
        )

    def _build_playlist(
        self, url: str, platform: str, info: dict[str, Any]
    ) -> PlaylistInfo:
        raw_entries = list(info.get("entries") or [])
        items: list[PlaylistItem] = []
        total_estimated = 0
        has_any_size = False

        for idx, entry in enumerate(raw_entries, start=1):
            if entry is None:
                items.append(
                    PlaylistItem(
                        index=idx,
                        url="",
                        title=f"Unavailable item #{idx}",
                        is_available=False,
                        unavailable_reason="Video is private, deleted, or unavailable.",
                        selected=False,
                    )
                )
                continue

            entry_url = str(
                entry.get("webpage_url") or entry.get("url") or entry.get("original_url") or ""
            )
            title = str(entry.get("title") or f"Item #{idx}")
            availability = str(entry.get("availability") or "")
            is_avail = bool(entry_url) and availability not in {
                "private",
                "needs_auth",
                "subscriber_only",
            }
            reason = (
                f"Unavailable ({availability})"
                if not is_avail and availability
                else (None if is_avail else "Missing stream URL")
            )
            thumb = self._pick_thumbnail(entry)
            duration = self._safe_float(entry.get("duration"))
            item_meta = (
                self._build_media(entry_url, platform, entry)
                if entry.get("formats")
                else None
            )

            # Photo carousel items (e.g., Instagram photo slides) carry no video formats
            # but include full-resolution CDN image URLs inside `thumbnails`.
            if (
                item_meta is None
                and not entry.get("formats")
                and thumb
                and self._supports_photo_fallback(url, platform)
            ):
                img_ext = self._infer_image_ext(thumb)
                uploader_name = str(
                    entry.get("channel") or entry.get("uploader") or platform
                )
                photo_title = (
                    f"Photo {idx} - {uploader_name}"
                    if title.startswith("Video by ")
                    else (f"{title} (#{idx})" if len(raw_entries) > 1 else title)
                )
                ctype = ContentType.GIF if img_ext == "gif" else ContentType.SINGLE_IMAGE
                item_meta = MediaMetadata(
                    url=thumb,
                    extractor=self.name,
                    platform=platform,
                    content_type=ctype,
                    title=photo_title,
                    uploader=entry.get("uploader") or entry.get("channel"),
                    thumbnail_url=thumb,
                    original_ext=img_ext,
                    formats=[
                        FormatOption(
                            format_id="original",
                            ext=img_ext,
                            quality_label=f"Original ({img_ext.upper()})",
                            has_video=False,
                            has_audio=False,
                            media_url=thumb,
                        )
                    ],
                    direct_url=thumb,
                    filename_hint=f"{sanitize_filename(photo_title)}.{img_ext}",
                )
                entry_url = thumb
                title = photo_title
                is_avail = True
                reason = None

            if item_meta and item_meta.content_length:
                total_estimated += item_meta.content_length
                has_any_size = True

            items.append(
                PlaylistItem(
                    index=idx,
                    url=entry_url,
                    title=title,
                    duration_seconds=duration,
                    thumbnail_url=thumb,
                    uploader=entry.get("uploader") or entry.get("channel"),
                    is_available=is_avail,
                    unavailable_reason=reason,
                    selected=is_avail,
                    metadata=item_meta,
                )
            )

        if not items or all(not i.is_available for i in items):
            raise ContentUnavailableError(
                "No downloadable items were returned by yt-dlp for this collection."
            )

        playlist_thumb = self._pick_thumbnail(info)
        if not playlist_thumb:
            for item in items:
                if item.thumbnail_url:
                    playlist_thumb = item.thumbnail_url
                    break

        avail_types = {
            item.metadata.content_type
            for item in items
            if item.is_available and item.metadata is not None
        }
        col_content_type = (
            ContentType.GALLERY
            if avail_types and avail_types <= {ContentType.SINGLE_IMAGE, ContentType.GIF}
            else ContentType.PLAYLIST
        )

        return PlaylistInfo(
            url=url,
            extractor=self.name,
            platform=platform,
            content_type=col_content_type,
            title=str(info.get("title") or f"{platform} Playlist"),
            uploader=info.get("uploader") or info.get("channel"),
            thumbnail_url=playlist_thumb,
            item_count=len(items),
            estimated_total_bytes=total_estimated if has_any_size else None,
            items=items,
        )

    def _build_media(
        self, url: str, platform: str, info: dict[str, Any]
    ) -> MediaMetadata:
        raw_formats = list(info.get("formats") or [])
        thumb_url = self._pick_thumbnail(info)
        if (
            not raw_formats
            and not info.get("url")
            and thumb_url
            and self._supports_photo_fallback(url, platform)
        ):
            img_ext = self._infer_image_ext(thumb_url)
            raw_title = str(info.get("title") or "Untitled Image")
            title = (
                f"Photo by {info.get('channel') or info.get('uploader') or raw_title[9:]}"
                if raw_title.startswith("Video by ")
                else raw_title
            )
            ctype = ContentType.GIF if img_ext == "gif" else ContentType.SINGLE_IMAGE
            return MediaMetadata(
                url=url,
                extractor=self.name,
                platform=platform,
                content_type=ctype,
                title=title,
                description=info.get("description"),
                uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
                thumbnail_url=thumb_url,
                original_ext=img_ext,
                formats=[
                    FormatOption(
                        format_id="original",
                        ext=img_ext,
                        quality_label=f"Original ({img_ext.upper()})",
                        has_video=False,
                        has_audio=False,
                        media_url=thumb_url,
                    )
                ],
                direct_url=thumb_url,
                filename_hint=f"{sanitize_filename(title)}.{img_ext}",
                supports_range=True,
            )

        formats: list[FormatOption] = []
        resolutions_seen: list[str] = []

        for fmt in raw_formats:
            vcodec = fmt.get("vcodec")
            acodec = fmt.get("acodec")
            has_video = bool(vcodec and vcodec != "none")
            has_audio = bool(acodec and acodec != "none")
            if not has_video and not has_audio and fmt.get("ext") in {"mhtml", "none"}:
                # Skip storyboard/metadata-only entries
                continue

            height = self._safe_int(fmt.get("height"))
            width = self._safe_int(fmt.get("width"))
            res_str = f"{height}p" if height else None
            if res_str and res_str not in resolutions_seen:
                resolutions_seen.append(res_str)

            exact_size = self._safe_int(fmt.get("filesize"))
            approx_size = self._safe_int(fmt.get("filesize_approx"))
            if exact_size:
                size_bytes = exact_size
                is_est = False
            elif approx_size:
                size_bytes = approx_size
                is_est = True
            else:
                size_bytes = None
                is_est = False

            quality_parts: list[str] = []
            if res_str:
                quality_parts.append(res_str)
            elif has_audio and not has_video:
                abr = self._safe_float(fmt.get("abr"))
                quality_parts.append(f"{int(abr)} kbps audio" if abr else "Audio")
            elif fmt.get("format_note"):
                quality_parts.append(str(fmt["format_note"]))
            else:
                quality_parts.append(str(fmt.get("format_id") or "Default"))

            formats.append(
                FormatOption(
                    format_id=str(fmt.get("format_id") or "best"),
                    ext=str(fmt.get("ext") or info.get("ext") or "mp4"),
                    quality_label=" ".join(quality_parts),
                    resolution=res_str,
                    width=width,
                    height=height,
                    fps=self._safe_float(fmt.get("fps")),
                    vcodec=vcodec if has_video else None,
                    acodec=acodec if has_audio else None,
                    video_bitrate_kbps=self._safe_float(fmt.get("vbr")),
                    audio_bitrate_kbps=self._safe_float(fmt.get("abr")),
                    filesize_bytes=size_bytes,
                    filesize_is_estimate=is_est,
                    has_video=has_video,
                    has_audio=has_audio,
                    protocol=str(fmt.get("protocol") or ""),
                    media_url=fmt.get("url"),
                    is_audio_only=has_audio and not has_video,
                    is_video_only=has_video and not has_audio,
                )
            )

        # Sort resolutions descending numerically (4320p -> 144p)
        resolutions_seen.sort(key=lambda r: int(r.rstrip("p")), reverse=True)

        has_any_video = any(f.has_video for f in formats)
        has_any_audio = any(f.has_audio for f in formats)
        if has_any_video:
            content_type = ContentType.SINGLE_VIDEO
        elif has_any_audio:
            content_type = ContentType.SINGLE_AUDIO
        elif info.get("ext") in {"jpg", "jpeg", "png", "webp"}:
            content_type = ContentType.SINGLE_IMAGE
        elif info.get("ext") == "gif":
            content_type = ContentType.GIF
        else:
            content_type = ContentType.MEDIA_STREAM

        subtitles = self._extract_subtitles(info)
        best_size = max((f.filesize_bytes or 0 for f in formats), default=0) or None

        return MediaMetadata(
            url=url,
            extractor=self.name,
            platform=platform,
            content_type=content_type,
            title=str(info.get("title") or "Untitled Media"),
            description=info.get("description"),
            uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
            duration_seconds=self._safe_float(info.get("duration")),
            thumbnail_url=self._pick_thumbnail(info),
            original_ext=info.get("ext"),
            formats=formats,
            subtitles=subtitles,
            available_resolutions=resolutions_seen,
            supports_range=True,
            content_length=best_size,
            is_live=bool(info.get("is_live")),
        )

    @staticmethod
    def _extract_subtitles(info: dict[str, Any]) -> list[SubtitleTrack]:
        tracks: list[SubtitleTrack] = []
        for is_auto, key in ((False, "subtitles"), (True, "automatic_captions")):
            raw_subs = info.get(key) or {}
            if not isinstance(raw_subs, dict):
                continue
            for lang, entries in raw_subs.items():
                if not entries or not isinstance(entries, list):
                    continue
                first = entries[0] if isinstance(entries[0], dict) else {}
                tracks.append(
                    SubtitleTrack(
                        language=str(lang),
                        language_name=str(first.get("name") or lang),
                        ext=str(first.get("ext") or "vtt"),
                        is_auto_generated=is_auto,
                        url=first.get("url"),
                    )
                )
        return tracks

    @staticmethod
    def _pick_thumbnail(info: dict[str, Any]) -> str | None:
        if info.get("thumbnail"):
            return str(info["thumbnail"])
        thumbs = info.get("thumbnails")
        if isinstance(thumbs, list) and thumbs:
            last = thumbs[-1]
            if isinstance(last, dict) and last.get("url"):
                return str(last["url"])
        return None

    @staticmethod
    def _supports_photo_fallback(url: str, platform: str) -> bool:
        return "instagram" in platform.lower() or "instagram.com" in extract_domain(url)

    @staticmethod
    def _infer_image_ext(img_url: str) -> str:
        ext = Path(urlparse(img_url).path).suffix.lstrip(".").lower()
        return ext if ext in {"jpg", "jpeg", "png", "webp", "gif", "bmp"} else "jpg"

    @staticmethod
    def _safe_int(val: Any) -> int | None:
        if val is None:
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_float(val: Any) -> float | None:
        if val is None:
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _map_ydl_error(msg: str) -> Exception:
        lower = msg.lower()
        if any(
            token in lower
            for token in (
                "drm",
                "private",
                "sign in",
                "login",
                "cookies",
                "members-only",
                "paywall",
                "subscription",
                "403",
                "401",
            )
        ):
            return RestrictedContentError(
                "This content requires login, is private, paywalled, or DRM-protected "
                "and cannot be downloaded.",
                details=msg,
            )
        if any(
            token in lower
            for token in ("timed out", "getaddrinfo", "connection", "network", "name resolution")
        ):
            return NetworkDisconnectedError(
                "Network error while extracting media information.",
                details=msg,
            )
        if any(token in lower for token in ("unavailable", "removed", "404", "not exist")):
            return ContentUnavailableError(
                "This media is unavailable or has been removed.",
                details=msg,
            )
        if "unsupported url" in lower:
            return UnsupportedURLError(
                "This URL is not supported by the media extractor.",
                details=msg,
            )
        return ContentUnavailableError(
            "Unable to extract media details from this URL.",
            details=msg,
        )
