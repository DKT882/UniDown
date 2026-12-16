"""PySide6 UI tests covering Home, Preview, Playlist, Download Manager, and Settings."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from universal_downloader.core.async_runtime import AsyncRuntime
from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, DownloadStatus, ThemeMode
from universal_downloader.core.events import EventBus
from universal_downloader.database.connection import DatabaseManager
from universal_downloader.database.repositories import DownloadRepository, SettingsRepository
from universal_downloader.downloaders.http_downloader import HttpDownloader
from universal_downloader.downloaders.media_downloader import MediaDownloader
from universal_downloader.downloaders.queue_manager import QueueManager
from universal_downloader.downloaders.resume_manager import ResumeManager
from universal_downloader.downloaders.retry_manager import RetryManager
from universal_downloader.extractors.direct_extractor import DirectHttpExtractor
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.models.download import DownloadOptions, DownloadTask
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.models.playlist import PlaylistInfo, PlaylistItem
from universal_downloader.services.analysis_service import AnalysisService
from universal_downloader.services.cleanup_service import CleanupService
from universal_downloader.services.download_service import DownloadService
from universal_downloader.services.network_service import NetworkService
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.ui.main_window import MainWindow
from universal_downloader.ui.themes.theme import apply_theme


@pytest.fixture
def ui_window(
    qtbot, tmp_db: DatabaseManager, tmp_path: Path
) -> tuple[MainWindow, AppController, QueueManager]:
    settings_repo = SettingsRepository(tmp_db)
    download_repo = DownloadRepository(tmp_db)
    event_bus = EventBus()
    config = ConfigManager(settings_repo, event_bus)
    config.update(
        config.settings.model_copy(
            update={
                "default_download_dir": str(tmp_path / "downloads"),
                "temp_dir": str(tmp_path / "temp"),
                "desktop_notifications": False,
            }
        )
    )
    runtime = AsyncRuntime()
    runtime.start()
    registry = ExtractorRegistry([DirectHttpExtractor()])
    analysis_svc = AnalysisService(registry, config)
    http_dl = HttpDownloader(download_repo, config)
    media_dl = MediaDownloader(config, http_dl)
    queue = QueueManager(
        repo=download_repo,
        config=config,
        event_bus=event_bus,
        http_downloader=http_dl,
        media_downloader=media_dl,
        retry_manager=RetryManager(),
        resume_manager=ResumeManager(download_repo, registry),
        network_service=NetworkService(config),
        cleanup_service=CleanupService(download_repo, config),
    )
    dl_svc = DownloadService(queue, config)
    controller = AppController(
        runtime, config, event_bus, analysis_svc, dl_svc, CleanupService(download_repo, config)
    )
    window = MainWindow(controller)
    qtbot.addWidget(window)

    yield window, controller, queue

    controller.dispose()
    runtime.submit(queue.shutdown()).result(timeout=3.0)
    runtime.stop()


def test_home_screen_dynamic_button_and_clipboard_validation(qtbot, ui_window) -> None:
    window, _controller, _queue = ui_window
    home = window.home_screen

    assert home.action_btn.text() == "Paste from Clipboard"
    assert home.url_input.placeholderText() == "Paste any media or file link here..."

    home.url_input.setText("https://example.com/video.mp4")
    assert home.action_btn.text() == "Search"

    home.url_input.clear()
    assert home.action_btn.text() == "Paste from Clipboard"

    # Invalid clipboard text triggers non-blocking inline error
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    clipboard.setText("not a valid url")
    qtbot.mouseClick(home.action_btn, Qt.MouseButton.LeftButton)
    assert home.error_container.isVisibleTo(home) or home.error_label.text() != ""
    assert "valid HTTP" in home.error_label.text()


def test_preview_screen_hides_irrelevant_options_for_pdf(qtbot, ui_window) -> None:
    window, _controller, _queue = ui_window
    pdf_meta = MediaMetadata(
        url="https://example.com/report.pdf",
        extractor="direct_http",
        platform="example.com",
        content_type=ContentType.DOCUMENT,
        title="Annual Report",
        original_ext="pdf",
        content_length=250_000,
        supports_range=True,
        direct_url="https://example.com/report.pdf",
        filename_hint="report.pdf",
    )
    window.preview_screen.load_media(pdf_meta)
    window.show_screen("preview")

    assert not window.preview_screen.quality_row.isVisibleTo(window.preview_screen)
    assert not window.preview_screen.bitrate_row.isVisibleTo(window.preview_screen)
    assert not window.preview_screen.extras_widget.isVisibleTo(window.preview_screen)

    video_meta = MediaMetadata(
        url="https://youtube.com/watch?v=1",
        extractor="yt_dlp",
        platform="Youtube",
        content_type=ContentType.SINGLE_VIDEO,
        title="Demo Video",
        duration_seconds=90,
        available_resolutions=["1080p", "720p"],
        formats=[
            FormatOption(
                format_id="137",
                ext="mp4",
                quality_label="1080p",
                resolution="1080p",
                height=1080,
                fps=60,
                vcodec="avc1",
                has_video=True,
                filesize_bytes=10_000_000,
            )
        ],
    )
    window.preview_screen.load_media(video_meta)
    assert window.preview_screen.quality_row.isVisibleTo(window.preview_screen)
    assert window.preview_screen.quality_combo.count() == 3  # Best + 1080p + 720p

    # Switch to Audio only and Original modes and verify source streams are populated
    video_meta_multi = MediaMetadata(
        url="https://youtube.com/watch?v=2",
        extractor="yt_dlp",
        platform="Youtube",
        content_type=ContentType.SINGLE_VIDEO,
        title="Multi Stream",
        available_resolutions=["1080p"],
        formats=[
            FormatOption(
                format_id="137",
                ext="mp4",
                quality_label="1080p",
                resolution="1080p",
                height=1080,
                vcodec="avc1",
                has_video=True,
                is_video_only=True,
            ),
            FormatOption(
                format_id="248",
                ext="webm",
                quality_label="1080p",
                resolution="1080p",
                height=1080,
                vcodec="vp9",
                has_video=True,
                is_video_only=True,
            ),
            FormatOption(
                format_id="140",
                ext="m4a",
                quality_label="128 kbps audio",
                acodec="mp4a",
                audio_bitrate_kbps=128,
                has_audio=True,
                is_audio_only=True,
            ),
        ],
    )
    window.preview_screen.load_media(video_meta_multi)
    assert window.preview_screen.quality_combo.count() == 3  # Best + 1080p avc1 + 1080p vp9
    audio_idx = window.preview_screen.category_combo.findData("audio")
    window.preview_screen.category_combo.setCurrentIndex(audio_idx)
    assert window.preview_screen.quality_row.isVisibleTo(window.preview_screen)
    assert window.preview_screen.quality_combo.count() == 2  # Best audio + 128 kbps m4a


def test_playlist_screen_selection_and_resilience(qtbot, ui_window) -> None:
    window, controller, _queue = ui_window
    playlist = PlaylistInfo(
        url="https://youtube.com/playlist?list=PL1",
        extractor="yt_dlp",
        platform="Youtube",
        title="My Playlist",
        item_count=3,
        items=[
            PlaylistItem(index=1, url="https://youtube.com/watch?v=1", title="One", selected=True),
            PlaylistItem(
                index=2,
                url="",
                title="Private",
                is_available=False,
                unavailable_reason="Private",
                selected=False,
            ),
            PlaylistItem(
                index=3, url="https://youtube.com/watch?v=3", title="Three", selected=True
            ),
        ],
    )
    window.playlist_screen.load_playlist(playlist)
    window.show_screen("playlist")

    assert window.playlist_screen.model.rowCount() == 3
    assert window.playlist_screen.model.selected_count() == 2

    qtbot.mouseClick(window.playlist_screen.deselect_all_btn, Qt.MouseButton.LeftButton)
    assert window.playlist_screen.model.selected_count() == 0

    qtbot.mouseClick(window.playlist_screen.select_all_btn, Qt.MouseButton.LeftButton)
    assert window.playlist_screen.model.selected_count() == 2

    # Enqueue directly via DownloadService synchronously through controller runtime
    fut = controller._runtime.submit(
        controller._download_service.enqueue_playlist(
            playlist,
            playlist.items,
            DownloadOptions(category="video", output_format="mp4", target_resolution="720p"),
        )
    )
    tasks = fut.result(timeout=3.0)
    assert len(tasks) == 2
    valid_states = {DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING, DownloadStatus.FAILED}
    assert all(t.status in valid_states for t in tasks)


def test_settings_and_theme_switching(qtbot, ui_window) -> None:
    window, controller, _queue = ui_window
    settings_screen = window.settings_screen

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    assert apply_theme(app, ThemeMode.DARK) == ThemeMode.DARK
    assert apply_theme(app, ThemeMode.LIGHT) == ThemeMode.LIGHT

    settings_screen.chunks_combo.setCurrentIndex(settings_screen.chunks_combo.findData(8))
    qtbot.mouseClick(settings_screen.save_btn, Qt.MouseButton.LeftButton)
    assert controller.config.settings.chunks_per_download == 8
    assert "FFmpeg:" in settings_screen.diagnostics_box.toPlainText()


def test_gui_remains_responsive_during_background_work(qtbot, ui_window) -> None:
    window, controller, _queue = ui_window
    window.show()

    # Submit a slow background coroutine and ensure Qt event loop processes clicks immediately
    async def slow_bg() -> int:
        import asyncio
        await asyncio.sleep(0.25)
        return 42

    fut = controller._runtime.submit(slow_bg())
    qtbot.mouseClick(window.settings_nav_btn, Qt.MouseButton.LeftButton)
    assert window.stack.currentWidget() is window.settings_screen
    qtbot.mouseClick(window.home_nav_btn, Qt.MouseButton.LeftButton)
    assert window.stack.currentWidget() is window.home_screen
    assert fut.result(timeout=2.0) == 42


def test_playlist_individual_toggle_and_override(qtbot, ui_window) -> None:
    window, controller, _queue = ui_window
    playlist = PlaylistInfo(
        url="https://youtube.com/playlist?list=PL2",
        extractor="yt_dlp",
        platform="Youtube",
        title="Custom Selection",
        item_count=3,
        items=[
            PlaylistItem(
                index=1, url="https://youtube.com/watch?v=1", title="First", selected=True
            ),
            PlaylistItem(
                index=2,
                url="https://youtube.com/watch?v=2",
                title="Second",
                selected=True,
                override_format="mkv",
                override_quality="480p",
            ),
            PlaylistItem(
                index=3, url="https://youtube.com/watch?v=3", title="Third", selected=True
            ),
        ],
    )
    window.playlist_screen.load_playlist(playlist)
    # Deselect item #1 via Qt model setData
    idx0 = window.playlist_screen.model.index(0, 0)
    window.playlist_screen.model.setData(
        idx0, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert window.playlist_screen.model.selected_count() == 2

    fut = controller._runtime.submit(
        controller._download_service.enqueue_playlist(
            playlist,
            playlist.items,
            DownloadOptions(category="video", output_format="mp4", target_resolution="1080p"),
        )
    )
    tasks = fut.result(timeout=3.0)
    assert len(tasks) == 2
    assert tasks[0].title == "Second"
    assert tasks[0].selected_format == "mkv"
    assert tasks[0].selected_quality == "480p"
    assert tasks[1].title == "Third"
    assert tasks[1].selected_format == "mp4"


def test_download_manager_filter_search_and_remove_preserves_file(
    qtbot, ui_window, tmp_path: Path
) -> None:
    window, controller, queue = ui_window
    completed_file = tmp_path / "downloads" / "Others" / "kept.bin"
    completed_file.parent.mkdir(parents=True, exist_ok=True)
    completed_file.write_bytes(b"safe-data")

    task = DownloadTask(
        url="https://example.com/kept.bin",
        extractor="direct_http",
        content_type=ContentType.DIRECT_FILE,
        title="Kept Archive",
        platform="example.com",
        destination_dir=str(completed_file.parent),
        destination_path=str(completed_file),
        temp_dir=str(tmp_path / "temp" / "t1"),
        filename="kept.bin",
        status=DownloadStatus.COMPLETED,
        progress_percent=100.0,
    )
    queue._repo.add_task(task)
    queue._tasks[task.id] = task
    window.downloads_screen.refresh()

    assert task.id in window.downloads_screen._cards
    window.downloads_screen.search_input.setText("nonexistent")
    assert not window.downloads_screen._cards[task.id].isVisibleTo(window.downloads_screen)
    window.downloads_screen.search_input.clear()
    window.downloads_screen._set_filter("COMPLETED")
    assert window.downloads_screen._cards[task.id].isVisibleTo(window.downloads_screen)

    # Removing from history preserves downloaded file on disk
    controller._runtime.submit(queue.remove_from_history(task.id, delete_file=False)).result(
        timeout=3.0
    )
    assert completed_file.exists()


def test_playlist_screen_adapts_controls_dynamically_by_content_type(qtbot, ui_window) -> None:
    window, _controller, _queue = ui_window

    # 1. Image gallery hides video quality selector and shows image formats
    gallery = PlaylistInfo(
        url="https://instagram.com/p/xyz",
        extractor="gallery_dl",
        platform="instagram",
        content_type=ContentType.GALLERY,
        title="Photo Carousel",
        item_count=2,
        items=[
            PlaylistItem(index=1, url="https://cdn.example.com/1.jpg", title="Slide 1"),
            PlaylistItem(index=2, url="https://cdn.example.com/2.jpg", title="Slide 2"),
        ],
    )
    window.playlist_screen.load_playlist(gallery)
    assert not window.playlist_screen.global_quality_combo.isVisibleTo(window.playlist_screen)
    assert window.playlist_screen.global_format_combo.findData("png") >= 0
    assert window.playlist_screen.global_format_combo.findData("mp4") == -1

    # 2. Audio playlist hides video quality selector and shows audio formats
    audio_pl = PlaylistInfo(
        url="https://soundcloud.com/artist/sets/album",
        extractor="yt_dlp",
        platform="Soundcloud",
        content_type=ContentType.PLAYLIST,
        title="Album",
        item_count=1,
        items=[
            PlaylistItem(
                index=1,
                url="https://soundcloud.com/artist/track1",
                title="Track 1",
                metadata=MediaMetadata(
                    url="https://soundcloud.com/artist/track1",
                    extractor="yt_dlp",
                    platform="Soundcloud",
                    content_type=ContentType.SINGLE_AUDIO,
                    title="Track 1",
                ),
            )
        ],
    )
    window.playlist_screen.load_playlist(audio_pl)
    assert not window.playlist_screen.global_quality_combo.isVisibleTo(window.playlist_screen)
    assert window.playlist_screen.global_format_combo.findData("mp3") >= 0
    assert window.playlist_screen.global_format_combo.findData("mp4") == -1


def test_glass_effect_animations_and_custom_background_toggles(qtbot, ui_window, tmp_path) -> None:
    from PySide6.QtGui import QImage

    window, controller, _queue = ui_window
    settings_screen = window.settings_screen

    # Create a tiny valid PNG wallpaper on disk
    bg_file = tmp_path / "bg.png"
    img = QImage(32, 32, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.darkBlue)
    assert img.save(str(bg_file))

    assert settings_screen.glass_effect_chk.isChecked()
    assert settings_screen.animations_chk.isChecked()

    # Toggle off glass & animations, set custom background, and save
    settings_screen.glass_effect_chk.setChecked(False)
    settings_screen.animations_chk.setChecked(False)
    settings_screen.custom_bg_edit.setText(str(bg_file))
    settings_screen._save()

    assert controller.config.settings.glass_effect is False
    assert controller.config.settings.animations_enabled is False
    assert controller.config.settings.custom_background_path == str(bg_file)
    assert window._root_backdrop._cached_pixmap is not None

    # Switching screens works with animations disabled
    window.show_screen("downloads")
    assert window.stack.currentWidget() is window.downloads_screen

    # Re-enable glass & animations cleanly
    settings_screen.glass_effect_chk.setChecked(True)
    settings_screen.animations_chk.setChecked(True)
    settings_screen.custom_bg_edit.setText("")
    settings_screen._save()

    assert controller.config.settings.glass_effect is True
    assert controller.config.settings.animations_enabled is True
    assert window._root_backdrop._cached_pixmap is None
    window.show_screen("home")
    assert window.stack.currentWidget() is window.home_screen


@pytest.mark.asyncio
async def test_notification_toggles_and_update_checker(ui_window, tmp_db) -> None:
    import json

    from tests.fixtures.http_server import LocalTestHttpServer, ServerRoute

    from universal_downloader.core.events import NotificationEvent
    from universal_downloader.services.notification_service import NotificationService
    from universal_downloader.services.update_service import check_for_updates, is_newer_version

    window, controller, _queue = ui_window
    settings_screen = window.settings_screen

    # Granular completion/failure notification toggles
    received: list[tuple[str, str, str]] = []
    bus = EventBus()
    cfg = ConfigManager(SettingsRepository(tmp_db), bus)
    notif_svc = NotificationService(cfg, bus)
    bus.subscribe(
        NotificationEvent,
        lambda ev: received.append((ev.title, ev.message, ev.level)),
    )

    # 1. Both on -> both fire
    cfg.update(
        cfg.settings.model_copy(
            update={
                "desktop_notifications": True,
                "notify_on_complete": True,
                "notify_on_failed": True,
            }
        )
    )
    notif_svc.notify_completed("video.mp4")
    notif_svc.notify_failed("clip", "network error")
    assert len(received) == 2

    # 2. Only failed enabled -> complete suppressed, failed fires
    received.clear()
    cfg.update(
        cfg.settings.model_copy(update={"notify_on_complete": False, "notify_on_failed": True})
    )
    notif_svc.notify_completed("video.mp4")
    notif_svc.notify_failed("clip", "network error")
    assert len(received) == 1
    assert received[0][0] == "Download Failed"

    # Settings UI toggles save cleanly
    settings_screen.notifications_chk.setChecked(True)
    settings_screen.notify_complete_chk.setChecked(False)
    settings_screen.notify_failed_chk.setChecked(True)
    settings_screen._save()
    assert controller.config.settings.notify_on_complete is False
    assert controller.config.settings.notify_on_failed is True

    # GitHub Releases update checker against local HTTP test server
    assert is_newer_version("v1.0.08", "1.0.07") is True
    assert is_newer_version("1.0.7", "1.0.07") is False
    server = LocalTestHttpServer()
    await server.start()
    try:
        api_url = server.add_route(
            "/repos/DKT882/UniDown/releases/latest",
            ServerRoute(
                content=json.dumps(
                    {
                        "tag_name": "v9.9.99",
                        "name": "UniDown v9.9.99",
                        "html_url": "https://github.com/DKT882/UniDown/releases/tag/v9.9.99",
                    }
                ).encode(),
                content_type="application/json",
            ),
        )
        info = await check_for_updates(api_url=api_url, current_version="1.0.07")
        assert info.has_update is True
        assert info.latest_version == "9.9.99"

        settings_screen._on_update_checked(info)
        window._on_update_available(info)
        assert "v9.9.99" in settings_screen.open_update_btn.text()
        assert "v9.9.99" in window.update_nav_btn.text()
    finally:
        await server.stop()


def test_settings_responsive_on_small_window(qtbot, ui_window) -> None:
    window, _controller, _queue = ui_window
    window.resize(700, 520)
    window.show()
    window.show_screen("settings")
    qtbot.wait(50)

    settings_screen = window.settings_screen
    for ctrl in (
        settings_screen.theme_combo,
        settings_screen.custom_bg_edit,
        settings_screen.download_dir_edit,
        settings_screen.template_edit,
        settings_screen.duplicate_combo,
        settings_screen.check_updates_btn,
        settings_screen.open_update_btn,
    ):
        assert ctrl.height() >= 34
