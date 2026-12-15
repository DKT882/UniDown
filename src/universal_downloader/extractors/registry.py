"""Extensible extractor registry with smart routing and universal fallback."""

import asyncio
import inspect
import re
from pathlib import Path

from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.extractors.direct_extractor import (
    DirectHttpExtractor,
    looks_like_direct_file_url,
)
from universal_downloader.extractors.gallery_extractor import GalleryDlExtractor
from universal_downloader.extractors.webpage_extractor import WebPageExtractor
from universal_downloader.extractors.yt_dlp_extractor import YtDlpExtractor
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.utils.logging import get_logger

logger = get_logger("extractors.registry")

_IMAGE_CAROUSEL_URL_RE = re.compile(
    r"(?:instagram\.com/(?:p|stories)/|pinterest\.[a-z.]+/pin/|reddit\.com/.+/gallery/|imgur\.com/|pixiv\.net/|deviantart\.com/|artstation\.com/)",
    re.IGNORECASE,
)


class ExtractorRegistry:
    """Routes URLs to registered extractors without modifying core engine code."""

    def __init__(self, extractors: list[BaseExtractor] | None = None) -> None:
        if extractors is not None:
            self._extractors = sorted(extractors, key=lambda e: e.priority)
        else:
            self._extractors = [
                YtDlpExtractor(),
                GalleryDlExtractor(),
                DirectHttpExtractor(),
                WebPageExtractor(),
            ]

    def register(self, extractor: BaseExtractor) -> None:
        self._extractors.append(extractor)
        self._extractors.sort(key=lambda e: e.priority)

    def get_by_name(self, name: str) -> BaseExtractor | None:
        for extractor in self._extractors:
            if extractor.name == name:
                return extractor
        return None

    async def analyze(
        self,
        url: str,
        *,
        cancel_event: asyncio.Event | None = None,
        proxy_url: str = "",
        timeout: float = 20.0,
        cookies_file: str = "",
    ) -> AnalysisResult:
        """Analyze URL using ordered extractors with clean fallback."""
        candidates = self._order_candidates(url, cookies_file=cookies_file)
        last_error: Exception | None = None

        for extractor in candidates:
            if cancel_event and cancel_event.is_set():
                raise AnalysisCancelledError("URL analysis was cancelled.")
            if not extractor.can_handle(url):
                continue

            logger.debug("Trying extractor '%s' for URL", extractor.name)
            try:
                kwargs = {
                    "cancel_event": cancel_event,
                    "proxy_url": proxy_url,
                    "timeout": timeout,
                }
                if "cookies_file" in inspect.signature(extractor.analyze).parameters:
                    kwargs["cookies_file"] = cookies_file
                return await extractor.analyze(url, **kwargs)
            except AnalysisCancelledError:
                raise
            except RestrictedContentError as exc:
                # If a specific social extractor got rate-limited/restricted, keep generic webpage
                # fallback only if not an explicit DRM/auth restriction; otherwise bubble up cleanly
                last_error = exc
                if extractor.name in {"direct_http", "webpage"}:
                    raise
            except Exception as exc:
                logger.info("Extractor '%s' did not succeed: %s", extractor.name, exc)
                last_error = exc

        if last_error is not None:
            raise last_error
        raise UnsupportedURLError("No supported extractor could handle this URL.")

    def _order_candidates(self, url: str, cookies_file: str = "") -> list[BaseExtractor]:
        """Prioritize direct_http for static files and gallery_dl for image/carousel posts."""
        if looks_like_direct_file_url(url):
            direct = [e for e in self._extractors if e.name == "direct_http"]
            others = [e for e in self._extractors if e.name != "direct_http"]
            return direct + others

        if _IMAGE_CAROUSEL_URL_RE.search(url):
            is_instagram = "instagram.com" in url.lower()
            has_cookies = bool(cookies_file and Path(cookies_file).is_file())
            if is_instagram and not has_cookies:
                yt = [e for e in self._extractors if e.name == "yt_dlp"]
                gallery = [e for e in self._extractors if e.name == "gallery_dl"]
                rest = [e for e in self._extractors if e.name not in {"gallery_dl", "yt_dlp"}]
                return yt + gallery + rest
            gallery = [e for e in self._extractors if e.name == "gallery_dl"]
            yt = [e for e in self._extractors if e.name == "yt_dlp"]
            rest = [e for e in self._extractors if e.name not in {"gallery_dl", "yt_dlp"}]
            return gallery + yt + rest

        return list(self._extractors)
