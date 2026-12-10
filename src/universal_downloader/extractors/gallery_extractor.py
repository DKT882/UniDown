"""gallery-dl extractor integration for image posts and galleries."""

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from gallery_dl import config as gdl_config
from gallery_dl import exception as gdl_exception
from gallery_dl import extractor as gdl_extractor
from gallery_dl.job import DataJob

from universal_downloader.core.constants import VIDEO_EXTENSIONS, ContentType
from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    ContentUnavailableError,
    NetworkDisconnectedError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.models.playlist import AnalysisResult, PlaylistInfo, PlaylistItem
from universal_downloader.utils.file_utils import sanitize_filename
from universal_downloader.utils.validators import extract_domain


class GalleryDlExtractor(BaseExtractor):
    """Extracts single images, GIFs, and multi-image galleries using gallery-dl."""

    name = "gallery_dl"
    priority = 200
    max_gallery_items = 500

    def can_handle(self, url: str) -> bool:
        try:
            return gdl_extractor.find(url) is not None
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

        urls, meta_list, post_meta, exc = await asyncio.to_thread(
            self._extract_sync, url, cancel_event, proxy_url, timeout, cookies_file
        )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")

        if exc is not None and not urls:
            raise self._map_error(exc)

        if not urls:
            raise ContentUnavailableError("No downloadable images were found at this URL.")

        return self.normalize_results(url, urls, meta_list, post_meta)

    def _extract_sync(
        self,
        url: str,
        cancel_event: asyncio.Event | None,
        proxy_url: str,
        timeout: float,
        cookies_file: str = "",
    ) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]], Exception | None]:
        if proxy_url:
            gdl_config.set(("extractor",), "proxy", proxy_url)
        if cookies_file and Path(cookies_file).is_file():
            gdl_config.set(("extractor",), "cookies", cookies_file)
        gdl_config.set(("extractor",), "timeout", timeout)

        max_items = self.max_gallery_items

        class _CancellableDataJob(DataJob):
            def handle_url(self, item_url: str, kwdict: dict[str, Any]) -> None:
                if cancel_event and cancel_event.is_set():
                    raise gdl_exception.StopExtraction()
                super().handle_url(item_url, kwdict)
                if len(self.data_urls) >= max_items:
                    raise gdl_exception.StopExtraction()

            def handle_queue(self, item_url: str, kwdict: dict[str, Any]) -> None:
                if cancel_event and cancel_event.is_set():
                    raise gdl_exception.StopExtraction()
                super().handle_queue(item_url, kwdict)

        extr = gdl_extractor.find(url)
        if extr is None:
            raise UnsupportedURLError("No gallery extractor supports this URL.")

        job = _CancellableDataJob(extr, file=None, resolve=True)
        job.run()
        return job.data_urls, job.data_meta, job.data_post, job.exception

    def normalize_results(
        self,
        url: str,
        urls: list[str],
        meta_list: list[dict[str, Any]],
        post_meta: list[dict[str, Any]],
    ) -> AnalysisResult:
        domain = extract_domain(url)
        first_meta = meta_list[0] if meta_list else (post_meta[0] if post_meta else {})
        platform = str(first_meta.get("category") or domain or "Gallery")

        if len(urls) == 1:
            img_url = urls[0]
            ext = self._infer_ext(img_url, first_meta)
            is_vid = f".{ext}" in VIDEO_EXTENSIONS
            ctype = (
                ContentType.SINGLE_VIDEO
                if is_vid
                else (ContentType.GIF if ext == "gif" else ContentType.SINGLE_IMAGE)
            )
            title = str(
                first_meta.get("title")
                or first_meta.get("filename")
                or first_meta.get("post_id")
                or f"{platform} media"
            )
            filename = sanitize_filename(f"{title}.{ext}" if ext else title)
            media = MediaMetadata(
                url=url,
                extractor=self.name,
                platform=platform,
                content_type=ctype,
                title=title,
                uploader=first_meta.get("author") or first_meta.get("username"),
                thumbnail_url=first_meta.get("thumbnail") or (None if is_vid else img_url),
                original_ext=ext,
                formats=[
                    FormatOption(
                        format_id="original",
                        ext=ext or "jpg",
                        quality_label="Original video" if is_vid else "Original image",
                        width=first_meta.get("width"),
                        height=first_meta.get("height"),
                        has_video=is_vid,
                        has_audio=is_vid,
                        media_url=img_url,
                    )
                ],
                direct_url=img_url,
                filename_hint=filename,
            )
            return AnalysisResult(
                url=url,
                extractor=self.name,
                is_collection=False,
                media=media,
            )

        # Multi-item gallery / carousel (supports images, GIFs, and mixed videos)
        items: list[PlaylistItem] = []
        has_videos = False
        for idx, item_url in enumerate(urls, start=1):
            meta = meta_list[idx - 1] if idx - 1 < len(meta_list) else {}
            ext = self._infer_ext(item_url, meta)
            is_vid = f".{ext}" in VIDEO_EXTENSIONS
            if is_vid:
                has_videos = True
            ctype = (
                ContentType.SINGLE_VIDEO
                if is_vid
                else (ContentType.GIF if ext == "gif" else ContentType.SINGLE_IMAGE)
            )
            raw_title = str(meta.get("title") or meta.get("filename") or f"Slide {idx}")
            filename = sanitize_filename(f"{raw_title}.{ext}" if ext else raw_title)
            item_meta = MediaMetadata(
                url=item_url,
                extractor=self.name,
                platform=platform,
                content_type=ctype,
                title=raw_title,
                thumbnail_url=meta.get("thumbnail") or (None if is_vid else item_url),
                original_ext=ext,
                formats=[
                    FormatOption(
                        format_id="original",
                        ext=ext or "jpg",
                        quality_label="Original video" if is_vid else "Original image",
                        width=meta.get("width"),
                        height=meta.get("height"),
                        has_video=is_vid,
                        has_audio=is_vid,
                        media_url=item_url,
                    )
                ],
                direct_url=item_url,
                filename_hint=filename,
            )
            items.append(
                PlaylistItem(
                    index=idx,
                    url=item_url,
                    title=raw_title,
                    thumbnail_url=meta.get("thumbnail") or (None if is_vid else item_url),
                    uploader=meta.get("author") or meta.get("username"),
                    is_available=True,
                    selected=True,
                    metadata=item_meta,
                )
            )

        gallery_title = str(
            first_meta.get("gallery_title")
            or first_meta.get("title")
            or f"{platform.title()} {'Carousel' if has_videos else 'Gallery'} ({len(items)} items)"
        )
        playlist = PlaylistInfo(
            url=url,
            extractor=self.name,
            platform=platform,
            content_type=ContentType.PLAYLIST if has_videos else ContentType.GALLERY,
            title=gallery_title,
            uploader=first_meta.get("author") or first_meta.get("username"),
            thumbnail_url=urls[0] if urls else None,
            item_count=len(items),
            items=items,
        )
        return AnalysisResult(
            url=url,
            extractor=self.name,
            is_collection=True,
            playlist=playlist,
        )

    @staticmethod
    def _infer_ext(item_url: str, meta: dict[str, Any]) -> str:
        ext = str(meta.get("extension") or "").lstrip(".").lower()
        if ext:
            return ext
        path_ext = Path(urlparse(item_url).path).suffix.lstrip(".").lower()
        return path_ext or "jpg"

    @staticmethod
    def _map_error(exc: Exception) -> Exception:
        msg = str(exc)
        lower = msg.lower()
        if isinstance(exc, gdl_exception.AuthenticationError) or any(
            k in lower for k in ("401", "403", "login", "auth", "private")
        ):
            return RestrictedContentError(
                "This gallery requires login or is private/restricted.", details=msg
            )
        if isinstance(exc, gdl_exception.NotFoundError) or "404" in lower:
            return ContentUnavailableError("Gallery content was not found.", details=msg)
        if "timeout" in lower or "connection" in lower:
            return NetworkDisconnectedError("Network error while extracting gallery.", details=msg)
        return ContentUnavailableError("Failed to extract gallery metadata.", details=msg)
