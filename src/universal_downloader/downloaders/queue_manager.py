"""Persistent concurrent download queue with state machine, recovery, and throttling."""

import asyncio
import contextlib
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import (
    UI_PROGRESS_THROTTLE_SECONDS,
    DownloadStatus,
    DuplicatePolicy,
)
from universal_downloader.core.events import (
    EventBus,
    NotificationEvent,
    QueueOrderChangedEvent,
    TaskAddedEvent,
    TaskRemovedEvent,
    TaskUpdatedEvent,
)
from universal_downloader.core.exceptions import (
    DownloadCancelledError,
    DownloaderError,
    DownloadPausedError,
    ExpiredMediaURLError,
    FileIntegrityError,
    InvalidStateTransitionError,
    NetworkDisconnectedError,
)
from universal_downloader.core.state_machine import DownloadStateMachine
from universal_downloader.database.repositories import DownloadRepository
from universal_downloader.downloaders.base import DownloadResult, ProgressSnapshot
from universal_downloader.downloaders.http_downloader import HttpDownloader
from universal_downloader.downloaders.media_downloader import MediaDownloader
from universal_downloader.downloaders.resume_manager import ResumeManager
from universal_downloader.downloaders.retry_manager import RetryManager
from universal_downloader.models.download import DownloadTask
from universal_downloader.services.cleanup_service import CleanupService
from universal_downloader.services.network_service import NetworkService
from universal_downloader.services.notification_service import NotificationService
from universal_downloader.utils.file_utils import resolve_duplicate_path
from universal_downloader.utils.logging import get_logger

logger = get_logger("downloaders.queue")

PostProcessor = Callable[
    [
        DownloadTask,
        DownloadResult,
        asyncio.Event,
        Callable[[DownloadStatus, str | None], Awaitable[None]],
    ],
    Awaitable[Path],
]


