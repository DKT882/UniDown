"""Dedicated Settings Screen with General, Downloads, and Advanced Diagnostics tabs."""

import sys
from importlib import metadata

from pydantic import ValidationError
from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import (
    ALLOWED_CHUNK_COUNTS,
    APP_VERSION,
    AUDIO_BITRATES,
    AUDIO_FORMATS,
    GITHUB_RELEASES_PAGE_URL,
    VIDEO_RESOLUTIONS,
    DuplicatePolicy,
    FallbackPreference,
    ThemeMode,
)
from universal_downloader.models.settings import AppSettings
from universal_downloader.services.update_service import UpdateInfo
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.ui.themes.theme import apply_theme
from universal_downloader.utils.logging import setup_logging
from universal_downloader.utils.platform_utils import find_executable


class SettingsScreen(QWidget):
    """Tabbed configuration interface with validation and dependency diagnostics."""

    settings_saved = Signal()

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        title = QLabel("Settings")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        root.addWidget(title)

        self.tabs = QTabWidget()
        self.general_tab = QWidget()
        self.downloads_tab = QWidget()
        self.advanced_tab = QWidget()
        self.tabs.addTab(self._wrap_scroll_tab(self.general_tab), "General")
        self.tabs.addTab(self._wrap_scroll_tab(self.downloads_tab), "Downloads")
        self.tabs.addTab(self._wrap_scroll_tab(self.advanced_tab), "Advanced")
        root.addWidget(self.tabs, 1)

        self._build_general_tab()
        self._build_downloads_tab()
        self._build_advanced_tab()
        self._enforce_min_control_heights(self)

        footer = QHBoxLayout()
        self.status_label = QLabel()
        self.status_label.setProperty("class", "SuccessText")
        self.reset_btn = QPushButton("Reset Defaults")
        self.reset_btn.setProperty("class", "SecondaryButton")
        self.save_btn = QPushButton("Save Settings")
        self.save_btn.setProperty("class", "PrimaryButton")

        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.reset_btn)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)

        self.reset_btn.clicked.connect(self._reset_defaults)
        self.save_btn.clicked.connect(self._save)
        self._controller.update_check_finished.connect(self._on_update_checked)
        self._controller.update_check_failed.connect(self._on_update_check_failed)
        self._release_url = GITHUB_RELEASES_PAGE_URL

        self.load_from_config()
        if self._controller.latest_update_info is not None:
            self._on_update_checked(self._controller.latest_update_info)

    @staticmethod
    def _wrap_scroll_tab(content: QWidget) -> QScrollArea:
        content.setStyleSheet("background: transparent;")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background: transparent;")
        scroll.setWidget(content)
        return scroll

    @staticmethod
    def _enforce_min_control_heights(container: QWidget) -> None:
        for w in container.findChildren(QWidget):
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPushButton)):
                w.setMinimumHeight(max(w.minimumHeight(), 34))
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox)):
                w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _build_general_tab(self) -> None:
        form = QFormLayout(self.general_tab)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)

        self.theme_combo = QComboBox()
        for mode in ThemeMode:
            self.theme_combo.addItem(mode.value.title(), mode)

        dir_row = QHBoxLayout()
        self.download_dir_edit = QLineEdit()
        dl_browse = QPushButton("Browse...")
        dl_browse.setProperty("class", "SecondaryButton")
        dl_browse.clicked.connect(lambda: self._browse_dir(self.download_dir_edit))
        dir_row.addWidget(self.download_dir_edit, 1)
        dir_row.addWidget(dl_browse)

        self.auto_categorize_chk = QCheckBox(
            "Automatically organize downloads into category folders (Videos, Audio, etc.)"
        )
        self.playlist_folders_chk = QCheckBox(
            "Create dedicated folders for playlists and galleries"
        )
        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("{title}")

        self.duplicate_combo = QComboBox()
        self.duplicate_combo.addItem("Rename automatically", DuplicatePolicy.RENAME)
        self.duplicate_combo.addItem("Skip existing file", DuplicatePolicy.SKIP)
        self.duplicate_combo.addItem("Ask before overwriting", DuplicatePolicy.ASK)

        self.clipboard_chk = QCheckBox("Monitor clipboard automatically (off by default)")
        self.notifications_chk = QCheckBox("Show desktop notifications")
        self.notify_complete_chk = QCheckBox("Notify when download completes")
        self.notify_failed_chk = QCheckBox("Notify when download fails")
        self.notifications_chk.toggled.connect(self._sync_notification_toggles)
        self.auto_updates_chk = QCheckBox("Check for app updates automatically on startup")
        self.start_minimized_chk = QCheckBox("Start application minimized")
        self.minimize_tray_chk = QCheckBox("Minimize to system tray")

        update_row = QHBoxLayout()
        self.update_status_lbl = QLabel(f"Current version: v{APP_VERSION}")
        self.update_status_lbl.setProperty("class", "MutedText")
        self.update_status_lbl.setWordWrap(True)
        self.check_updates_btn = QPushButton("Check for Updates")
        self.check_updates_btn.setProperty("class", "SecondaryButton")
        self.check_updates_btn.clicked.connect(self._on_check_updates)
        self.open_update_btn = QPushButton("Open Releases")
        self.open_update_btn.setProperty("class", "SecondaryButton")
        self.open_update_btn.clicked.connect(self._open_release_page)
        update_row.addWidget(self.update_status_lbl, 1)
        update_row.addWidget(self.check_updates_btn)
        update_row.addWidget(self.open_update_btn)

        self.glass_effect_chk = QCheckBox("Enable glass effect (translucent frosted panels)")
        self.animations_chk = QCheckBox("Enable UI animations (smooth transitions, fades)")
        bg_row = QHBoxLayout()
        self.custom_bg_edit = QLineEdit()
        self.custom_bg_edit.setPlaceholderText("Default ambient backdrop (choose PNG/JPG image)")
        bg_browse = QPushButton("Browse...")
        bg_browse.setProperty("class", "SecondaryButton")
        bg_browse.clicked.connect(self._browse_background)
        bg_clear = QPushButton("Clear")
        bg_clear.setProperty("class", "SecondaryButton")
        bg_clear.clicked.connect(lambda: self.custom_bg_edit.setText(""))
        bg_row.addWidget(self.custom_bg_edit, 1)
        bg_row.addWidget(bg_browse)
        bg_row.addWidget(bg_clear)

        form.addRow("Theme:", self.theme_combo)
        form.addRow("", self.glass_effect_chk)
        form.addRow("", self.animations_chk)
        form.addRow("Custom background:", bg_row)
        form.addRow("Default download folder:", dir_row)
        form.addRow("Filename template:", self.template_edit)
        form.addRow("Duplicate filenames:", self.duplicate_combo)
        form.addRow("", self.auto_categorize_chk)
        form.addRow("", self.playlist_folders_chk)
        form.addRow("", self.clipboard_chk)
        form.addRow("", self.notifications_chk)
        form.addRow("", self.notify_complete_chk)
        form.addRow("", self.notify_failed_chk)
        form.addRow("", self.auto_updates_chk)
        form.addRow("App updates:", update_row)
        form.addRow("", self.start_minimized_chk)
        form.addRow("", self.minimize_tray_chk)

    def _build_downloads_tab(self) -> None:
        form = QFormLayout(self.downloads_tab)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)

        self.max_concurrent_spin = QSpinBox()
        self.max_concurrent_spin.setRange(1, 8)

        self.chunks_combo = QComboBox()
        for count in ALLOWED_CHUNK_COUNTS:
            self.chunks_combo.addItem(f"{count} chunk(s)", count)

        self.speed_limit_spin = QSpinBox()
        self.speed_limit_spin.setRange(0, 1_000_000)
        self.speed_limit_spin.setSuffix(" KB/s (0 = unlimited)")

        self.default_video_qual_combo = QComboBox()
        for res in VIDEO_RESOLUTIONS:
            self.default_video_qual_combo.addItem(res, res)

        self.default_audio_fmt_combo = QComboBox()
        for fmt in AUDIO_FORMATS:
            self.default_audio_fmt_combo.addItem(fmt.upper(), fmt)

        self.default_audio_br_combo = QComboBox()
        for br in AUDIO_BITRATES:
            self.default_audio_br_combo.addItem("Best" if br == "best" else f"{br} kbps", br)

        self.retries_spin = QSpinBox()
        self.retries_spin.setRange(0, 20)

        self.timeout_spin = QDoubleSpinBox()
        self.timeout_spin.setRange(5.0, 120.0)
        self.timeout_spin.setSuffix(" s")

        self.auto_resume_chk = QCheckBox("Automatically resume interrupted downloads on startup")

        self.fallback_combo = QComboBox()
        self.fallback_combo.addItem(
            "Closest lower quality (never upscale)", FallbackPreference.CLOSEST_LOWER
        )
        self.fallback_combo.addItem("Closest available quality", FallbackPreference.CLOSEST_ANY)
        self.fallback_combo.addItem("Ask user", FallbackPreference.ASK_USER)

        form.addRow("Max simultaneous downloads:", self.max_concurrent_spin)
        form.addRow("Concurrent chunks per download:", self.chunks_combo)
        form.addRow("Download speed limit:", self.speed_limit_spin)
        form.addRow("Default video quality:", self.default_video_qual_combo)
        form.addRow("Default audio format:", self.default_audio_fmt_combo)
        form.addRow("Default audio bitrate:", self.default_audio_br_combo)
        form.addRow("Max retry attempts:", self.retries_spin)
        form.addRow("Connection timeout:", self.timeout_spin)
        form.addRow("Quality fallback:", self.fallback_combo)
        form.addRow("", self.auto_resume_chk)

    def _build_advanced_tab(self) -> None:
        form = QFormLayout(self.advanced_tab)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(12)

        ff_row = QHBoxLayout()
        self.ffmpeg_edit = QLineEdit()
        self.ffmpeg_edit.setPlaceholderText("Auto-detect from PATH")
        ff_browse = QPushButton("Browse...")
        ff_browse.setProperty("class", "SecondaryButton")
        ff_browse.clicked.connect(self._browse_ffmpeg)
        ff_row.addWidget(self.ffmpeg_edit, 1)
        ff_row.addWidget(ff_browse)

        self.proxy_edit = QLineEdit()
        self.proxy_edit.setPlaceholderText("Optional: http://127.0.0.1:8080 or socks5://...")

        cookies_row = QHBoxLayout()
        self.cookies_edit = QLineEdit()
        self.cookies_edit.setPlaceholderText(
            "Optional Netscape cookies.txt (for authorized/rate-limited sites)"
        )
        cookies_browse = QPushButton("Browse...")
        cookies_browse.setProperty("class", "SecondaryButton")
        cookies_browse.clicked.connect(self._browse_cookies)
        cookies_clear = QPushButton("Clear")
        cookies_clear.setProperty("class", "SecondaryButton")
        cookies_clear.clicked.connect(lambda: self.cookies_edit.setText(""))
        cookies_row.addWidget(self.cookies_edit, 1)
        cookies_row.addWidget(cookies_browse)
        cookies_row.addWidget(cookies_clear)

        temp_row = QHBoxLayout()
        self.temp_dir_edit = QLineEdit()
        temp_browse = QPushButton("Browse...")
        temp_browse.setProperty("class", "SecondaryButton")
        temp_browse.clicked.connect(lambda: self._browse_dir(self.temp_dir_edit))
        temp_row.addWidget(self.temp_dir_edit, 1)
        temp_row.addWidget(temp_browse)

        self.log_level_combo = QComboBox()
        for lvl in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.log_level_combo.addItem(lvl, lvl)

        actions_row = QHBoxLayout()
        self.clear_cache_btn = QPushButton("Clear Unused Cache")
        self.clear_cache_btn.setProperty("class", "SecondaryButton")
        self.diag_btn = QPushButton("Refresh Diagnostics")
        self.diag_btn.setProperty("class", "SecondaryButton")
        self.clear_cache_btn.clicked.connect(self._clear_cache)
        self.diag_btn.clicked.connect(self.refresh_diagnostics)
        actions_row.addWidget(self.clear_cache_btn)
        actions_row.addWidget(self.diag_btn)
        actions_row.addStretch(1)

        self.diagnostics_box = QTextEdit()
        self.diagnostics_box.setReadOnly(True)
        self.diagnostics_box.setMinimumHeight(130)

        form.addRow("FFmpeg executable:", ff_row)
        form.addRow("Proxy URL:", self.proxy_edit)
        form.addRow("Cookies file (cookies.txt):", cookies_row)
        form.addRow("Temporary folder:", temp_row)
        form.addRow("Log level:", self.log_level_combo)
        form.addRow("Maintenance:", actions_row)
        form.addRow("Diagnostics:", self.diagnostics_box)

    def load_from_config(self) -> None:
        s = self._controller.config.settings
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(s.theme)))
        self.glass_effect_chk.setChecked(s.glass_effect)
        self.animations_chk.setChecked(s.animations_enabled)
        self.custom_bg_edit.setText(s.custom_background_path)
        self.download_dir_edit.setText(s.default_download_dir)
        self.auto_categorize_chk.setChecked(s.auto_categorize)
        self.playlist_folders_chk.setChecked(s.create_playlist_folders)
        self.template_edit.setText(s.filename_template)
        self.duplicate_combo.setCurrentIndex(
            max(0, self.duplicate_combo.findData(s.duplicate_policy))
        )
        self.clipboard_chk.setChecked(s.clipboard_monitoring)
        self.notifications_chk.setChecked(s.desktop_notifications)
        self.notify_complete_chk.setChecked(s.notify_on_complete)
        self.notify_failed_chk.setChecked(s.notify_on_failed)
        self._sync_notification_toggles(s.desktop_notifications)
        self.auto_updates_chk.setChecked(s.auto_check_updates)
        self.start_minimized_chk.setChecked(s.start_minimized)
        self.minimize_tray_chk.setChecked(s.minimize_to_tray)

        self.max_concurrent_spin.setValue(s.max_concurrent_downloads)
        self.chunks_combo.setCurrentIndex(
            max(0, self.chunks_combo.findData(s.chunks_per_download))
        )
        self.speed_limit_spin.setValue(s.speed_limit_kbps)
        self.default_video_qual_combo.setCurrentIndex(
            max(0, self.default_video_qual_combo.findData(s.default_video_quality))
        )
        self.default_audio_fmt_combo.setCurrentIndex(
            max(0, self.default_audio_fmt_combo.findData(s.default_audio_format))
        )
        self.default_audio_br_combo.setCurrentIndex(
            max(0, self.default_audio_br_combo.findData(s.default_audio_bitrate))
        )
        self.retries_spin.setValue(s.max_retries)
        self.timeout_spin.setValue(s.connection_timeout)
        self.auto_resume_chk.setChecked(s.auto_resume_on_startup)
        self.fallback_combo.setCurrentIndex(
            max(0, self.fallback_combo.findData(s.quality_fallback))
        )

        self.ffmpeg_edit.setText(s.ffmpeg_path)
        self.proxy_edit.setText(s.proxy_url)
        self.cookies_edit.setText(s.cookies_file)
        self.temp_dir_edit.setText(s.temp_dir)
        self.log_level_combo.setCurrentIndex(
            max(0, self.log_level_combo.findData(s.log_level))
        )
        self.status_label.setText("")
        self.refresh_diagnostics()

    def refresh_diagnostics(self) -> None:
        ff_path = find_executable("ffmpeg", self.ffmpeg_edit.text().strip())
        fp_path = find_executable("ffprobe", self.ffmpeg_edit.text().strip())
        lines = [
            f"Python: {sys.version.split()[0]}",
            f"PySide6: {self._pkg_version('PySide6')}",
            f"yt-dlp: {self._pkg_version('yt-dlp')}",
            f"gallery-dl: {self._pkg_version('gallery-dl')}",
            f"httpx: {self._pkg_version('httpx')}",
            f"FFmpeg: {ff_path if ff_path else 'Not found (install FFmpeg or configure path)'}",
            f"FFprobe: {fp_path if fp_path else 'Not found'}",
        ]
        self.diagnostics_box.setPlainText("\n".join(lines))

    @staticmethod
    def _pkg_version(name: str) -> str:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return "not installed"

    def _browse_dir(self, target: QLineEdit) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Directory", target.text())
        if chosen:
            target.setText(chosen)

    def _browse_ffmpeg(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Select FFmpeg Executable", self.ffmpeg_edit.text()
        )
        if chosen:
            self.ffmpeg_edit.setText(chosen)
            self.refresh_diagnostics()

    def _browse_cookies(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select Netscape cookies.txt File",
            self.cookies_edit.text(),
            "Text / Cookies Files (*.txt);;All Files (*)",
        )
        if chosen:
            self.cookies_edit.setText(chosen)

    def _browse_background(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Custom Background Image",
            self.custom_bg_edit.text(),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All Files (*)",
        )
        if chosen:
            self.custom_bg_edit.setText(chosen)

    def _sync_notification_toggles(self, enabled: bool) -> None:
        self.notify_complete_chk.setEnabled(enabled)
        self.notify_failed_chk.setEnabled(enabled)

    def _on_check_updates(self) -> None:
        self.check_updates_btn.setEnabled(False)
        self.update_status_lbl.setText("Checking GitHub Releases for updates...")
        self._controller.check_for_updates(user_initiated=True)

    def _on_update_checked(self, info: UpdateInfo) -> None:
        self.check_updates_btn.setEnabled(True)
        self._release_url = info.release_url or GITHUB_RELEASES_PAGE_URL
        if info.has_update:
            self.update_status_lbl.setProperty("class", "SuccessText")
            self.update_status_lbl.setText(
                f"Update available: v{info.latest_version} (current v{info.current_version})"
            )
            self.open_update_btn.setText(f"Update to v{info.latest_version}")
            self.open_update_btn.setProperty("class", "PrimaryButton")
        else:
            self.update_status_lbl.setProperty("class", "MutedText")
            self.update_status_lbl.setText(
                f"Up to date (current v{info.current_version})"
            )
            self.open_update_btn.setText("Open Releases")
            self.open_update_btn.setProperty("class", "SecondaryButton")
        for w in (self.update_status_lbl, self.open_update_btn):
            w.style().unpolish(w)
            w.style().polish(w)

    def _on_update_check_failed(self, msg: str) -> None:
        self.check_updates_btn.setEnabled(True)
        self.update_status_lbl.setText(msg)

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._release_url or GITHUB_RELEASES_PAGE_URL))

    def _clear_cache(self) -> None:
        removed = self._controller.clear_unused_cache()
        self.status_label.setText(f"Cleared {removed} unused temporary folder(s).")

    def _reset_defaults(self) -> None:
        defaults = AppSettings()
        self._controller.save_settings(defaults)
        self.load_from_config()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(
                app,
                defaults.theme,
                glass_effect=defaults.glass_effect,
                has_custom_bg=bool(defaults.custom_background_path),
            )
        self.status_label.setText("Restored default settings.")

    def _save(self) -> None:
        try:
            candidate = AppSettings(
                theme=self.theme_combo.currentData(),
                glass_effect=self.glass_effect_chk.isChecked(),
                animations_enabled=self.animations_chk.isChecked(),
                custom_background_path=self.custom_bg_edit.text().strip(),
                default_download_dir=self.download_dir_edit.text(),
                auto_categorize=self.auto_categorize_chk.isChecked(),
                create_playlist_folders=self.playlist_folders_chk.isChecked(),
                filename_template=self.template_edit.text().strip() or "{title}",
                duplicate_policy=self.duplicate_combo.currentData(),
                clipboard_monitoring=self.clipboard_chk.isChecked(),
                desktop_notifications=self.notifications_chk.isChecked(),
                notify_on_complete=self.notify_complete_chk.isChecked(),
                notify_on_failed=self.notify_failed_chk.isChecked(),
                auto_check_updates=self.auto_updates_chk.isChecked(),
                start_minimized=self.start_minimized_chk.isChecked(),
                minimize_to_tray=self.minimize_tray_chk.isChecked(),
                max_concurrent_downloads=self.max_concurrent_spin.value(),
                chunks_per_download=self.chunks_combo.currentData(),
                speed_limit_kbps=self.speed_limit_spin.value(),
                default_video_quality=self.default_video_qual_combo.currentData(),
                default_audio_format=self.default_audio_fmt_combo.currentData(),
                default_audio_bitrate=self.default_audio_br_combo.currentData(),
                max_retries=self.retries_spin.value(),
                connection_timeout=self.timeout_spin.value(),
                auto_resume_on_startup=self.auto_resume_chk.isChecked(),
                quality_fallback=self.fallback_combo.currentData(),
                ffmpeg_path=self.ffmpeg_edit.text().strip(),
                proxy_url=self.proxy_edit.text().strip(),
                cookies_file=self.cookies_edit.text().strip(),
                temp_dir=self.temp_dir_edit.text(),
                log_level=self.log_level_combo.currentData(),
            )
            saved = self._controller.save_settings(candidate)
        except (ValidationError, ValueError) as exc:
            QMessageBox.warning(self, "Invalid Settings", str(exc))
            return

        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(
                app,
                saved.theme,
                glass_effect=saved.glass_effect,
                has_custom_bg=bool(saved.custom_background_path),
            )
        setup_logging(saved.log_level)
        self.refresh_diagnostics()
        self.status_label.setText("Settings saved.")
        self.settings_saved.emit()
