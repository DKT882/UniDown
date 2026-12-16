"""Virtualized Playlist and Gallery Selection Screen supporting large collections."""

from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QByteArray,
    QModelIndex,
    QPersistentModelIndex,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import (
    AUDIO_FORMATS,
    IMAGE_FORMATS,
    VIDEO_FORMATS,
    VIDEO_RESOLUTIONS,
    ContentType,
)
from universal_downloader.models.download import DownloadOptions
from universal_downloader.models.playlist import PlaylistInfo, PlaylistItem
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.utils.file_utils import (
    format_bytes,
    format_duration,
    resolve_category_dir,
)


class PlaylistItemModel(QAbstractListModel):
    """Virtualized Qt list model for playlists and image galleries."""

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._items: list[PlaylistItem] = []
        self._is_gallery = False
        self._thumbs: dict[str, QPixmap] = {}
        self._controller.thumbnail_loaded.connect(self._on_thumb)

    def set_items(self, items: list[PlaylistItem], *, is_gallery: bool) -> None:
        self.beginResetModel()
        self._items = items
        self._is_gallery = is_gallery
        self._thumbs.clear()
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._items)

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        item = self._items[index.row()]
        if not item.is_available:
            return Qt.ItemFlag.ItemIsEnabled
        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsUserCheckable
        )

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ):
        if not index.isValid():
            return None
        item = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            dur = (
                f"  [{format_duration(item.duration_seconds)}]"
                if item.duration_seconds
                else ""
            )
            if not item.is_available:
                reason = item.unavailable_reason or "restricted"
                return f"#{item.index}  {item.title}  -- Unavailable ({reason})"
            override_tag = ""
            if item.override_format or item.override_quality:
                parts = [p for p in (item.override_quality, item.override_format) if p]
                override_tag = f"  [Override: {' / '.join(parts)}]"
            return f"#{item.index}  {item.title}{dur}{override_tag}"
        if role == Qt.ItemDataRole.CheckStateRole:
            is_checked = item.selected and item.is_available
            return Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DecorationRole:
            if item.thumbnail_url:
                pix = self._thumbs.get(item.thumbnail_url)
                if pix is not None:
                    return pix
                raw = self._controller.request_thumbnail(item.thumbnail_url)
                if raw is not None:
                    loaded = self._make_thumb_pixmap(raw)
                    if loaded is not None:
                        self._thumbs[item.thumbnail_url] = loaded
                        return loaded
            return self._placeholder_thumb()
        return None

    @staticmethod
    def _placeholder_thumb() -> QPixmap:
        pix = QPixmap(72, 44)
        pix.fill(QColor(128, 138, 160, 45))
        return pix

    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if not index.isValid() or role != Qt.ItemDataRole.CheckStateRole:
            return False
        item = self._items[index.row()]
        if not item.is_available:
            return False
        item.selected = value == Qt.CheckState.Checked.value or value == Qt.CheckState.Checked
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        return True

    def item_at(self, row: int) -> PlaylistItem | None:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def select_all(self, selected: bool) -> None:
        for item in self._items:
            if item.is_available:
                item.selected = selected
        if self._items:
            top = self.index(0, 0)
            bot = self.index(len(self._items) - 1, 0)
            self.dataChanged.emit(top, bot, [Qt.ItemDataRole.CheckStateRole])

    def clear_overrides_on_selected(self) -> None:
        for item in self._items:
            if item.selected:
                item.override_format = None
                item.override_quality = None
                item.override_category = None
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [Qt.ItemDataRole.DisplayRole],
            )

    def selected_count(self) -> int:
        return sum(1 for item in self._items if item.selected and item.is_available)

    def _on_thumb(self, url: str, data: QByteArray) -> None:
        pix = self._make_thumb_pixmap(data)
        if pix is None:
            return
        self._thumbs[url] = pix
        for row, item in enumerate(self._items):
            if item.thumbnail_url == url:
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])

    @staticmethod
    def _make_thumb_pixmap(data: QByteArray) -> QPixmap | None:
        pix = QPixmap()
        if not pix.loadFromData(data):
            return None
        scaled = pix.scaled(
            72,
            44,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - 72) // 2)
        y = max(0, (scaled.height() - 44) // 2)
        return scaled.copy(x, y, min(72, scaled.width()), min(44, scaled.height()))


class _ItemOverrideDialog(QDialog):
    """Per-item quality/format override dialog adapted to item content type."""

    def __init__(
        self, item: PlaylistItem, *, collection_kind: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Override Options - #{item.index}")
        layout = QVBoxLayout(self)
        form = QFormLayout()

        item_ctype = item.metadata.content_type if item.metadata else None
        is_image_item = collection_kind == "gallery" or item_ctype in {
            ContentType.SINGLE_IMAGE,
            ContentType.GIF,
        }
        is_audio_item = collection_kind == "audio" or item_ctype == ContentType.SINGLE_AUDIO
        is_file_item = collection_kind == "files" or item_ctype in {
            ContentType.DOCUMENT,
            ContentType.ARCHIVE,
            ContentType.DIRECT_FILE,
        }

        self.fmt_combo = QComboBox()
        self.fmt_combo.addItem("Use global format", None)
        if is_image_item:
            for fmt in IMAGE_FORMATS[1:]:
                self.fmt_combo.addItem(fmt.upper(), fmt)
        elif is_audio_item:
            for fmt in AUDIO_FORMATS:
                self.fmt_combo.addItem(fmt.upper(), fmt)
        elif not is_file_item:
            for fmt in VIDEO_FORMATS:
                self.fmt_combo.addItem(fmt.upper(), fmt)
        if item.override_format:
            idx = self.fmt_combo.findData(item.override_format)
            if idx >= 0:
                self.fmt_combo.setCurrentIndex(idx)

        self.qual_combo = QComboBox()
        self.qual_combo.addItem("Use global quality", None)
        show_qual = not is_image_item and not is_audio_item and not is_file_item
        if show_qual:
            avail_res = (
                item.metadata.available_resolutions
                if item.metadata and item.metadata.available_resolutions
                else list(VIDEO_RESOLUTIONS)
            )
            for res in avail_res:
                self.qual_combo.addItem(res, res)
            if item.override_quality:
                idx = self.qual_combo.findData(item.override_quality)
                if idx >= 0:
                    self.qual_combo.setCurrentIndex(idx)

        form.addRow("Format:", self.fmt_combo)
        if show_qual:
            form.addRow("Quality:", self.qual_combo)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class PlaylistScreen(QWidget):
    """Playlist and gallery viewer with virtualized list and global/per-item selectors."""

    back_requested = Signal()
    download_started = Signal()

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._playlist: PlaylistInfo | None = None
        self._collection_kind: str = "video"
        self._custom_dir: Path | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        top_bar = QHBoxLayout()
        self.back_btn = QPushButton("← Back")
        self.back_btn.setProperty("class", "SecondaryButton")
        self.back_btn.clicked.connect(self.back_requested.emit)
        top_bar.addWidget(self.back_btn)
        top_bar.addStretch(1)
        root.addLayout(top_bar)

        # Header summary card
        header_card = QFrame()
        header_card.setProperty("class", "Card")
        hdr_l = QHBoxLayout(header_card)
        hdr_l.setContentsMargins(16, 14, 16, 14)
        hdr_l.setSpacing(16)

        self.thumb_label = QLabel("Collection")
        self.thumb_label.setFixedSize(160, 90)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet(
            "border-radius: 8px; background-color: rgba(128,128,128,0.12);"
        )

        hdr_info = QVBoxLayout()
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.title_label.setWordWrap(True)
        self.meta_label = QLabel()
        self.meta_label.setProperty("class", "MutedText")
        hdr_info.addWidget(self.title_label)
        hdr_info.addWidget(self.meta_label)
        hdr_l.addWidget(self.thumb_label)
        hdr_l.addLayout(hdr_info, 1)
        root.addWidget(header_card)

        # Global options bar (2 compact responsive rows)
        controls_card = QFrame()
        controls_card.setProperty("class", "Card")
        ctrl_outer = QVBoxLayout(controls_card)
        ctrl_outer.setContentsMargins(14, 10, 14, 10)
        ctrl_outer.setSpacing(8)

        ctrl_top = QHBoxLayout()
        ctrl_top.setSpacing(10)
        ctrl_top.addWidget(QLabel("Global Format:"))
        self.global_format_combo = QComboBox()
        self.global_format_combo.setMinimumHeight(34)
        ctrl_top.addWidget(self.global_format_combo, 1)

        self.global_quality_label = QLabel("Quality:")
        self.global_quality_combo = QComboBox()
        self.global_quality_combo.setMinimumHeight(34)
        ctrl_top.addWidget(self.global_quality_label)
        ctrl_top.addWidget(self.global_quality_combo, 1)

        ctrl_btns = QHBoxLayout()
        ctrl_btns.setSpacing(8)
        self.apply_global_btn = QPushButton("Apply to Selected")
        self.apply_global_btn.setProperty("class", "SecondaryButton")
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.setProperty("class", "SecondaryButton")
        self.deselect_all_btn = QPushButton("Deselect All")
        self.deselect_all_btn.setProperty("class", "SecondaryButton")
        self.override_item_btn = QPushButton("Override Highlighted")
        self.override_item_btn.setProperty("class", "SecondaryButton")

        ctrl_btns.addWidget(self.apply_global_btn)
        ctrl_btns.addWidget(self.override_item_btn)
        ctrl_btns.addStretch(1)
        ctrl_btns.addWidget(self.select_all_btn)
        ctrl_btns.addWidget(self.deselect_all_btn)

        ctrl_outer.addLayout(ctrl_top)
        ctrl_outer.addLayout(ctrl_btns)
        root.addWidget(controls_card)

        # Virtualized list view for items
        self.model = PlaylistItemModel(controller, self)
        self.list_view = QListView()
        self.list_view.setModel(self.model)
        self.list_view.setIconSize(QSize(72, 44))
        self.list_view.setUniformItemSizes(True)
        self.list_view.setSpacing(4)
        root.addWidget(self.list_view, 1)

        # Destination + Download footer
        footer = QHBoxLayout()
        footer.addWidget(QLabel("Save to:"))
        self.dest_edit = QLineEdit()
        self.dest_edit.setReadOnly(True)
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.setProperty("class", "SecondaryButton")
        self.download_btn = QPushButton("Download Selected")
        self.download_btn.setProperty("class", "PrimaryButton")
        self.download_btn.setMinimumHeight(42)

        footer.addWidget(self.dest_edit, 1)
        footer.addWidget(self.browse_btn)
        footer.addSpacing(12)
        footer.addWidget(self.download_btn)
        root.addLayout(footer)

        # Connections
        self.select_all_btn.clicked.connect(lambda: self._set_all(True))
        self.deselect_all_btn.clicked.connect(lambda: self._set_all(False))
        self.apply_global_btn.clicked.connect(self.model.clear_overrides_on_selected)
        self.override_item_btn.clicked.connect(self._override_current_item)
        self.list_view.doubleClicked.connect(lambda _idx: self._override_current_item())
        self.model.dataChanged.connect(lambda *_: self._refresh_download_button())
        self.browse_btn.clicked.connect(self._choose_directory)
        self.download_btn.clicked.connect(self._start_download)
        self._controller.thumbnail_loaded.connect(self._on_header_thumb)

    def load_playlist(self, playlist: PlaylistInfo) -> None:
        self._playlist = playlist
        self._custom_dir = None
        self._collection_kind = self._detect_collection_kind(playlist)
        is_gallery = self._collection_kind == "gallery"

        self.title_label.setText(playlist.title)
        est = (
            f"  •  Est. {format_bytes(playlist.estimated_total_bytes)}"
            if playlist.estimated_total_bytes
            else ""
        )
        self.meta_label.setText(
            f"{playlist.platform.upper()}  •  {playlist.item_count} items{est}"
        )

        self.thumb_label.setPixmap(QPixmap())
        self.thumb_label.setText("Gallery" if is_gallery else "Collection")
        if playlist.thumbnail_url:
            cached = self._controller.request_thumbnail(playlist.thumbnail_url)
            if cached is not None:
                self._apply_header_thumb(cached)

        settings = self._controller.config.settings
        default_dir = resolve_category_dir(
            Path(settings.default_download_dir),
            playlist.content_type,
            auto_categorize=settings.auto_categorize,
            playlist_title=playlist.title,
            create_playlist_folders=settings.create_playlist_folders,
        )
        self.dest_edit.setText(str(default_dir))

        self.global_format_combo.clear()
        self.global_quality_combo.clear()

        if self._collection_kind == "gallery":
            for fmt in IMAGE_FORMATS:
                self.global_format_combo.addItem(
                    "Original" if fmt == "original" else fmt.upper(), fmt
                )
            self.global_quality_label.setVisible(False)
            self.global_quality_combo.setVisible(False)
        elif self._collection_kind == "files":
            self.global_format_combo.addItem("Original File (preserve format)", "original")
            self.global_quality_label.setVisible(False)
            self.global_quality_combo.setVisible(False)
        elif self._collection_kind == "audio":
            self.global_format_combo.addItem("Original Audio", "original")
            for fmt in AUDIO_FORMATS:
                self.global_format_combo.addItem(fmt.upper(), fmt)
            self.global_quality_label.setVisible(False)
            self.global_quality_combo.setVisible(False)
        elif self._collection_kind == "mixed":
            self.global_format_combo.addItem("Original (Auto Photo / Video)", "original")
            for fmt in VIDEO_FORMATS:
                self.global_format_combo.addItem(fmt.upper(), fmt)
            self.global_quality_label.setVisible(True)
            self.global_quality_combo.setVisible(True)
            self._populate_playlist_resolutions(playlist, settings.default_video_quality)
        else:
            for fmt in VIDEO_FORMATS:
                self.global_format_combo.addItem(fmt.upper(), fmt)
            self.global_format_combo.addItem("MP3 (Audio only)", "mp3")
            self.global_quality_label.setVisible(True)
            self.global_quality_combo.setVisible(True)
            self._populate_playlist_resolutions(playlist, settings.default_video_quality)

        self.model.set_items(playlist.items, is_gallery=is_gallery)
        self._refresh_download_button()

    @staticmethod
    def _detect_collection_kind(playlist: PlaylistInfo) -> str:
        if playlist.content_type == ContentType.GALLERY:
            return "gallery"
        types = {
            item.metadata.content_type
            for item in playlist.items
            if item.is_available and item.metadata is not None
        }
        if not types:
            return "video"
        if types <= {ContentType.SINGLE_IMAGE, ContentType.GIF}:
            return "gallery"
        if types <= {ContentType.DOCUMENT, ContentType.ARCHIVE, ContentType.DIRECT_FILE}:
            return "files"
        if types == {ContentType.SINGLE_AUDIO}:
            return "audio"
        if bool(types & {ContentType.SINGLE_IMAGE, ContentType.GIF}) and bool(
            types & {ContentType.SINGLE_VIDEO, ContentType.MEDIA_STREAM}
        ):
            return "mixed"
        return "video"

    def _populate_playlist_resolutions(self, playlist: PlaylistInfo, default_qual: str) -> None:
        discovered: list[str] = []
        for item in playlist.items:
            if item.metadata and item.metadata.available_resolutions:
                for res in item.metadata.available_resolutions:
                    if res not in discovered:
                        discovered.append(res)
        if discovered:
            discovered.sort(key=lambda r: int(r.rstrip("p")), reverse=True)
            choices = ["best", *discovered]
        else:
            choices = list(VIDEO_RESOLUTIONS)
        for res in choices:
            self.global_quality_combo.addItem(res, res)
        idx = self.global_quality_combo.findData(default_qual)
        if idx >= 0:
            self.global_quality_combo.setCurrentIndex(idx)

    def _set_all(self, selected: bool) -> None:
        self.model.select_all(selected)
        self._refresh_download_button()

    def _refresh_download_button(self) -> None:
        count = self.model.selected_count()
        self.download_btn.setText(f"Download Selected ({count})")
        self.download_btn.setEnabled(count > 0)

    def _override_current_item(self) -> None:
        if self._playlist is None:
            return
        idx = self.list_view.currentIndex()
        if not idx.isValid():
            return
        item = self.model.item_at(idx.row())
        if item is None or not item.is_available:
            return
        dlg = _ItemOverrideDialog(item, collection_kind=self._collection_kind, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            item.override_format = dlg.fmt_combo.currentData()
            if self._collection_kind not in {"gallery", "files", "audio"}:
                item.override_quality = dlg.qual_combo.currentData()
            self.model.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DisplayRole])

    def _choose_directory(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Collection Download Folder", self.dest_edit.text()
        )
        if chosen:
            self._custom_dir = Path(chosen)
            self.dest_edit.setText(chosen)

    def _start_download(self) -> None:
        if self._playlist is None:
            return
        selected = [i for i in self._playlist.items if i.selected and i.is_available]
        if not selected:
            return
        kind = self._collection_kind
        fmt = self.global_format_combo.currentData()
        qual = (
            self.global_quality_combo.currentData()
            if kind in {"video", "mixed"}
            else None
        )
        audio_only = (kind == "audio") or (fmt == "mp3" and kind == "video")
        if kind == "gallery":
            category = "image"
        elif audio_only:
            category = "audio"
        elif kind in {"files", "mixed"}:
            category = "original"
        else:
            category = "video"
        options = DownloadOptions(
            category=category,
            output_format=str(fmt) if fmt else None,
            target_resolution=str(qual) if qual else None,
            audio_only=audio_only,
            keep_original=(fmt == "original"),
        )
        self._controller.enqueue_playlist(
            self._playlist, selected, options, self._custom_dir
        )
        self.download_started.emit()

    def _on_header_thumb(self, url: str, data: QByteArray) -> None:
        if self._playlist and self._playlist.thumbnail_url == url:
            self._apply_header_thumb(data)

    def _apply_header_thumb(self, data: QByteArray) -> None:
        pix = QPixmap()
        if pix.loadFromData(data):
            self.thumb_label.setPixmap(
                pix.scaled(
                    self.thumb_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
