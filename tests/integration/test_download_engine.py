"""Integration tests for Phase 3 download engine & Phase 4 reliability/recovery."""

import asyncio
import hashlib
import os
from pathlib import Path

import pytest
from tests.fixtures.http_server import LocalTestHttpServer, ServerRoute

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, DownloadStatus
from universal_downloader.core.events import EventBus
from universal_downloader.database.connection import DatabaseManager
from universal_downloader.database.repositories import DownloadRepository, SettingsRepository
from universal_downloader.downloaders.http_downloader import HttpDownloader
from universal_downloader.downloaders.media_downloader import MediaDownloader
from universal_downloader.downloaders.queue_manager import QueueManager
from universal_downloader.downloaders.resume_manager import ResumeManager
from universal_downloader.downloaders.retry_manager import RetryManager
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.extractors.direct_extractor import DirectHttpExtractor
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.models.download import DownloadOptions
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.services.cleanup_service import CleanupService
from universal_downloader.services.download_service import DownloadService
from universal_downloader.services.network_service import NetworkService


def build_stack(
    db: DatabaseManager,
    tmp_path: Path,
    *,
    registry: ExtractorRegistry | None = None,
    min_multipart_bytes: int = 64 * 1024,
    max_concurrent: int = 2,
    check_interval: float = 0.1,
) -> tuple[ConfigManager, DownloadService, QueueManager, DownloadRepository]:
    settings_repo = SettingsRepository(db)
    download_repo = DownloadRepository(db)
    event_bus = EventBus()
    config = ConfigManager(settings_repo, event_bus)
    config.update(
        config.settings.model_copy(
            update={
                "default_download_dir": str(tmp_path / "downloads"),
                "temp_dir": str(tmp_path / "temp"),
                "max_concurrent_downloads": max_concurrent,
                "chunks_per_download": 4,
                "desktop_notifications": False,
            }
        )
    )
    reg = registry or ExtractorRegistry([DirectHttpExtractor()])
    http_dl = HttpDownloader(download_repo, config, min_multipart_bytes=min_multipart_bytes)
    media_dl = MediaDownloader(config, http_dl)
    retry_mgr = RetryManager(base_delay=0.05, max_delay=0.2)
    resume_mgr = ResumeManager(download_repo, reg)
    net_svc = NetworkService(config, check_interval=check_interval)
    cleanup_svc = CleanupService(download_repo, config)
    queue = QueueManager(
        repo=download_repo,
        config=config,
        event_bus=event_bus,
        http_downloader=http_dl,
        media_downloader=media_dl,
        retry_manager=retry_mgr,
        resume_manager=resume_mgr,
        network_service=net_svc,
        cleanup_service=cleanup_svc,
    )
    service = DownloadService(queue, config)
    return config, service, queue, download_repo


async def wait_for_status(
    queue: QueueManager,
    task_id: str,
    target_statuses: set[DownloadStatus],
    timeout: float = 10.0,
) -> DownloadStatus:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        task = queue.get_task(task_id)
        if task and task.status in target_statuses:
            return task.status
        await asyncio.sleep(0.03)
    task = queue.get_task(task_id)
    raise TimeoutError(
        f"Task {task_id} did not reach {target_statuses}; current={task.status if task else None}"
    )


