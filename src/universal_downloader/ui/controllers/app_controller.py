"""Thread-safe Qt controller bridging AsyncRuntime, services, and PySide6 screens."""

import contextlib
from collections import OrderedDict
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QByteArray, QObject, Signal

from universal_downloader.core.async_runtime import AsyncRuntime
from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import DownloadStatus
from universal_downloader.core.events import (
    EventBus,
    NotificationEvent,
    QueueOrderChangedEvent,
    SettingsChangedEvent,
    TaskAddedEvent,
    TaskRemovedEvent,
    TaskUpdatedEvent,
)
from universal_downloader.core.exceptions import AnalysisCancelledError, DownloaderError
from universal_downloader.models.download import DownloadOptions, DownloadTask
from universal_downloader.models.media import MediaMetadata
from universal_downloader.models.playlist import AnalysisResult, PlaylistInfo, PlaylistItem
from universal_downloader.models.settings import AppSettings
from universal_downloader.services.analysis_service import AnalysisService
from universal_downloader.services.cleanup_service import CleanupService
from universal_downloader.services.download_service import DownloadService
from universal_downloader.services.update_service import UpdateInfo, check_for_updates
from universal_downloader.utils.logging import get_logger

logger = get_logger("ui.controller")


class AppController(QObject):
    """Exposes async engine actions and thread-safe Qt signals to UI widgets."""

    analysis_started = Signal(str)
    analysis_succeeded = Signal(object)  # AnalysisResult
    analysis_failed = Signal(str, str)  # user_message, technical_details
    analysis_cancelled = Signal()

    task_added = Signal(str)
    task_updated = Signal(object)  # TaskUpdatedEvent
    task_removed = Signal(str)
    queue_reordered = Signal(list)
    notification_received = Signal(str, str, str)  # title, message, level
    settings_changed = Signal(tuple)
    thumbnail_loaded = Signal(str, QByteArray)
    downloads_enqueued = Signal(int)
    operation_error = Signal(str, str)
    update_check_finished = Signal(object)  # UpdateInfo
    update_check_failed = Signal(str)

    def __init__(
        self,
        runtime: AsyncRuntime,
        config: ConfigManager,
        event_bus: EventBus,
        analysis_service: AnalysisService,
        download_service: DownloadService,
        cleanup_service: CleanupService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._config = config
        self._event_bus = event_bus
        self._analysis_service = analysis_service
        self._download_service = download_service
        self._cleanup_service = cleanup_service

        self._is_analyzing = False
        self._current_analysis_url: str | None = None
        self._thumb_cache: OrderedDict[str, QByteArray] = OrderedDict()
        self._inflight_thumbs: set[str] = set()
        self._thumb_client: httpx.AsyncClient | None = None
        self._thumb_client_proxy: str = ""
        self._checking_updates = False
        self._latest_update_info: UpdateInfo | None = None
        self._unsubs = [
            event_bus.subscribe(TaskAddedEvent, lambda e: self.task_added.emit(e.task_id)),
            event_bus.subscribe(TaskUpdatedEvent, lambda e: self.task_updated.emit(e)),
            event_bus.subscribe(TaskRemovedEvent, lambda e: self.task_removed.emit(e.task_id)),
            event_bus.subscribe(
                QueueOrderChangedEvent, lambda e: self.queue_reordered.emit(e.task_ids)
            ),
            event_bus.subscribe(
                NotificationEvent,
                lambda e: self.notification_received.emit(e.title, e.message, e.level),
            ),
            event_bus.subscribe(
                SettingsChangedEvent, lambda e: self.settings_changed.emit(e.changed_keys)
            ),
        ]

    @property
    def config(self) -> ConfigManager:
        return self._config

    @property
    def is_analyzing(self) -> bool:
        return self._is_analyzing

    def get_all_tasks(self) -> list[DownloadTask]:
        return self._download_service.queue.get_all_tasks()

    def get_task(self, task_id: str) -> DownloadTask | None:
        return self._download_service.queue.get_task(task_id)

    def analyze_url(self, raw_url: str) -> None:
        """Start asynchronous URL analysis unless one is already running for this URL."""
        cleaned = raw_url.strip()
        if self._is_analyzing:
            return
        self._is_analyzing = True
        self._current_analysis_url = cleaned
        self.analysis_started.emit(cleaned)

        future = self._runtime.submit(self._analysis_service.analyze(cleaned))
        future.add_done_callback(self._on_analysis_done)

    def _on_analysis_done(self, future: Future[AnalysisResult]) -> None:
        self._is_analyzing = False
        self._current_analysis_url = None
        try:
            result = future.result()
        except AnalysisCancelledError:
            self.analysis_cancelled.emit()
            return
        except DownloaderError as exc:
            self.analysis_failed.emit(exc.user_message, exc.details)
            return
        except Exception as exc:
            logger.exception("Unexpected error during URL analysis")
            self.analysis_failed.emit(
                "Unable to analyze the provided URL.",
                str(exc),
            )
            return
        self.analysis_succeeded.emit(result)

    def cancel_analysis(self) -> None:
        url = self._current_analysis_url
        self._runtime.loop.call_soon_threadsafe(self._analysis_service.cancel, url)

    def enqueue_media(
        self,
        media: MediaMetadata,
        options: DownloadOptions,
        destination_dir: Path | None = None,
    ) -> None:
        async def _run() -> int:
            await self._download_service.enqueue_media(
                media, options, custom_destination_dir=destination_dir
            )
            return 1

        fut = self._runtime.submit(_run())
        fut.add_done_callback(self._on_enqueue_done)

    def enqueue_playlist(
        self,
        playlist: PlaylistInfo,
        selected_items: list[PlaylistItem],
        options: DownloadOptions,
        destination_dir: Path | None = None,
    ) -> None:
        async def _run() -> int:
            tasks = await self._download_service.enqueue_playlist(
                playlist, selected_items, options, custom_destination_dir=destination_dir
            )
            return len(tasks)

        fut = self._runtime.submit(_run())
        fut.add_done_callback(self._on_enqueue_done)

    def _on_enqueue_done(self, future: Future[int]) -> None:
        try:
            count = future.result()
        except DownloaderError as exc:
            self.operation_error.emit(exc.user_message, exc.details)
        except Exception as exc:
            self.operation_error.emit("Could not start download.", str(exc))
        else:
            self.downloads_enqueued.emit(count)

    def pause_task(self, task_id: str) -> None:
        self._runtime.submit(self._download_service.queue.pause(task_id))

    def resume_task(self, task_id: str) -> None:
        self._runtime.submit(self._download_service.queue.resume(task_id))

    def retry_task(self, task_id: str) -> None:
        self._runtime.submit(self._download_service.queue.retry(task_id))

    def cancel_task(self, task_id: str) -> None:
        self._runtime.submit(self._download_service.queue.cancel(task_id))

    def pause_all(self) -> None:
        self._runtime.submit(self._download_service.queue.pause_all())

    def resume_all(self) -> None:
        self._runtime.submit(self._download_service.queue.resume_all())

    def cancel_all(self) -> None:
        self._runtime.submit(self._download_service.queue.cancel_all())

    def move_task_order(self, task_id: str, direction: int) -> None:
        tasks = self.get_all_tasks()
        ids = [t.id for t in tasks]
        if task_id not in ids:
            return
        idx = ids.index(task_id)
        new_idx = idx + direction
        if new_idx < 0 or new_idx >= len(ids):
            return
        ids[idx], ids[new_idx] = ids[new_idx], ids[idx]
        self._runtime.submit(self._download_service.queue.reorder_tasks(ids))

    def remove_task(self, task_id: str, *, delete_file: bool = False) -> None:
        self._runtime.submit(
            self._download_service.queue.remove_from_history(task_id, delete_file=delete_file)
        )

    def clear_completed(self) -> None:
        async def _clear() -> None:
            for t in self.get_all_tasks():
                if t.status in {
                    DownloadStatus.COMPLETED,
                    DownloadStatus.CANCELLED,
                    DownloadStatus.FAILED,
                }:
                    await self._download_service.queue.remove_from_history(
                        t.id, delete_file=False
                    )

        self._runtime.submit(_clear())

    def save_settings(self, new_settings: AppSettings) -> AppSettings:
        updated = self._config.update(new_settings)
        self._runtime.submit(self._download_service.queue.start_pending_tasks())
        return updated

    def clear_unused_cache(self) -> int:
        return self._cleanup_service.clear_unused_cache()

    def request_thumbnail(self, url: str | None) -> QByteArray | None:
        """Return cached thumbnail bytes immediately or fetch asynchronously in background."""
        if not url:
            return None
        cached = self._thumb_cache.get(url)
        if cached is not None:
            self._thumb_cache.move_to_end(url)
            return cached
        if url in self._inflight_thumbs:
            return None
        self._inflight_thumbs.add(url)

        async def _fetch() -> bytes | None:
            proxy = self._config.settings.proxy_url
            if self._thumb_client is None or self._thumb_client_proxy != proxy:
                if self._thumb_client is not None:
                    await self._thumb_client.aclose()
                kwargs: dict[str, Any] = {
                    "follow_redirects": True,
                    "timeout": httpx.Timeout(10.0),
                    "verify": True,
                }
                if proxy:
                    kwargs["proxy"] = proxy
                self._thumb_client = httpx.AsyncClient(**kwargs)
                self._thumb_client_proxy = proxy
            resp = await self._thumb_client.get(url)
            if resp.status_code == 200 and len(resp.content) <= 5 * 1024 * 1024:
                return resp.content
            return None

        fut = self._runtime.submit(_fetch())

        def _done(f: Future[bytes | None]) -> None:
            self._inflight_thumbs.discard(url)
            try:
                raw = f.result()
            except Exception:
                return
            if not raw:
                return
            ba = QByteArray(raw)
            self._thumb_cache[url] = ba
            while len(self._thumb_cache) > 64:
                self._thumb_cache.popitem(last=False)
            self.thumbnail_loaded.emit(url, ba)

        fut.add_done_callback(_done)
        return None

    @property
    def latest_update_info(self) -> UpdateInfo | None:
        return self._latest_update_info

    def check_for_updates(self, *, user_initiated: bool = False) -> None:
        """Asynchronously check GitHub Releases for a newer application version."""
        if self._checking_updates:
            return
        self._checking_updates = True
        proxy = self._config.settings.proxy_url
        fut = self._runtime.submit(check_for_updates(proxy_url=proxy))

        def _done(f: Future[UpdateInfo]) -> None:
            self._checking_updates = False
            try:
                info = f.result()
            except Exception as exc:
                if user_initiated:
                    self.update_check_failed.emit(f"Could not check for updates: {exc}")
                return
            self._latest_update_info = info
            self.update_check_finished.emit(info)
            if info.has_update and self._config.settings.desktop_notifications:
                self.notification_received.emit(
                    "Update Available",
                    f"UniDown v{info.latest_version} is available! Open Settings to update.",
                    "info",
                )

        fut.add_done_callback(_done)

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._thumb_cache.clear()
        self._inflight_thumbs.clear()
        if self._thumb_client is not None:
            client = self._thumb_client
            self._thumb_client = None
            with contextlib.suppress(Exception):
                self._runtime.submit(client.aclose())
