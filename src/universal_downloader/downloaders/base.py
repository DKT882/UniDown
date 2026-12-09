"""Downloader base interfaces and result models."""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from universal_downloader.models.download import DownloadTask


@dataclass(slots=True)
class ProgressSnapshot:
    """Real-time progress report emitted by downloaders."""

    downloaded_bytes: int
    total_bytes: int | None
    speed_bps: float
    eta_seconds: int | None
    active_connections: int
    status_note: str | None = None


@dataclass(slots=True)
class DownloadResult:
    """Output returned by a downloader before post-processing and final placement."""

    primary_file: Path
    total_bytes: int | None
    auxiliary_files: list[Path]
    needs_ffmpeg_merge: bool = False
    media_files: list[Path] | None = None


ProgressCallback = Callable[[ProgressSnapshot], None]


class BaseDownloader(ABC):
    """Abstract contract for HTTP and media stream downloaders."""

    @abstractmethod
    async def download(
        self,
        task: DownloadTask,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> DownloadResult:
        """Download the task into its temporary directory."""