@pytest.mark.asyncio
async def test_four_chunk_parallel_download_and_duplicate_policy(
    tmp_db: DatabaseManager, tmp_path: Path
) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = os.urandom(512 * 1024)  # 512 KiB
        route = ServerRoute(content=payload, content_type="application/zip", supports_range=True)
        url = server.add_route("/bundle.zip", route)

        _, service, queue, _ = build_stack(tmp_db, tmp_path)
        media = MediaMetadata(
            url=url,
            extractor="direct_http",
            platform="127.0.0.1",
            content_type=ContentType.ARCHIVE,
            title="bundle",
            original_ext="zip",
            supports_range=True,
            content_length=len(payload),
            direct_url=url,
            filename_hint="bundle.zip",
        )

        terminal = {DownloadStatus.COMPLETED, DownloadStatus.FAILED}
        task1 = await service.enqueue_media(media, DownloadOptions())
        status = await wait_for_status(queue, task1.id, terminal)
        assert status == DownloadStatus.COMPLETED
        assert task1.destination_path is not None
        dest1 = Path(task1.destination_path)
        assert dest1.read_bytes() == payload
        # At least 1 HEAD probe + 4 Range GET requests
        assert route.requests_seen >= 5

        # Second download of same filename renames automatically
        task2 = await service.enqueue_media(media, DownloadOptions())
        status2 = await wait_for_status(queue, task2.id, terminal)
        assert status2 == DownloadStatus.COMPLETED
        assert task2.destination_path is not None
        assert Path(task2.destination_path).name == "bundle (1).zip"
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_non_range_server_falls_back_gracefully(
    tmp_db: DatabaseManager, tmp_path: Path
) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = b"PDFDATA-" * 20_000
        route = ServerRoute(content=payload, content_type="application/pdf", supports_range=False)
        url = server.add_route("/doc.pdf", route)

        _, service, queue, _ = build_stack(tmp_db, tmp_path)
        media = MediaMetadata(
            url=url,
            extractor="direct_http",
            platform="127.0.0.1",
            content_type=ContentType.DOCUMENT,
            title="doc",
            original_ext="pdf",
            direct_url=url,
            filename_hint="doc.pdf",
        )
        task = await service.enqueue_media(media, DownloadOptions())
        terminal = {DownloadStatus.COMPLETED, DownloadStatus.FAILED}
        status = await wait_for_status(queue, task.id, terminal)
        assert status == DownloadStatus.COMPLETED
        assert task.supports_resume is False
        assert task.status_note and "Single-connection" in task.status_note
        assert task.destination_path is not None
        assert Path(task.destination_path).read_bytes() == payload
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_pause_resume_and_restart_recovery(
    tmp_db: DatabaseManager, tmp_path: Path
) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = os.urandom(400 * 1024)
        route = ServerRoute(
            content=payload,
            content_type="application/octet-stream",
            supports_range=True,
            delay_per_chunk_s=0.05,
        )
        url = server.add_route("/slow.bin", route)

        _, service, queue, _ = build_stack(tmp_db, tmp_path)
        media = MediaMetadata(
            url=url,
            extractor="direct_http",
            platform="127.0.0.1",
            content_type=ContentType.DIRECT_FILE,
            title="slow",
            original_ext="bin",
            direct_url=url,
            filename_hint="slow.bin",
        )
        task = await service.enqueue_media(media, DownloadOptions())
        await wait_for_status(queue, task.id, {DownloadStatus.DOWNLOADING})
        await asyncio.sleep(0.12)
        await queue.pause(task.id)
        await wait_for_status(queue, task.id, {DownloadStatus.PAUSED})
        await queue.shutdown()

        # Simulate brand-new application process on same SQLite database
        _, _, queue2, _ = build_stack(tmp_db, tmp_path)
        queue2.load_persisted_tasks()
        restored = queue2.get_task(task.id)
        assert restored is not None
        assert restored.status == DownloadStatus.PAUSED
        # Partial files preserved on disk
        assert any(Path(restored.temp_dir).glob("*.part"))

        route.delay_per_chunk_s = 0.0
        await queue2.resume(task.id)
        terminal = {DownloadStatus.COMPLETED, DownloadStatus.FAILED}
        status = await wait_for_status(queue2, task.id, terminal)
        assert status == DownloadStatus.COMPLETED
        assert restored.destination_path is not None
        got_hash = hashlib.sha256(Path(restored.destination_path).read_bytes()).hexdigest()
        assert got_hash == hashlib.sha256(payload).hexdigest()
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_network_interruption_recovery(tmp_db: DatabaseManager, tmp_path: Path) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = os.urandom(300 * 1024)
        route = ServerRoute(
            content=payload,
            content_type="application/octet-stream",
            supports_range=True,
            drop_after_bytes=20_000,
            drop_count=2,
        )
        url = server.add_route("/flaky.bin", route)

        _, service, queue, _ = build_stack(tmp_db, tmp_path, check_interval=0.05)
        media = MediaMetadata(
            url=url,
            extractor="direct_http",
            platform="127.0.0.1",
            content_type=ContentType.DIRECT_FILE,
            title="flaky",
            original_ext="bin",
            direct_url=url,
            filename_hint="flaky.bin",
        )
        task = await service.enqueue_media(media, DownloadOptions())
        status = await wait_for_status(
            queue, task.id, {DownloadStatus.COMPLETED, DownloadStatus.FAILED}, timeout=12.0
        )
        assert status == DownloadStatus.COMPLETED
        assert task.destination_path is not None
        assert Path(task.destination_path).read_bytes() == payload
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_cancel_cleans_only_task_temp_dir(tmp_db: DatabaseManager, tmp_path: Path) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = os.urandom(300 * 1024)
        route = ServerRoute(
            content=payload,
            content_type="application/octet-stream",
            supports_range=True,
            delay_per_chunk_s=0.1,
        )
        url = server.add_route("/cancelme.bin", route)

        _, service, queue, _ = build_stack(tmp_db, tmp_path)
        existing_completed = tmp_path / "downloads" / "Others" / "keep_me.txt"
        existing_completed.parent.mkdir(parents=True, exist_ok=True)
        existing_completed.write_text("important", encoding="utf-8")

        media = MediaMetadata(
            url=url,
            extractor="direct_http",
            platform="127.0.0.1",
            content_type=ContentType.DIRECT_FILE,
            title="cancelme",
            original_ext="bin",
            direct_url=url,
            filename_hint="cancelme.bin",
        )
        task = await service.enqueue_media(media, DownloadOptions())
        await wait_for_status(queue, task.id, {DownloadStatus.DOWNLOADING})
        await queue.cancel(task.id)
        assert task.status == DownloadStatus.CANCELLED
        assert not Path(task.temp_dir).exists()
        assert existing_completed.exists()

        # Cancelled tasks cannot be resumed
        assert not await queue.resume(task.id)
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_concurrent_queue_and_corrupted_partial_recovery(
    tmp_db: DatabaseManager, tmp_path: Path
) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        p1 = os.urandom(150 * 1024)
        p2 = os.urandom(150 * 1024)
        p3 = os.urandom(150 * 1024)
        u1 = server.add_route("/f1.bin", ServerRoute(content=p1))
        u2 = server.add_route("/f2.bin", ServerRoute(content=p2))
        u3 = server.add_route("/f3.bin", ServerRoute(content=p3))

        _, service, queue, _ = build_stack(tmp_db, tmp_path, max_concurrent=2)
        tasks = []
        for idx, (u, expected) in enumerate([(u1, p1), (u2, p2), (u3, p3)], start=1):
            m = MediaMetadata(
                url=u,
                extractor="direct_http",
                platform="127.0.0.1",
                content_type=ContentType.DIRECT_FILE,
                title=f"f{idx}",
                original_ext="bin",
                direct_url=u,
                filename_hint=f"f{idx}.bin",
            )
            t = await service.enqueue_media(m, DownloadOptions())
            # Corrupt chunk_000.part intentionally before execution to verify safe reset
            if idx == 1:
                Path(t.temp_dir).mkdir(parents=True, exist_ok=True)
                (Path(t.temp_dir) / "chunk_000.part").write_bytes(b"X" * 999_999)
            tasks.append((t, expected))

        terminal = {DownloadStatus.COMPLETED, DownloadStatus.FAILED}
        for t, expected in tasks:
            st = await wait_for_status(queue, t.id, terminal)
            assert st == DownloadStatus.COMPLETED
            assert t.destination_path is not None
            assert Path(t.destination_path).read_bytes() == expected
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_expired_media_url_reextraction(tmp_db: DatabaseManager, tmp_path: Path) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = os.urandom(128 * 1024)
        expired_url = server.add_route(
            "/cdn/expired.mp4",
            ServerRoute(content=b"", fail_status_sequence=[403, 403]),
        )
        fresh_url = server.add_route(
            "/cdn/fresh.mp4",
            ServerRoute(content=payload, content_type="video/mp4", supports_range=True),
        )

        class _RefreshExtractor(BaseExtractor):
            name = "gallery_dl"
            priority = 10

            def can_handle(self, url: str) -> bool:
                return True

            async def analyze(
                self,
                url: str,
                *,
                cancel_event: asyncio.Event | None = None,
                proxy_url: str = "",
                timeout: float = 20.0,
            ) -> AnalysisResult:
                return AnalysisResult(
                    url=url,
                    extractor=self.name,
                    media=MediaMetadata(
                        url=url,
                        extractor=self.name,
                        platform="demo",
                        content_type=ContentType.SINGLE_VIDEO,
                        title="demo",
                        original_ext="mp4",
                        content_length=len(payload),
                        direct_url=fresh_url,
                        formats=[
                            FormatOption(
                                format_id="orig",
                                ext="mp4",
                                quality_label="Original",
                                media_url=fresh_url,
                            )
                        ],
                    ),
                )

        reg = ExtractorRegistry([_RefreshExtractor()])
        _, service, queue, _ = build_stack(tmp_db, tmp_path, registry=reg)
        media = MediaMetadata(
            url="https://demo.example.com/post/1",
            extractor="gallery_dl",
            platform="demo",
            content_type=ContentType.SINGLE_VIDEO,
            title="demo",
            original_ext="mp4",
            direct_url=expired_url,
            filename_hint="demo.mp4",
        )
        task = await service.enqueue_media(media, DownloadOptions())
        terminal = {DownloadStatus.COMPLETED, DownloadStatus.FAILED}
        st = await wait_for_status(queue, task.id, terminal)
        assert st == DownloadStatus.COMPLETED
        assert task.destination_path is not None
        assert Path(task.destination_path).read_bytes() == payload
    finally:
        await server.stop()
