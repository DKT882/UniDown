"""Application restart recovery and expired media URL re-extraction."""

from pathlib import Path

from universal_downloader.core.constants import (
    RESUMABLE_ON_RESTART_STATUSES,
    DownloadStatus,
)
from universal_downloader.database.repositories import DownloadRepository
from universal_downloader.downloaders.chunk_manager import ChunkManager
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.models.download import DownloadTask
from universal_downloader.utils.logging import get_logger

logger = get_logger("downloaders.resume")


class ResumeManager:
    """Validates partial downloads on startup and refreshes expired media URLs."""

    def __init__(
        self,
        repo: DownloadRepository,
        registry: ExtractorRegistry,
    ) -> None:
        self._repo = repo
        self._registry = registry

    def restore_on_startup(self, *, auto_resume: bool) -> list[DownloadTask]:
        """Inspect persisted tasks after app restart and prepare resumable tasks."""
        tasks = self._repo.list_tasks()
        restored_queue: list[DownloadTask] = []

        for task in tasks:
            if task.status == DownloadStatus.CANCELLED:
                continue

            if task.status in {
                DownloadStatus.MERGING,
                DownloadStatus.CONVERTING,
                DownloadStatus.VERIFYING,
            }:
                # Interrupted during post-processing; mark paused/queued to re-verify or restart
                task.status = DownloadStatus.QUEUED if auto_resume else DownloadStatus.PAUSED
                task.active_connections = 0
                task.speed_bps = 0.0
                task.status_note = "Interrupted during processing before restart."
                self._repo.update_task(task)
                if task.status == DownloadStatus.QUEUED:
                    restored_queue.append(task)
                continue

            if task.status not in RESUMABLE_ON_RESTART_STATUSES:
                continue

            # Validate existing chunks if any
            chunks = self._repo.get_chunks(task.id)
            if chunks and task.total_bytes:
                validated, ok = ChunkManager.validate_existing_chunks(chunks, task.total_bytes)
                if ok:
                    self._repo.save_chunks(task.id, validated)
                    task.downloaded_bytes = sum(c.downloaded_bytes for c in validated)
                    task.progress_percent = (
                        (task.downloaded_bytes / task.total_bytes) * 100.0
                        if task.total_bytes > 0
                        else 0.0
                    )
                else:
                    self._repo.delete_chunks(task.id)
                    task.downloaded_bytes = 0
                    task.progress_percent = 0.0
                    task.status_note = "Partial chunks were invalid; download will restart."
            else:
                single_part = Path(task.temp_dir) / "single.part"
                if single_part.exists() and task.supports_resume:
                    task.downloaded_bytes = single_part.stat().st_size
                    if task.total_bytes and task.total_bytes > 0:
                        task.progress_percent = min(
                            100.0, (task.downloaded_bytes / task.total_bytes) * 100.0
                        )

            task.active_connections = 0
            task.speed_bps = 0.0
            task.eta_seconds = None

            if task.status == DownloadStatus.PAUSED:
                self._repo.update_task(task)
                continue

            # Interrupted active / queued / network-waiting download
            if auto_resume:
                task.status = DownloadStatus.QUEUED
                task.status_note = "Restored after restart; resuming."
                self._repo.update_task(task)
                restored_queue.append(task)
            else:
                task.status = DownloadStatus.PAUSED
                task.status_note = "Interrupted before restart; ready to resume."
                self._repo.update_task(task)

        return restored_queue

    async def refresh_expired_url(
        self, task: DownloadTask, proxy_url: str = "", timeout: float = 20.0
    ) -> bool:
        """Re-extract original URL and verify compatibility with existing partial data."""
        logger.info("Refreshing expired media URL for task %s", task.id)
        result = await self._registry.analyze(
            task.url, proxy_url=proxy_url, timeout=timeout
        )
        if result.media is None:
            return False

        media = result.media
        # Verify compatibility when total_bytes is known on both sides
        if (
            task.total_bytes is not None
            and media.content_length is not None
            and task.total_bytes != media.content_length
        ):
            logger.warning(
                "Refreshed URL size mismatch for task %s (%s != %s); clearing partial data.",
                task.id,
                media.content_length,
                task.total_bytes,
            )
            self._repo.delete_chunks(task.id)
            task.downloaded_bytes = 0
            task.progress_percent = 0.0

        fresh_url = media.direct_url
        if not fresh_url and media.formats:
            matching = next(
                (f for f in media.formats if f.format_id == task.options.source_format_id),
                None,
            )
            if matching and matching.media_url:
                fresh_url = matching.media_url

        if fresh_url:
            task.resolved_media_url = fresh_url
        task.etag = media.etag or task.etag
        task.last_modified = media.last_modified or task.last_modified
        task.status_note = "Refreshed expired media URL."
        self._repo.update_task(task)
        return True
