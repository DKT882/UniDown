"""Abstract extractor interface for extensible URL analysis."""

import asyncio
from abc import ABC, abstractmethod

from universal_downloader.models.playlist import AnalysisResult


class BaseExtractor(ABC):
    """Base contract for all media and file extractors."""

    name: str = "base"
    priority: int = 100

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Return True if this extractor claims support for the URL."""

    @abstractmethod
    async def analyze(
        self,
        url: str,
        *,
        cancel_event: asyncio.Event | None = None,
        proxy_url: str = "",
        timeout: float = 20.0,
    ) -> AnalysisResult:
        """Analyze the URL and return normalized metadata without inventing formats."""
