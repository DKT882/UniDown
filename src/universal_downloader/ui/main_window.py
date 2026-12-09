"""Main application window coordinating screen navigation, tray, and notifications."""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import ACTIVE_DOWNLOAD_STATUSES, APP_NAME, DownloadStatus
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.ui.screens.download_manager_screen import DownloadManagerScreen
from universal_downloader.ui.screens.home_screen import HomeScreen
from universal_downloader.ui.screens.playlist_screen import PlaylistScreen
from universal_downloader.ui.screens.preview_screen import ContentPreviewScreen
from universal_downloader.ui.screens.settings_screen import SettingsScreen


class MainWindow(QMainWindow):
    """Top-level application window hosting stacked navigation screens."""

    def __init__(self, controller: AppController | None = None) -> None:
        super().__init__()
        self._controller = controller
        self._force_quit = False
        self.setWindowTitle(APP_NAME)
        self._app_icon = self._load_app_icon()
        if not self._app_icon.isNull():
            self.setWindowIcon(self._app_icon)
        self.resize(1080, 740)
        self.setMinimumSize(860, 580)

        root = QWidget()
        root.setObjectName("RootContainer")
        self.setCentralWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._nav_bar = QFrame()
        self._nav_bar.setObjectName("TopNavBar")
        nav_layout = QHBoxLayout(self._nav_bar)
        nav_layout.setContentsMargins(20, 10, 20, 10)
        nav_layout.setSpacing(8)

        brand = QLabel(APP_NAME)
        brand.setStyleSheet("font-size: 15px; font-weight: 700;")
        nav_layout.addWidget(brand)
        nav_layout.addStretch(1)

        self.home_nav_btn = QPushButton("Home")
        self.downloads_nav_btn = QPushButton("Downloads")
        self.settings_nav_btn = QPushButton("Settings")
        for btn in (self.home_nav_btn, self.downloads_nav_btn, self.settings_nav_btn):
            btn.setProperty("class", "NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)

        nav_layout.addWidget(self.home_nav_btn)
        nav_layout.addWidget(self.downloads_nav_btn)
        nav_layout.addWidget(self.settings_nav_btn)

        self.stack = QStackedWidget()
        layout.addWidget(self._nav_bar)
        layout.addWidget(self.stack, 1)

        self._tray: QSystemTrayIcon | None = None

        if controller is not None:
            self._setup_screens(controller)
            self._setup_tray()
        else:
            placeholder = QLabel("Loading...")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.stack.addWidget(placeholder)

    def _setup_screens(self, controller: AppController) -> None:
        self.home_screen = HomeScreen(controller, self)
        self.preview_screen = ContentPreviewScreen(controller, self)
        self.playlist_screen = PlaylistScreen(controller, self)
        self.downloads_screen = DownloadManagerScreen(controller, self)
        self.settings_screen = SettingsScreen(controller, self)

        self.stack.addWidget(self.home_screen)
        self.stack.addWidget(self.preview_screen)
        self.stack.addWidget(self.playlist_screen)
        self.stack.addWidget(self.downloads_screen)
        self.stack.addWidget(self.settings_screen)

        self.home_nav_btn.clicked.connect(lambda: self.show_screen("home"))
        self.downloads_nav_btn.clicked.connect(lambda: self.show_screen("downloads"))
        self.settings_nav_btn.clicked.connect(lambda: self.show_screen("settings"))

        self.preview_screen.back_requested.connect(lambda: self.show_screen("home"))
        self.playlist_screen.back_requested.connect(lambda: self.show_screen("home"))
        self.preview_screen.download_started.connect(lambda: self.show_screen("downloads"))
        self.playlist_screen.download_started.connect(lambda: self.show_screen("downloads"))

        controller.analysis_succeeded.connect(self._on_analysis_succeeded)
        controller.notification_received.connect(self._on_notification)
        controller.operation_error.connect(self._on_operation_error)
        controller.task_added.connect(lambda _id: self._update_download_badge())
        controller.task_updated.connect(lambda _ev: self._update_download_badge())
        controller.task_removed.connect(lambda _id: self._update_download_badge())

        self.show_screen("home")
        self._update_download_badge()

    def show_screen(self, name: str) -> None:
        mapping = {
            "home": self.home_screen,
            "preview": self.preview_screen,
            "playlist": self.playlist_screen,
            "downloads": self.downloads_screen,
            "settings": self.settings_screen,
        }
        target = mapping.get(name, self.home_screen)
        self.stack.setCurrentWidget(target)

        active_nav = "home" if name in {"home", "preview", "playlist"} else name
        for key, btn in (
            ("home", self.home_nav_btn),
            ("downloads", self.downloads_nav_btn),
            ("settings", self.settings_nav_btn),
        ):
            btn.setProperty("active", key == active_nav)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _on_analysis_succeeded(self, result: AnalysisResult) -> None:
        if result.is_collection and result.playlist is not None:
            self.playlist_screen.load_playlist(result.playlist)
            self.show_screen("playlist")
        elif result.media is not None:
            self.preview_screen.load_media(result.media)
            self.show_screen("preview")

    def _update_download_badge(self) -> None:
        if self._controller is None:
            return
        tasks = self._controller.get_all_tasks()
        active = sum(
            1
            for t in tasks
            if t.status in ACTIVE_DOWNLOAD_STATUSES or t.status == DownloadStatus.QUEUED
        )
        self.downloads_nav_btn.setText(f"Downloads ({active})" if active > 0 else "Downloads")

    def _load_app_icon(self) -> QIcon:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
        for candidate in (
            base / "resources" / "icons" / "app_icon.png",
            base / "resources" / "icons" / "app_icon.ico",
        ):
            if candidate.is_file():
                return QIcon(str(candidate))
        return self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self._app_icon if not self._app_icon.isNull() else self.style().standardIcon(
            QStyle.StandardPixmap.SP_ArrowDown
        )
        self.setWindowIcon(icon)
        self._tray = QSystemTrayIcon(icon, self)
        menu = QMenu(self)
        show_act = QAction("Open Universal Downloader", self)
        quit_act = QAction("Quit", self)
        show_act.triggered.connect(self._restore_from_tray)
        quit_act.triggered.connect(self._quit_application)
        menu.addAction(show_act)
        menu.addSeparator()
        menu.addAction(quit_act)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        self._tray.show()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()

    def _quit_application(self) -> None:
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_notification(self, title: str, message: str, _level: str) -> None:
        if self._tray is not None and self._tray.isVisible():
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3500)

    def _on_operation_error(self, message: str, details: str) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Action Error")
        box.setText(message)
        if details and details != message:
            box.setDetailedText(details)
        box.exec()

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            not self._force_quit
            and self._controller is not None
            and self._controller.config.settings.minimize_to_tray
            and self._tray is not None
            and self._tray.isVisible()
        ):
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)
