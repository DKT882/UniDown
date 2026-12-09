"""Extensible extractor registry with smart routing and fallback."""

import asyncio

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
from universal_downloader.extractors.yt_dlp_extractor import YtDlpExtractor
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.utils.logging import get_logger

logger = get_logger("extractors.registry")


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
    ) -> AnalysisResult:
        """Analyze URL using ordered extractors with clean fallback."""
        candidates = self._order_candidates(url)
        last_error: Exception | None = None

        for extractor in candidates:
            if cancel_event and cancel_event.is_set():
                raise AnalysisCancelledError("URL analysis was cancelled.")
            if not extractor.can_handle(url):
                continue

            logger.debug("Trying extractor '%s' for URL", extractor.name)
            try:
                return await extractor.analyze(
                    url,
                    cancel_event=cancel_event,
                    proxy_url=proxy_url,
                    timeout=timeout,
                )
            except AnalysisCancelledError:
                raise
            except RestrictedContentError:
                # Never bypass or mask explicit restriction/DRM/login errors
                raise
            except Exception as exc:
                logger.info("Extractor '%s' did not succeed: %s", extractor.name, exc)
                last_error = exc

        if last_error is not None:
            raise last_error
        raise UnsupportedURLError("No supported extractor could handle this URL.")

    def _order_candidates(self, url: str) -> list[BaseExtractor]:
        """Prioritize direct_http immediately when the URL clearly targets a static file."""
        if looks_like_direct_file_url(url):
            direct = [e for e in self._extractors if e.name == "direct_http"]
            others = [e for e in self._extractors if e.name != "direct_http"]
            return direct + others
        return list(self._extractors)

