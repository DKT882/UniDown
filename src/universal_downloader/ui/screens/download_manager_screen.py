"""Download Manager Screen with filters, search, sorting, real-time cards, and actions."""

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import DownloadStatus
from universal_downloader.core.events import TaskUpdatedEvent
from universal_downloader.models.download import DownloadTask
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.utils.file_utils import format_bytes, format_duration
from universal_downloader.utils.platform_utils import open_path_in_os, reveal_in_folder

_PROCESSING_STATUSES = {
    DownloadStatus.ANALYZING,
    DownloadStatus.MERGING,
    DownloadStatus.CONVERTING,
    DownloadStatus.VERIFYING,
    DownloadStatus.RETRYING,
}


class DownloadTaskCard(QFrame):
    """Real-time card widget representing a single DownloadTask."""

    def __init__(
        self, task: DownloadTask, controller: AppController, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.task_id = task.id
        self._controller = controller
        self._task = task
        self.setProperty("class", "Card")

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(12)

        self.thumb = QLabel()
        self.thumb.setFixedSize(72, 42)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet("border-radius: 6px; background-color: rgba(128,128,128,0.12);")
        if task.thumbnail_url:
            cached = controller.request_thumbnail(task.thumbnail_url)
            if cached is not None:
                self.set_thumbnail(cached)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self.title_lbl = QLabel(task.filename or task.title)
        self.title_lbl.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.sub_lbl = QLabel()
        self.sub_lbl.setProperty("class", "MutedText")
        info_col.addWidget(self.title_lbl)
        info_col.addWidget(self.sub_lbl)

        self.status_badge = QLabel()
        self.status_badge.setStyleSheet("font-weight: 600; padding: 3px 8px; border-radius: 6px;")

        top.addWidget(self.thumb)
        top.addLayout(info_col, 1)
        top.addWidget(self.status_badge)
        root.addLayout(top)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        root.addWidget(self.progress_bar)

        self.metrics_lbl = QLabel()
        self.metrics_lbl.setProperty("class", "MutedText")
        self.metrics_lbl.setWordWrap(True)
        root.addWidget(self.metrics_lbl)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addStretch(1)

        self.btn_up = QPushButton("↑")
        self.btn_down = QPushButton("↓")
        self.btn_pause = QPushButton("Pause")
        self.btn_resume = QPushButton("Resume")
        self.btn_retry = QPushButton("Retry")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_open = QPushButton("Open")
        self.btn_folder = QPushButton("Folder")
        self.btn_copy_url = QPushButton("Copy URL")
        self.btn_details = QPushButton("Details")
        self.btn_remove = QPushButton("Remove")

        for b in (
            self.btn_up,
            self.btn_down,
            self.btn_pause,
            self.btn_resume,
            self.btn_retry,
            self.btn_open,
            self.btn_folder,
            self.btn_copy_url,
            self.btn_details,
            self.btn_remove,
        ):
            b.setProperty("class", "SecondaryButton")
        self.btn_cancel.setProperty("class", "DangerButton")

        for b in (
            self.btn_up,
            self.btn_down,
            self.btn_pause,
            self.btn_resume,
            self.btn_retry,
            self.btn_cancel,
            self.btn_open,
            self.btn_folder,
            self.btn_copy_url,
            self.btn_details,
            self.btn_remove,
        ):
            bottom.addWidget(b)
        root.addLayout(bottom)

        self.details_box = QTextEdit()
        self.details_box.setReadOnly(True)
        self.details_box.setMaximumHeight(84)
        self.details_box.setVisible(False)
        root.addWidget(self.details_box)

        # Actions
        self.btn_up.clicked.connect(lambda: controller.move_task_order(self.task_id, -1))
        self.btn_down.clicked.connect(lambda: controller.move_task_order(self.task_id, 1))
        self.btn_pause.clicked.connect(lambda: controller.pause_task(self.task_id))
        self.btn_resume.clicked.connect(lambda: controller.resume_task(self.task_id))
        self.btn_retry.clicked.connect(lambda: controller.retry_task(self.task_id))
        self.btn_cancel.clicked.connect(lambda: controller.cancel_task(self.task_id))
        self.btn_open.clicked.connect(self._open_file)
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_copy_url.clicked.connect(self._copy_url)
        self.btn_details.clicked.connect(self._toggle_details)
        self.btn_remove.clicked.connect(
            lambda: controller.remove_task(self.task_id, delete_file=False)
        )

        self.update_from_task(task)

    def set_thumbnail(self, data: QByteArray) -> None:
        pix = QPixmap()
        if pix.loadFromData(data):
            self.thumb.setPixmap(
                pix.scaled(
                    self.thumb.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def update_from_task(self, task: DownloadTask) -> None:
        self._task = task
        self.title_lbl.setText(task.filename or task.title)
        note = f"  •  {task.status_note}" if task.status_note else ""
        self.sub_lbl.setText(f"{task.platform}{note}")
        self._apply_status_visuals(
            task.status,
            task.downloaded_bytes,
            task.total_bytes,
            task.progress_percent,
            task.speed_bps,
            task.eta_seconds,
            task.active_connections,
            task.error_details,
        )

    def update_from_event(self, ev: TaskUpdatedEvent) -> None:
        self._task.status = ev.status
        self._task.downloaded_bytes = ev.downloaded_bytes
        self._task.total_bytes = ev.total_bytes
        self._task.progress_percent = ev.progress_percent
        self._task.speed_bps = ev.speed_bps
        self._task.eta_seconds = ev.eta_seconds
        self._task.active_connections = ev.active_connections
        if ev.status_note is not None:
            self._task.status_note = ev.status_note
        if ev.error_details is not None:
            self._task.error_details = ev.error_details
        note = f"  •  {ev.status_note}" if ev.status_note else ""
        self.sub_lbl.setText(f"{self._task.platform}{note}")
        self._apply_status_visuals(
            ev.status,
            ev.downloaded_bytes,
            ev.total_bytes,
            ev.progress_percent,
            ev.speed_bps,
            ev.eta_seconds,
            ev.active_connections,
            ev.error_details,
        )

    def _apply_status_visuals(
        self,
        status: DownloadStatus,
        downloaded: int,
        total: int | None,
        percent: float,
        speed_bps: float,
        eta_seconds: int | None,
        connections: int,
        error_details: str | None,
    ) -> None:
        self.status_badge.setText(status.value.replace("_", " "))
        self.progress_bar.setValue(round(percent))

        dl_str = format_bytes(downloaded)
        tot_str = format_bytes(total) if total else "Unknown"
        spd_str = f"{format_bytes(speed_bps)}/s" if speed_bps > 0 else "0 B/s"
        eta_str = format_duration(eta_seconds) if eta_seconds is not None else "--:--"
        conn_str = f"{connections} conn" if connections > 0 else ""
        parts = [f"{percent:.1f}%", f"{dl_str} / {tot_str}", spd_str, f"ETA {eta_str}"]
        if conn_str:
            parts.append(conn_str)
        self.metrics_lbl.setText("  •  ".join(parts))

        is_queued = status == DownloadStatus.QUEUED
        is_downloading = status in {DownloadStatus.DOWNLOADING, DownloadStatus.RETRYING}
        is_paused = status == DownloadStatus.PAUSED
        is_waiting = status == DownloadStatus.WAITING_FOR_NETWORK
        is_completed = status == DownloadStatus.COMPLETED
        is_failed = status == DownloadStatus.FAILED
        is_terminal = status in {
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }

        self.btn_up.setVisible(is_queued)
        self.btn_down.setVisible(is_queued)
        self.btn_pause.setVisible(is_queued or is_downloading or is_waiting)
        self.btn_resume.setVisible(is_paused or is_waiting)
        self.btn_retry.setVisible(is_failed)
        self.btn_cancel.setVisible(not is_terminal)
        self.btn_open.setVisible(is_completed)
        self.btn_folder.setVisible(is_completed)
        self.btn_details.setVisible(bool(error_details) and is_failed)
        self.btn_remove.setVisible(is_terminal or is_paused)
        if error_details:
            self.details_box.setPlainText(error_details)
        else:
            self.details_box.setVisible(False)

    def _open_file(self) -> None:
        refreshed = self._controller.get_task(self.task_id) or self._task
        if refreshed.destination_path:
            open_path_in_os(Path(refreshed.destination_path))

    def _open_folder(self) -> None:
        refreshed = self._controller.get_task(self.task_id) or self._task
        target = Path(refreshed.destination_path or refreshed.destination_dir)
        reveal_in_folder(target)

    def _copy_url(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard:
            clipboard.setText(self._task.url)

    def _toggle_details(self) -> None:
        self.details_box.setVisible(not self.details_box.isVisible())


class DownloadManagerScreen(QWidget):
    """Filterable, searchable, real-time Download Manager view."""

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._cards: dict[str, DownloadTaskCard] = {}
        self._active_filter = "ALL"

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Top toolbar: responsive 2-row search/sort + batch buttons
        toolbar = QVBoxLayout()
        toolbar.setSpacing(8)
        top_controls = QHBoxLayout()
        top_controls.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search downloads by title, platform, or URL...")
        self.search_input.setMinimumHeight(34)
        self.search_input.setClearButtonEnabled(True)

        self.sort_combo = QComboBox()
        self.sort_combo.setMinimumHeight(34)
        self.sort_combo.addItem("Queue Order", "queue")
        self.sort_combo.addItem("Newest First", "newest")
        self.sort_combo.addItem("Title A-Z", "title")
        self.sort_combo.addItem("Status", "status")

        top_controls.addWidget(self.search_input, 1)
        top_controls.addWidget(self.sort_combo)

        batch_row = QHBoxLayout()
        batch_row.setSpacing(8)
        self.pause_all_btn = QPushButton("Pause All")
        self.resume_all_btn = QPushButton("Resume All")
        self.cancel_all_btn = QPushButton("Cancel All")
        self.clear_done_btn = QPushButton("Clear Finished")
        for b in (self.pause_all_btn, self.resume_all_btn, self.clear_done_btn):
            b.setProperty("class", "SecondaryButton")
        self.cancel_all_btn.setProperty("class", "DangerButton")

        batch_row.addWidget(self.pause_all_btn)
        batch_row.addWidget(self.resume_all_btn)
        batch_row.addWidget(self.cancel_all_btn)
        batch_row.addWidget(self.clear_done_btn)
        batch_row.addStretch(1)

        toolbar.addLayout(top_controls)
        toolbar.addLayout(batch_row)
        root.addLayout(toolbar)

        # Scrollable horizontal filter pills for small windows
        filter_scroll = QScrollArea()
        filter_scroll.setWidgetResizable(True)
        filter_scroll.setFrameShape(QFrame.Shape.NoFrame)
        filter_scroll.setStyleSheet("background: transparent;")
        filter_scroll.viewport().setAutoFillBackground(False)
        filter_scroll.viewport().setStyleSheet("background: transparent;")
        filter_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        filter_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        filter_scroll.setFixedHeight(44)
        filter_holder = QWidget()
        filter_holder.setStyleSheet("background: transparent;")
        filter_row = QHBoxLayout(filter_holder)
        filter_row.setContentsMargins(0, 2, 0, 2)
        filter_row.setSpacing(6)
        self._filter_buttons: dict[str, QPushButton] = {}
        filters = [
            ("ALL", "All"),
            ("DOWNLOADING", "Downloading"),
            ("QUEUED", "Queued"),
            ("PAUSED", "Paused"),
            ("WAITING_FOR_NETWORK", "Waiting for Network"),
            ("PROCESSING", "Processing"),
            ("COMPLETED", "Completed"),
            ("FAILED", "Failed"),
            ("CANCELLED", "Cancelled"),
        ]
        for key, label in filters:
            btn = QPushButton(label)
            btn.setProperty("class", "NavButton")
            btn.setProperty("active", key == "ALL")
            btn.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self._filter_buttons[key] = btn
            filter_row.addWidget(btn)
        filter_row.addStretch(1)
        filter_scroll.setWidget(filter_holder)
        root.addWidget(filter_scroll)

        # Scrollable cards list
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("background: transparent;")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self.list_container = QWidget()
        self.list_container.setStyleSheet("background: transparent;")
        self.cards_layout = QVBoxLayout(self.list_container)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(10)
        self.empty_label = QLabel("No downloads match the current filter.")
        self.empty_label.setProperty("class", "MutedText")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cards_layout.addWidget(self.empty_label)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.list_container)
        root.addWidget(self.scroll, 1)

        # Connect signals
        self.search_input.textChanged.connect(lambda _t: self.refresh())
        self.sort_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        self.pause_all_btn.clicked.connect(controller.pause_all)
        self.resume_all_btn.clicked.connect(controller.resume_all)
        self.cancel_all_btn.clicked.connect(controller.cancel_all)
        self.clear_done_btn.clicked.connect(controller.clear_completed)

        controller.task_added.connect(self._on_task_added)
        controller.task_updated.connect(self._on_task_updated)
        controller.task_removed.connect(self._on_task_removed)
        controller.queue_reordered.connect(lambda _ids: self.refresh())
        controller.thumbnail_loaded.connect(self._on_thumb_loaded)

        self.refresh()

    def _set_filter(self, key: str) -> None:
        self._active_filter = key
        for k, btn in self._filter_buttons.items():
            btn.setProperty("active", k == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.refresh()

    def refresh(self) -> None:
        tasks = self._controller.get_all_tasks()
        query = self.search_input.text().strip().lower()
        sort_mode = self.sort_combo.currentData()

        filtered = [
            t
            for t in tasks
            if self._matches_filter(t)
            and (
                not query
                or query in t.title.lower()
                or query in t.filename.lower()
                or query in t.platform.lower()
                or query in t.url.lower()
            )
        ]

        if sort_mode == "newest":
            filtered.sort(key=lambda t: t.created_at, reverse=True)
        elif sort_mode == "title":
            filtered.sort(key=lambda t: t.title.lower())
        elif sort_mode == "status":
            filtered.sort(key=lambda t: t.status.value)
        else:
            filtered.sort(key=lambda t: (t.queue_order, t.created_at))

        # Remove all cards from layout (keep stretch at end)
        for card in self._cards.values():
            card.setVisible(False)
            self.cards_layout.removeWidget(card)

        visible_count = 0
        for t in filtered:
            card = self._cards.get(t.id)
            if card is None:
                card = DownloadTaskCard(t, self._controller, self.list_container)
                self._cards[t.id] = card
            else:
                card.update_from_task(t)
            card.setVisible(True)
            self.cards_layout.insertWidget(visible_count, card)
            visible_count += 1

        self.empty_label.setVisible(visible_count == 0)

    def _matches_filter(self, task: DownloadTask) -> bool:
        if self._active_filter == "ALL":
            return True
        if self._active_filter == "PROCESSING":
            return task.status in _PROCESSING_STATUSES
        return task.status.value == self._active_filter

    def _on_task_added(self, _task_id: str) -> None:
        self.refresh()

    def _on_task_updated(self, event: TaskUpdatedEvent) -> None:
        card = self._cards.get(event.task_id)
        if card is not None:
            card.update_from_event(event)
            if self._active_filter != "ALL":
                task = self._controller.get_task(event.task_id)
                if task and not self._matches_filter(task):
                    card.setVisible(False)
        else:
            self.refresh()

    def _on_task_removed(self, task_id: str) -> None:
        card = self._cards.pop(task_id, None)
        if card is not None:
            self.cards_layout.removeWidget(card)
            card.deleteLater()
        self.refresh()

    def _on_thumb_loaded(self, url: str, data: QByteArray) -> None:
        for t in self._controller.get_all_tasks():
            if t.thumbnail_url == url and t.id in self._cards:
                self._cards[t.id].set_thumbnail(data)