class QueueManager:
    """Orchestrates concurrent download tasks, queue order, pause/resume/cancel, and recovery."""

    def __init__(
        self,
        repo: DownloadRepository,
        config: ConfigManager,
        event_bus: EventBus,
        http_downloader: HttpDownloader,
        media_downloader: MediaDownloader,
        retry_manager: RetryManager,
        resume_manager: ResumeManager,
        network_service: NetworkService,
        cleanup_service: CleanupService,
        post_processor: PostProcessor | None = None,
        notification_service: NotificationService | None = None,
    ) -> None:
        self._repo = repo
        self._config = config
        self._event_bus = event_bus
        self._http_downloader = http_downloader
        self._media_downloader = media_downloader
        self._retry_manager = retry_manager
        self._resume_manager = resume_manager
        self._network_service = network_service
        self._cleanup_service = cleanup_service
        self._post_processor = post_processor
        self._notification_service = notification_service

        self._tasks: dict[str, DownloadTask] = {}
        self._task_locks: dict[str, asyncio.Lock] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._pause_events: dict[str, asyncio.Event] = {}
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._last_ui_emit: dict[str, float] = {}
        self._scheduler_lock = asyncio.Lock()
        self._shutting_down = False

    def set_post_processor(self, processor: PostProcessor) -> None:
        self._post_processor = processor

    def load_persisted_tasks(self) -> None:
        """Load all persisted tasks into memory and recover interrupted ones."""
        restored_queue = self._resume_manager.restore_on_startup(
            auto_resume=self._config.settings.auto_resume_on_startup
        )
        for task in self._repo.list_tasks():
            self._tasks[task.id] = task
            self._task_locks.setdefault(task.id, asyncio.Lock())
            self._cancel_events.setdefault(task.id, asyncio.Event())
            self._pause_events.setdefault(task.id, asyncio.Event())
            if task.status == DownloadStatus.CANCELLED:
                self._cancel_events[task.id].set()
        if restored_queue:
            logger.info("Restored %d queued/interrupted task(s) on startup.", len(restored_queue))

    async def start_pending_tasks(self) -> None:
        """Trigger queue scheduling (called after startup recovery or settings update)."""
        await self._schedule_next()

    def get_all_tasks(self) -> list[DownloadTask]:
        return sorted(self._tasks.values(), key=lambda t: (t.queue_order, t.created_at))

    def get_task(self, task_id: str) -> DownloadTask | None:
        return self._tasks.get(task_id)

    async def enqueue(self, task: DownloadTask) -> DownloadTask:
        """Persist a new task as QUEUED and schedule available worker slots."""
        if task.queue_order <= 0:
            task.queue_order = self._repo.next_queue_order()
        self._repo.add_task(task)
        self._tasks[task.id] = task
        self._task_locks[task.id] = asyncio.Lock()
        self._cancel_events[task.id] = asyncio.Event()
        self._pause_events[task.id] = asyncio.Event()
        self._event_bus.publish(TaskAddedEvent(task_id=task.id))
        self._emit_task_update(task, force=True)
        await self._schedule_next()
        return task

    async def pause(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        lock = self._task_locks[task_id]
        async with lock:
            if task.status in {
                DownloadStatus.COMPLETED,
                DownloadStatus.CANCELLED,
                DownloadStatus.FAILED,
                DownloadStatus.PAUSED,
            }:
                return False
            self._pause_events[task_id].set()
            if task.status in {
                DownloadStatus.QUEUED,
                DownloadStatus.WAITING_FOR_NETWORK,
                DownloadStatus.RETRYING,
            }:
                self._transition(task, DownloadStatus.PAUSED, note="Paused by user.")
                worker = self._workers.get(task_id)
                if worker and not worker.done():
                    worker.cancel()
        return True

    async def resume(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        lock = self._task_locks[task_id]
        async with lock:
            if task.status not in {
                DownloadStatus.PAUSED,
                DownloadStatus.WAITING_FOR_NETWORK,
            }:
                return False
            if self._cancel_events[task_id].is_set():
                return False
            self._pause_events[task_id].clear()
            self._transition(task, DownloadStatus.QUEUED, note="Resumed; waiting for slot.")
        await self._schedule_next()
        return True

    async def retry(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        lock = self._task_locks[task_id]
        async with lock:
            if task.status != DownloadStatus.FAILED:
                return False
            self._cancel_events[task_id].clear()
            self._pause_events[task_id].clear()
            task.retry_count = 0
            task.error_code = None
            task.error_message = None
            task.error_details = None
            self._transition(task, DownloadStatus.QUEUED, note="Retrying download.")
        await self._schedule_next()
        return True

    async def cancel(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        lock = self._task_locks[task_id]
        async with lock:
            if task.status in {DownloadStatus.COMPLETED, DownloadStatus.CANCELLED}:
                return False
            self._cancel_events[task_id].set()
            worker = self._workers.get(task_id)
            if worker is None or worker.done():
                self._finalize_cancellation(task)
            else:
                self._transition(task, DownloadStatus.CANCELLED, note="Cancelled by user.")
                worker.cancel()
        if worker is not None and not worker.done():
            with contextlib.suppress(TimeoutError, asyncio.CancelledError, Exception):
                await asyncio.wait_for(asyncio.shield(worker), timeout=5.0)
            async with lock:
                self._cleanup_service.cleanup_task_temp(task)
        await self._schedule_next()
        return True

    async def pause_all(self) -> None:
        for task in self.get_all_tasks():
            await self.pause(task.id)

    async def resume_all(self) -> None:
        for task in self.get_all_tasks():
            if task.status == DownloadStatus.PAUSED:
                await self.resume(task.id)

    async def cancel_all(self) -> None:
        for task in self.get_all_tasks():
            if task.status not in {DownloadStatus.COMPLETED, DownloadStatus.CANCELLED}:
                await self.cancel(task.id)

    async def reorder_tasks(self, ordered_ids: list[str]) -> None:
        """Update queue order for pending/all tasks and persist."""
        existing = [tid for tid in ordered_ids if tid in self._tasks]
        remaining = [t.id for t in self.get_all_tasks() if t.id not in existing]
        final_order = existing + remaining
        for idx, tid in enumerate(final_order, start=1):
            self._tasks[tid].queue_order = idx
        self._repo.update_queue_orders(final_order)
        self._event_bus.publish(QueueOrderChangedEvent(task_ids=final_order))

    async def remove_from_history(self, task_id: str, *, delete_file: bool = False) -> bool:
        """Remove a task from persistent history (never deletes completed file unless asked)."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task.status not in {
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
            DownloadStatus.PAUSED,
            DownloadStatus.QUEUED,
        }:
            await self.cancel(task_id)

        self._cleanup_service.cleanup_task_temp(task)
        if delete_file and task.destination_path:
            dest = Path(task.destination_path)
            if dest.is_file():
                dest.unlink(missing_ok=True)

        self._repo.delete_task(task_id)
        self._tasks.pop(task_id, None)
        self._task_locks.pop(task_id, None)
        self._cancel_events.pop(task_id, None)
        self._pause_events.pop(task_id, None)
        self._event_bus.publish(TaskRemovedEvent(task_id=task_id))
        return True

    async def shutdown(self) -> None:
        """Safely pause active workers on application exit while preserving resumable chunks."""
        self._shutting_down = True
        active_workers = [w for w in self._workers.values() if not w.done()]
        for tid, worker in list(self._workers.items()):
            if not worker.done():
                self._pause_events[tid].set()
        if active_workers:
            await asyncio.wait(active_workers, timeout=5.0)

    async def _schedule_next(self) -> None:
        if self._shutting_down:
            return
        async with self._scheduler_lock:
            max_active = self._config.settings.max_concurrent_downloads
            running_count = sum(
                1 for w in self._workers.values() if not w.done()
            )
            if running_count >= max_active:
                return

            queued = [
                t for t in self.get_all_tasks() if t.status == DownloadStatus.QUEUED
            ]
            for task in queued:
                if running_count >= max_active:
                    break
                if task.id in self._workers and not self._workers[task.id].done():
                    continue
                if self._cancel_events[task.id].is_set():
                    continue
                self._pause_events[task.id].clear()
                worker = asyncio.create_task(self._run_task(task.id))
                self._workers[task.id] = worker
                running_count += 1

    async def _run_task(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            return
        lock = self._task_locks[task_id]
        cancel_event = self._cancel_events[task_id]
        pause_event = self._pause_events[task_id]

        try:
            while not cancel_event.is_set() and not pause_event.is_set():
                try:
                    async with lock:
                        if cancel_event.is_set():
                            raise DownloadCancelledError("Download cancelled.")
                        if pause_event.is_set():
                            raise DownloadPausedError("Download paused.")
                        if task.status in {
                            DownloadStatus.QUEUED,
                            DownloadStatus.RETRYING,
                            DownloadStatus.WAITING_FOR_NETWORK,
                            DownloadStatus.ANALYZING,
                        }:
                            self._transition(
                                task, DownloadStatus.DOWNLOADING, note=task.status_note
                            )

                    downloader = (
                        self._http_downloader
                        if task.extractor == "direct_http"
                        else self._media_downloader
                    )

                    def on_progress(snap: ProgressSnapshot) -> None:
                        if cancel_event.is_set() or pause_event.is_set():
                            return
                        task.downloaded_bytes = snap.downloaded_bytes
                        if snap.total_bytes is not None:
                            task.total_bytes = snap.total_bytes
                        if task.total_bytes and task.total_bytes > 0:
                            pct = (snap.downloaded_bytes / task.total_bytes) * 100.0
                            task.progress_percent = min(100.0, pct)
                        task.speed_bps = snap.speed_bps
                        task.eta_seconds = snap.eta_seconds
                        task.active_connections = snap.active_connections
                        if snap.status_note:
                            task.status_note = snap.status_note
                        self._emit_task_update(task, force=False)

                    dl_result = await downloader.download(
                        task, on_progress, cancel_event, pause_event
                    )

                    if cancel_event.is_set():
                        raise DownloadCancelledError("Download cancelled.")

                    # Optional post-processing (FFmpeg merge / conversion / Pillow)
                    final_temp_file = dl_result.primary_file
                    if self._post_processor is not None:

                        async def set_stage(stage: DownloadStatus, note: str | None) -> None:
                            async with lock:
                                self._transition(task, stage, note=note)

                        final_temp_file = await self._post_processor(
                            task, dl_result, cancel_event, set_stage
                        )

                    # Verification stage
                    async with lock:
                        self._transition(task, DownloadStatus.VERIFYING, note="Verifying file...")

                    verified_dest = await asyncio.to_thread(
                        self._verify_and_move_to_destination,
                        task,
                        final_temp_file,
                        dl_result,
                    )

                    async with lock:
                        task.destination_path = str(verified_dest)
                        task.filename = verified_dest.name
                        final_size = verified_dest.stat().st_size
                        task.total_bytes = final_size
                        task.downloaded_bytes = final_size
                        task.progress_percent = 100.0
                        task.speed_bps = 0.0
                        task.eta_seconds = 0
                        task.active_connections = 0
                        task.completed_at = datetime.now(UTC).isoformat()
                        completion_note = (
                            "Completed (Single-connection; Range not supported)"
                            if not task.supports_resume and task.extractor == "direct_http"
                            else "Completed"
                        )
                        self._transition(task, DownloadStatus.COMPLETED, note=completion_note)
                        self._cleanup_service.cleanup_task_temp(task)

                    if self._notification_service is not None:
                        self._notification_service.notify_completed(task.filename)
                    else:
                        s = self._config.settings
                        if s.desktop_notifications and s.notify_on_complete:
                            self._event_bus.publish(
                                NotificationEvent(
                                    title="Download Complete",
                                    message=task.filename,
                                    level="success",
                                )
                            )
                    return

                except DownloadPausedError:
                    async with lock:
                        task.speed_bps = 0.0
                        task.active_connections = 0
                        task.eta_seconds = None
                        if task.status != DownloadStatus.PAUSED:
                            self._transition(task, DownloadStatus.PAUSED, note="Paused")
                    return

                except (DownloadCancelledError, asyncio.CancelledError):
                    async with lock:
                        if cancel_event.is_set() or task.status == DownloadStatus.CANCELLED:
                            self._finalize_cancellation(task)
                        elif pause_event.is_set():
                            task.speed_bps = 0.0
                            task.active_connections = 0
                            if task.status != DownloadStatus.PAUSED:
                                self._transition(task, DownloadStatus.PAUSED, note="Paused")
                    return

                except ExpiredMediaURLError as exc:
                    refreshed = await self._try_refresh_expired(task, lock, exc)
                    if refreshed:
                        continue
                    await self._handle_failure(task, lock, exc)
                    return

                except NetworkDisconnectedError:
                    if pause_event.is_set():
                        continue
                    async with lock:
                        task.speed_bps = 0.0
                        task.active_connections = 0
                        self._transition(
                            task,
                            DownloadStatus.WAITING_FOR_NETWORK,
                            note="Waiting for network connection...",
                        )
                    reachable = await self._network_service.wait_until_reachable(
                        task.url, cancel_event, pause_event
                    )
                    if not reachable:
                        continue
                    async with lock:
                        if not cancel_event.is_set() and not pause_event.is_set():
                            self._transition(
                                task,
                                DownloadStatus.RETRYING,
                                note="Network restored; resuming download...",
                            )
                    continue

                except DownloaderError as exc:
                    if self._retry_manager.is_transient_retryable(exc) and (
                        task.retry_count < self._config.settings.max_retries
                    ):
                        await self._sleep_before_retry(task, lock, exc, cancel_event, pause_event)
                        continue
                    await self._handle_failure(task, lock, exc)
                    return

                except Exception as exc:
                    logger.exception("Unexpected error running download task %s", task.id)
                    wrapped = DownloaderError(
                        "An unexpected error occurred during download.",
                        details=str(exc),
                    )
                    await self._handle_failure(task, lock, wrapped)
                    return
        finally:
            self._workers.pop(task_id, None)
            if not self._shutting_down:
                resched = asyncio.create_task(self._schedule_next())
                self._bg_tasks.add(resched)
                resched.add_done_callback(self._bg_tasks.discard)

    async def _try_refresh_expired(
        self, task: DownloadTask, lock: asyncio.Lock, exc: ExpiredMediaURLError
    ) -> bool:
        max_retries = max(1, self._config.settings.max_retries)
        if task.retry_count >= max_retries:
            return False
        async with lock:
            task.retry_count += 1
            self._transition(task, DownloadStatus.RETRYING, note="Refreshing expired URL...")
        try:
            settings = self._config.settings
            return await self._resume_manager.refresh_expired_url(
                task,
                proxy_url=settings.proxy_url,
                timeout=settings.connection_timeout,
            )
        except Exception as refresh_exc:
            logger.warning("Failed refreshing URL for %s: %s", task.id, refresh_exc)
            return False

    async def _sleep_before_retry(
        self,
        task: DownloadTask,
        lock: asyncio.Lock,
        exc: Exception,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> None:
        async with lock:
            task.retry_count += 1
            delay = self._retry_manager.compute_delay(task.retry_count - 1, exc)
            task.speed_bps = 0.0
            task.active_connections = 0
            self._transition(
                task,
                DownloadStatus.RETRYING,
                note=f"Retrying in {delay:.1f}s (attempt {task.retry_count})...",
            )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                self._network_service._wait_for_either(cancel_event, pause_event),
                timeout=delay,
            )

    async def _handle_failure(
        self, task: DownloadTask, lock: asyncio.Lock, exc: DownloaderError
    ) -> None:
        async with lock:
            task.speed_bps = 0.0
            task.active_connections = 0
            task.eta_seconds = None
            task.error_code = exc.code
            task.error_message = exc.user_message
            task.error_details = exc.details
            self._transition(task, DownloadStatus.FAILED, note=exc.user_message)
        if self._notification_service is not None:
            self._notification_service.notify_failed(task.title, exc.user_message)
        else:
            s = self._config.settings
            if s.desktop_notifications and s.notify_on_failed:
                self._event_bus.publish(
                    NotificationEvent(
                        title="Download Failed",
                        message=f"{task.title}: {exc.user_message}",
                        level="error",
                    )
                )

    def _finalize_cancellation(self, task: DownloadTask) -> None:
        task.speed_bps = 0.0
        task.active_connections = 0
        task.eta_seconds = None
        if task.status != DownloadStatus.CANCELLED:
            try:
                self._transition(task, DownloadStatus.CANCELLED, note="Cancelled by user.")
            except InvalidStateTransitionError:
                task.status = DownloadStatus.CANCELLED
                self._repo.update_task(task)
        self._cleanup_service.cleanup_task_temp(task)

    def _verify_and_move_to_destination(
        self,
        task: DownloadTask,
        source_file: Path,
        dl_result: DownloadResult,
    ) -> Path:
        if not source_file.exists():
            raise FileIntegrityError(
                "Downloaded output file could not be found for verification.",
                details=f"Missing {source_file}",
            )

        actual_size = source_file.stat().st_size
        if actual_size == 0 and task.total_bytes not in (0, None):
            raise FileIntegrityError("Downloaded file is unexpectedly empty.")

        if (
            task.extractor == "direct_http"
            and task.total_bytes is not None
            and actual_size != task.total_bytes
        ):
            raise FileIntegrityError(
                f"Downloaded file size ({actual_size}) != expected ({task.total_bytes})."
            )

        dest_dir = Path(task.destination_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_name = source_file.name if source_file.suffix else task.filename
        policy = self._config.settings.duplicate_policy
        target_path, should_skip = resolve_duplicate_path(dest_dir, final_name, policy)
        if should_skip and policy == DuplicatePolicy.SKIP and target_path.exists():
            return target_path

        shutil.move(str(source_file), str(target_path))

        # Move auxiliary files (thumbnails, external subtitles) cleanly beside final file
        for aux in dl_result.auxiliary_files:
            if not aux.exists() or aux == source_file:
                continue
            aux_target, aux_skip = resolve_duplicate_path(
                dest_dir, aux.name, DuplicatePolicy.RENAME
            )
            if not aux_skip:
                shutil.move(str(aux), str(aux_target))

        return target_path

    def _transition(
        self, task: DownloadTask, target: DownloadStatus, *, note: str | None = None
    ) -> None:
        DownloadStateMachine.assert_transition(task.status, target)
        task.status = target
        if note is not None:
            task.status_note = note
        self._repo.update_task(task)
        self._emit_task_update(task, force=True)

    def _emit_task_update(self, task: DownloadTask, *, force: bool) -> None:
        now = time.monotonic()
        last = self._last_ui_emit.get(task.id, 0.0)
        if not force and (now - last) < UI_PROGRESS_THROTTLE_SECONDS:
            return
        self._last_ui_emit[task.id] = now
        self._event_bus.publish(
            TaskUpdatedEvent(
                task_id=task.id,
                status=task.status,
                downloaded_bytes=task.downloaded_bytes,
                total_bytes=task.total_bytes,
                progress_percent=task.progress_percent,
                speed_bps=task.speed_bps,
                eta_seconds=task.eta_seconds,
                active_connections=task.active_connections,
                status_note=task.status_note,
                error_message=task.error_message,
                error_details=task.error_details,
            )
        )
