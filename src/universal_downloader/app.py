"""Application bootstrap and composition root."""

import contextlib
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from universal_downloader.core.async_runtime import AsyncRuntime
from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import APP_NAME, APP_VERSION
from universal_downloader.core.events import EventBus
from universal_downloader.database.connection import DatabaseManager
from universal_downloader.database.repositories import DownloadRepository, SettingsRepository
from universal_downloader.downloaders.http_downloader import HttpDownloader
from universal_downloader.downloaders.media_downloader import MediaDownloader
from universal_downloader.downloaders.queue_manager import QueueManager
from universal_downloader.downloaders.resume_manager import ResumeManager
from universal_downloader.downloaders.retry_manager import RetryManager
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.services.analysis_service import AnalysisService
from universal_downloader.services.cleanup_service import CleanupService
from universal_downloader.services.conversion_service import ConversionService
from universal_downloader.services.download_service import DownloadService
from universal_downloader.services.network_service import NetworkService
from universal_downloader.services.notification_service import NotificationService
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.ui.main_window import MainWindow
from universal_downloader.ui.themes.theme import apply_theme
from universal_downloader.utils.logging import get_logger, setup_logging
from universal_downloader.utils.platform_utils import patch_yt_dlp_windows_popen


class ApplicationContext:
    """Holds initialized core services and manages graceful shutdown."""

    def __init__(self) -> None:
        self.db = DatabaseManager()
        self.event_bus = EventBus()
        self.settings_repo = SettingsRepository(self.db)
        self.download_repo = DownloadRepository(self.db)
        self.config = ConfigManager(self.settings_repo, self.event_bus)
        setup_logging(self.config.settings.log_level)
        patch_yt_dlp_windows_popen()
        self.logger = get_logger("app")

        self.runtime = AsyncRuntime()
        self.runtime.start()

        self.registry = ExtractorRegistry()
        self.analysis_service = AnalysisService(self.registry, self.config)
        self.http_downloader = HttpDownloader(self.download_repo, self.config)
        self.media_downloader = MediaDownloader(self.config, self.http_downloader)
        self.retry_manager = RetryManager()
        self.resume_manager = ResumeManager(self.download_repo, self.registry)
        self.network_service = NetworkService(self.config)
        self.cleanup_service = CleanupService(self.download_repo, self.config)
        self.conversion_service = ConversionService(self.config)
        self.notification_service = NotificationService(self.config, self.event_bus)

        self.queue_manager = QueueManager(
            repo=self.download_repo,
            config=self.config,
            event_bus=self.event_bus,
            http_downloader=self.http_downloader,
            media_downloader=self.media_downloader,
            retry_manager=self.retry_manager,
            resume_manager=self.resume_manager,
            network_service=self.network_service,
            cleanup_service=self.cleanup_service,
            post_processor=self.conversion_service.process_download,
            notification_service=self.notification_service,
        )
        self.download_service = DownloadService(self.queue_manager, self.config)

        self.queue_manager.load_persisted_tasks()
        self.runtime.submit(self.queue_manager.start_pending_tasks())
        self.logger.info("%s %s initialized.", APP_NAME, APP_VERSION)

    def shutdown(self) -> None:
        with contextlib.suppress(Exception):
            self.runtime.submit(self.queue_manager.shutdown()).result(timeout=6.0)
        self.runtime.stop()
        self.db.close()
        self.logger.info("%s shut down cleanly.", APP_NAME)


def run_gui(argv: list[str] | None = None) -> int:
    """Launch the PySide6 desktop GUI."""
    qt_app = QApplication(argv or sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setApplicationVersion(APP_VERSION)

    ctx = ApplicationContext()
    apply_theme(
        qt_app,
        ctx.config.settings.theme,
        glass_effect=ctx.config.settings.glass_effect,
        has_custom_bg=bool(ctx.config.settings.custom_background_path),
    )

    controller = AppController(
        runtime=ctx.runtime,
        config=ctx.config,
        event_bus=ctx.event_bus,
        analysis_service=ctx.analysis_service,
        download_service=ctx.download_service,
        cleanup_service=ctx.cleanup_service,
    )

    window = MainWindow(controller)
    if ctx.config.settings.start_minimized:
        window.showMinimized()
    else:
        window.show()

    if ctx.config.settings.auto_check_updates:
        QTimer.singleShot(2500, lambda: controller.check_for_updates(user_initiated=False))

    try:
        return qt_app.exec()
    finally:
        controller.dispose()
        ctx.shutdown()
