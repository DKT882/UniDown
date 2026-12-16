"""Minimal, centered Home Screen with dynamic Paste/Search action and analysis state."""

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import APP_NAME
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.utils.validators import is_valid_http_url


class HomeScreen(QWidget):
    """Minimal landing screen for pasting or searching media and file URLs."""

    navigate_downloads = Signal()

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._clipboard_connected = False
        self._active_anims: list[QPropertyAnimation] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.addStretch(2)

        self.hero_card = QFrame()
        self.hero_card.setProperty("class", "Card")
        self.hero_card.setMinimumWidth(600)
        self.hero_card.setMaximumWidth(820)
        center_col = QVBoxLayout(self.hero_card)
        center_col.setContentsMargins(24, 24, 24, 24)
        center_col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center_col.setSpacing(14)

        self.title_label = QLabel(APP_NAME)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet("font-size: 30px; font-weight: 700; letter-spacing: -0.5px;")

        self.subtitle_label = QLabel(
            "Download videos, audio, images, playlists, and files from across the web."
        )
        self.subtitle_label.setProperty("class", "MutedText")
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet("font-size: 14px;")

        # Centered input + single dynamic action button
        input_row = QHBoxLayout()
        input_row.setSpacing(10)

        self.url_input = QLineEdit()
        self.url_input.setObjectName("UrlInput")
        self.url_input.setPlaceholderText("Paste any media or file link here...")
        self.url_input.setMinimumWidth(240)
        self.url_input.setMaximumWidth(660)
        self.url_input.setMinimumHeight(46)
        self.url_input.setClearButtonEnabled(True)
        self.url_input.setFocus()

        self.action_btn = QPushButton("Paste from Clipboard")
        self.action_btn.setProperty("class", "PrimaryButton")
        self.action_btn.setMinimumHeight(48)
        self.action_btn.setMinimumWidth(168)
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        input_row.addWidget(self.url_input, 1)
        input_row.addWidget(self.action_btn)

        # Inline non-blocking error banner + expandable diagnostics
        self.error_container = QWidget()
        self.error_container.setVisible(False)
        err_layout = QVBoxLayout(self.error_container)
        err_layout.setContentsMargins(0, 4, 0, 0)
        err_layout.setSpacing(6)
        err_row = QHBoxLayout()
        err_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.error_label = QLabel()
        self.error_label.setProperty("class", "ErrorText")
        self.error_label.setWordWrap(True)
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.details_toggle_btn = QPushButton("Show details")
        self.details_toggle_btn.setProperty("class", "SecondaryButton")
        self.details_toggle_btn.setVisible(False)

        err_row.addWidget(self.error_label)
        err_row.addWidget(self.details_toggle_btn)

        self.details_box = QTextEdit()
        self.details_box.setReadOnly(True)
        self.details_box.setMaximumHeight(100)
        self.details_box.setMaximumWidth(640)
        self.details_box.setVisible(False)

        err_layout.addLayout(err_row)
        err_layout.addWidget(self.details_box, alignment=Qt.AlignmentFlag.AlignCenter)

        # Analyzing state card
        self.analyzing_card = QFrame()
        self.analyzing_card.setProperty("class", "Card")
        self.analyzing_card.setMaximumWidth(640)
        self.analyzing_card.setVisible(False)
        ana_layout = QHBoxLayout(self.analyzing_card)
        ana_layout.setContentsMargins(16, 12, 16, 12)
        ana_layout.setSpacing(12)

        ana_text_col = QVBoxLayout()
        self.analyzing_status = QLabel("Analyzing link and inspecting available formats...")
        self.analyzing_status.setStyleSheet("font-weight: 600;")
        self.loading_bar = QProgressBar()
        self.loading_bar.setRange(0, 0)  # Indeterminate loading indicator
        self.loading_bar.setTextVisible(False)
        ana_text_col.addWidget(self.analyzing_status)
        ana_text_col.addWidget(self.loading_bar)

        self.cancel_analysis_btn = QPushButton("Cancel")
        self.cancel_analysis_btn.setProperty("class", "SecondaryButton")
        ana_layout.addLayout(ana_text_col, 1)
        ana_layout.addWidget(self.cancel_analysis_btn)

        center_col.addWidget(self.title_label)
        center_col.addWidget(self.subtitle_label)
        center_col.addSpacing(12)
        center_col.addLayout(input_row)
        center_col.addWidget(self.error_container)
        center_col.addWidget(self.analyzing_card, alignment=Qt.AlignmentFlag.AlignCenter)

        outer.addWidget(self.hero_card, alignment=Qt.AlignmentFlag.AlignCenter)
        outer.addStretch(3)

        # Wire interactions
        self.url_input.textChanged.connect(self._on_text_changed)
        self.url_input.returnPressed.connect(self._on_submit)
        self.action_btn.clicked.connect(self._on_action_clicked)
        self.cancel_analysis_btn.clicked.connect(self._controller.cancel_analysis)
        self.details_toggle_btn.clicked.connect(self._toggle_details)

        self._controller.analysis_started.connect(self._on_analysis_started)
        self._controller.analysis_succeeded.connect(self._on_analysis_finished)
        self._controller.analysis_failed.connect(self._on_analysis_failed)
        self._controller.analysis_cancelled.connect(self._on_analysis_cancelled)
        self._controller.settings_changed.connect(self._sync_clipboard_monitoring)

        self._sync_clipboard_monitoring()

    def _on_text_changed(self, text: str) -> None:
        self._clear_error()
        if text.strip():
            self.action_btn.setText("Search")
        else:
            self.action_btn.setText("Paste from Clipboard")

    def _on_action_clicked(self) -> None:
        if self._controller.is_analyzing:
            return
        text = self.url_input.text().strip()
        if not text:
            self._paste_from_clipboard_and_analyze()
        else:
            self._start_analysis(text)

    def _on_submit(self) -> None:
        if self._controller.is_analyzing:
            return
        text = self.url_input.text().strip()
        if text:
            self._start_analysis(text)

    def _paste_from_clipboard_and_analyze(self) -> None:
        clipboard = QApplication.clipboard()
        clip_text = clipboard.text().strip() if clipboard else ""
        if not clip_text or not is_valid_http_url(clip_text):
            self._show_error(
                "Clipboard does not contain a valid HTTP or HTTPS URL.",
                details=f"Clipboard text length: {len(clip_text)}",
            )
            return
        self.url_input.setText(clip_text)
        self._start_analysis(clip_text)

    def _start_analysis(self, url: str) -> None:
        if not is_valid_http_url(url):
            self._show_error(
                "Please enter a valid HTTP or HTTPS URL (starting with http:// or https://)."
            )
            return
        self._clear_error()
        self._controller.analyze_url(url)

    def _on_analysis_started(self, url: str) -> None:
        self._clear_error()
        self.analyzing_card.setVisible(True)
        self._fade_in(self.analyzing_card)
        self.analyzing_status.setText(f"Analyzing {url[:70]}{'...' if len(url) > 70 else ''}")
        self.url_input.setEnabled(False)
        self.action_btn.setEnabled(False)

    def _on_analysis_finished(self, _result: object) -> None:
        self.analyzing_card.setVisible(False)
        self.url_input.setEnabled(True)
        self.action_btn.setEnabled(True)

    def _on_analysis_failed(self, message: str, details: str) -> None:
        self.analyzing_card.setVisible(False)
        self.url_input.setEnabled(True)
        self.action_btn.setEnabled(True)
        self._show_error(message, details=details)

    def _on_analysis_cancelled(self) -> None:
        self.analyzing_card.setVisible(False)
        self.url_input.setEnabled(True)
        self.action_btn.setEnabled(True)
        self._show_error("Analysis cancelled.")

    def _show_error(self, message: str, *, details: str = "") -> None:
        self.error_label.setText(message)
        self.error_container.setVisible(True)
        self._fade_in(self.error_container)
        has_details = bool(details and details != message)
        self.details_toggle_btn.setVisible(has_details)
        self.details_box.setPlainText(details)
        self.details_box.setVisible(False)
        self.details_toggle_btn.setText("Show details")

    def _fade_in(self, widget: QWidget) -> None:
        if not self._controller.config.settings.animations_enabled:
            return
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(190)
        anim.setStartValue(0.25)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _done() -> None:
            if anim in self._active_anims:
                self._active_anims.remove(anim)
            if widget.graphicsEffect() is effect:
                widget.setGraphicsEffect(None)

        anim.finished.connect(_done)
        self._active_anims.append(anim)
        anim.start()

    def _clear_error(self) -> None:
        self.error_container.setVisible(False)
        self.details_box.setVisible(False)

    def _toggle_details(self) -> None:
        visible = not self.details_box.isVisible()
        self.details_box.setVisible(visible)
        self.details_toggle_btn.setText("Hide details" if visible else "Show details")

    def _sync_clipboard_monitoring(self, *_args: object) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        enabled = self._controller.config.settings.clipboard_monitoring
        if enabled and not self._clipboard_connected:
            clipboard.dataChanged.connect(self._on_clipboard_changed)
            self._clipboard_connected = True
        elif not enabled and self._clipboard_connected:
            clipboard.dataChanged.disconnect(self._on_clipboard_changed)
            self._clipboard_connected = False

    def _on_clipboard_changed(self) -> None:
        if not self._controller.config.settings.clipboard_monitoring:
            return
        if self._controller.is_analyzing:
            return
        clipboard = QApplication.clipboard()
        text = clipboard.text().strip() if clipboard else ""
        if is_valid_http_url(text) and text != self.url_input.text().strip():
            self.url_input.setText(text)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._controller.is_analyzing:
            self._controller.cancel_analysis()
            event.accept()
            return
        super().keyPressEvent(event)

