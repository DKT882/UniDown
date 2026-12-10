"""Asynchronous URL analysis service with cancellation and duplicate-request prevention."""

import asyncio

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.exceptions import AnalysisCancelledError, DownloaderError
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.utils.logging import get_logger
from universal_downloader.utils.validators import validate_and_normalize_url

logger = get_logger("services.analysis")


class AnalysisService:
    """Coordinates URL validation, deduplication, cancellation, and extraction."""

    def __init__(
        self,
        registry: ExtractorRegistry,
        config: ConfigManager,
    ) -> None:
        self._registry = registry
        self._config = config
        self._active_lock = asyncio.Lock()
        self._in_flight: dict[str, asyncio.Task[AnalysisResult]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}

    async def analyze(self, raw_url: str) -> AnalysisResult:
        """Validate and analyze a URL, deduplicating identical concurrent requests."""
        normalized_url = validate_and_normalize_url(raw_url)

        async with self._active_lock:
            existing = self._in_flight.get(normalized_url)
            if existing is not None and not existing.done():
                logger.debug("Reusing in-flight analysis task for URL")
                task = existing
            else:
                cancel_event = asyncio.Event()
                self._cancel_events[normalized_url] = cancel_event
                task = asyncio.create_task(self._run_analysis(normalized_url, cancel_event))
                self._in_flight[normalized_url] = task

        try:
            return await asyncio.shield(task)
        finally:
            async with self._active_lock:
                current = self._in_flight.get(normalized_url)
                if current is task and task.done():
                    self._in_flight.pop(normalized_url, None)
                    self._cancel_events.pop(normalized_url, None)

    def cancel(self, raw_url: str | None = None) -> None:
        """Cancel a specific URL analysis or all active analyses."""
        if raw_url is not None:
            try:
                normalized = validate_and_normalize_url(raw_url)
            except DownloaderError:
                normalized = raw_url.strip()
            event = self._cancel_events.get(normalized)
            if event is not None:
                event.set()
            task = self._in_flight.get(normalized)
            if task is not None and not task.done():
                task.cancel()
            return

        for event in list(self._cancel_events.values()):
            event.set()
        for task in list(self._in_flight.values()):
            if not task.done():
                task.cancel()

    async def _run_analysis(
        self, url: str, cancel_event: asyncio.Event
    ) -> AnalysisResult:
        settings = self._config.settings
        try:
            return await self._registry.analyze(
                url,
                cancel_event=cancel_event,
                proxy_url=settings.proxy_url,
                timeout=settings.connection_timeout,
                cookies_file=settings.cookies_file,
            )
        except asyncio.CancelledError as exc:
            raise AnalysisCancelledError("URL analysis was cancelled.") from exc

