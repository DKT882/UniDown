"""Content Preview Screen showing dynamic format, quality, and location options."""

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from universal_downloader.core.constants import (
    AUDIO_BITRATES,
    AUDIO_FORMATS,
    IMAGE_FORMATS,
    RESOLUTION_LABELS,
    VIDEO_FORMATS,
    ContentType,
)
from universal_downloader.models.download import DownloadOptions
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.ui.controllers.app_controller import AppController
from universal_downloader.utils.file_utils import (
    format_bytes,
    format_duration,
    resolve_category_dir,
)


class ContentPreviewScreen(QWidget):
    """Displays metadata and only the download options relevant to the detected content."""

    back_requested = Signal()
    download_started = Signal()

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self._media: MediaMetadata | None = None
        self._custom_dir: Path | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        top_bar = QHBoxLayout()
        self.back_btn = QPushButton("← Back")
        self.back_btn.setProperty("class", "SecondaryButton")
        self.back_btn.clicked.connect(self.back_requested.emit)
        top_bar.addWidget(self.back_btn)
        top_bar.addStretch(1)
        root.addLayout(top_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background: transparent;")
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(16)
        content_layout.setContentsMargins(0, 0, 8, 0)

        # Metadata header card
        header_card = QFrame()
        header_card.setProperty("class", "Card")
        header_layout = QHBoxLayout(header_card)
        header_layout.setContentsMargins(18, 18, 18, 18)
        header_layout.setSpacing(18)

        self.thumb_label = QLabel("No Preview")
        self.thumb_label.setFixedSize(200, 114)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet(
            "border-radius: 8px; background-color: rgba(128,128,128,0.12);"
        )

        meta_col = QVBoxLayout()
        meta_col.setSpacing(6)
        self.platform_badge = QLabel()
        self.platform_badge.setProperty("class", "MutedText")
        self.platform_badge.setStyleSheet("font-weight: 600; font-size: 12px;")

        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("font-size: 18px; font-weight: 700;")

        self.creator_label = QLabel()
        self.creator_label.setProperty("class", "MutedText")

        self.duration_label = QLabel()
        self.duration_label.setProperty("class", "MutedText")

        meta_col.addWidget(self.platform_badge)
        meta_col.addWidget(self.title_label)
        meta_col.addWidget(self.creator_label)
        meta_col.addWidget(self.duration_label)
        meta_col.addStretch(1)

        header_layout.addWidget(self.thumb_label)
        header_layout.addLayout(meta_col, 1)
        content_layout.addWidget(header_card)

        # Options card
        options_card = QFrame()
        options_card.setProperty("class", "Card")
        opt_layout = QVBoxLayout(options_card)
        opt_layout.setContentsMargins(18, 18, 18, 18)
        opt_layout.setSpacing(12)

        # Category selector (Video / Audio only / Video only / Original)
        self.category_row = QWidget()
        cat_l = QHBoxLayout(self.category_row)
        cat_l.setContentsMargins(0, 0, 0, 0)
        cat_l.addWidget(QLabel("Download Category:"))
        self.category_combo = QComboBox()
        self.category_combo.setMinimumHeight(34)
        cat_l.addWidget(self.category_combo, 1)
        opt_layout.addWidget(self.category_row)

        # Format selector
        self.format_row = QWidget()
        fmt_l = QHBoxLayout(self.format_row)
        fmt_l.setContentsMargins(0, 0, 0, 0)
        fmt_l.addWidget(QLabel("Format:"))
        self.format_combo = QComboBox()
        self.format_combo.setMinimumHeight(34)
        fmt_l.addWidget(self.format_combo, 1)
        opt_layout.addWidget(self.format_row)

        # Video quality selector
        self.quality_row = QWidget()
        qual_l = QHBoxLayout(self.quality_row)
        qual_l.setContentsMargins(0, 0, 0, 0)
        qual_l.addWidget(QLabel("Quality:"))
        self.quality_combo = QComboBox()
        self.quality_combo.setMinimumHeight(34)
        qual_l.addWidget(self.quality_combo, 1)
        opt_layout.addWidget(self.quality_row)

        # Audio bitrate selector
        self.bitrate_row = QWidget()
        bit_l = QHBoxLayout(self.bitrate_row)
        bit_l.setContentsMargins(0, 0, 0, 0)
        bit_l.addWidget(QLabel("Audio Bitrate:"))
        self.bitrate_combo = QComboBox()
        self.bitrate_combo.setMinimumHeight(34)
        bit_l.addWidget(self.bitrate_combo, 1)
        opt_layout.addWidget(self.bitrate_row)

        self.quality_note_label = QLabel()
        self.quality_note_label.setProperty("class", "MutedText")
        self.quality_note_label.setWordWrap(True)
        opt_layout.addWidget(self.quality_note_label)

        # Extra options (thumbnail, subtitles, captions, embed)
        self.extras_widget = QWidget()
        extras_l = QVBoxLayout(self.extras_widget)
        extras_l.setContentsMargins(0, 4, 0, 0)
        extras_l.setSpacing(6)
        self.chk_thumbnail = QCheckBox("Download thumbnail")
        self.chk_subtitles = QCheckBox("Download subtitles")
        self.chk_auto_captions = QCheckBox("Download automatic captions")
        self.chk_embed_subs = QCheckBox("Embed subtitles into video")
        extras_l.addWidget(self.chk_thumbnail)
        extras_l.addWidget(self.chk_subtitles)
        extras_l.addWidget(self.chk_auto_captions)
        extras_l.addWidget(self.chk_embed_subs)
        opt_layout.addWidget(self.extras_widget)

        # Size + destination row
        self.size_label = QLabel("Estimated size: Unknown")
        self.size_label.setStyleSheet("font-weight: 600;")
        opt_layout.addWidget(self.size_label)

        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("Save to:"))
        self.dest_edit = QLineEdit()
        self.dest_edit.setReadOnly(True)
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.setProperty("class", "SecondaryButton")
        dest_row.addWidget(self.dest_edit, 1)
        dest_row.addWidget(self.browse_btn)
        opt_layout.addLayout(dest_row)

        content_layout.addWidget(options_card)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.download_btn = QPushButton("Download")
        self.download_btn.setProperty("class", "PrimaryButton")
        self.download_btn.setMinimumWidth(180)
        self.download_btn.setMinimumHeight(44)
        footer.addWidget(self.download_btn)
        root.addLayout(footer)

        # Signals
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        self.format_combo.currentIndexChanged.connect(self._update_estimated_size)
        self.quality_combo.currentIndexChanged.connect(self._update_estimated_size)
        self.bitrate_combo.currentIndexChanged.connect(self._update_audio_note)
        self.browse_btn.clicked.connect(self._choose_directory)
        self.download_btn.clicked.connect(self._start_download)
        self._controller.thumbnail_loaded.connect(self._on_thumbnail_loaded)

    def load_media(self, media: MediaMetadata) -> None:
        self._media = media
        self._custom_dir = None

        badge = f"{media.platform.upper()}  •  {media.content_type.value.upper()}"
        self.platform_badge.setText(badge)
        self.title_label.setText(media.title)
        self.creator_label.setText(f"Creator: {media.uploader}" if media.uploader else "")
        self.creator_label.setVisible(bool(media.uploader))
        self.duration_label.setText(
            f"Duration: {format_duration(media.duration_seconds)}"
            if media.duration_seconds
            else ""
        )
        self.duration_label.setVisible(bool(media.duration_seconds))

        self.thumb_label.setPixmap(QPixmap())
        self.thumb_label.setText("Loading preview..." if media.thumbnail_url else "File / Media")
        if media.thumbnail_url:
            cached = self._controller.request_thumbnail(media.thumbnail_url)
            if cached is not None:
                self._apply_thumbnail(cached)

        # Default save directory
        settings = self._controller.config.settings
        default_dir = resolve_category_dir(
            Path(settings.default_download_dir),
            media.content_type,
            auto_categorize=settings.auto_categorize,
        )
        self.dest_edit.setText(str(default_dir))

        self._populate_controls_for_content_type(media)

    def _populate_controls_for_content_type(self, media: MediaMetadata) -> None:
        self.category_combo.blockSignals(True)
        self.category_combo.clear()

        ctype = media.content_type
        if ctype in {ContentType.SINGLE_VIDEO, ContentType.MEDIA_STREAM}:
            self.category_combo.addItem("Video (with audio)", "video")
            self.category_combo.addItem("Audio only", "audio")
            self.category_combo.addItem("Video without audio", "video_only")
            self.category_combo.addItem("Original media without conversion", "original")
            self.category_row.setVisible(True)
        elif ctype == ContentType.SINGLE_AUDIO:
            self.category_combo.addItem("Audio", "audio")
            self.category_row.setVisible(False)
        elif ctype in {ContentType.SINGLE_IMAGE, ContentType.GIF}:
            self.category_combo.addItem("Image", "image")
            self.category_row.setVisible(False)
        else:
            # Direct documents, PDFs, ZIP/RAR archives, software files
            self.category_combo.addItem("Original File", "original")
            self.category_row.setVisible(False)

        self.category_combo.blockSignals(False)

        # Extras visibility strictly reflects real availability
        is_media = ctype in {
            ContentType.SINGLE_VIDEO,
            ContentType.MEDIA_STREAM,
            ContentType.SINGLE_AUDIO,
        }
        self.extras_widget.setVisible(is_media)
        self.chk_thumbnail.setChecked(False)
        self.chk_thumbnail.setVisible(bool(media.thumbnail_url) and is_media)
        self.chk_subtitles.setChecked(False)
        self.chk_subtitles.setVisible(media.has_subtitles)
        self.chk_auto_captions.setChecked(False)
        self.chk_auto_captions.setVisible(media.has_auto_captions)
        self.chk_embed_subs.setChecked(False)
        self.chk_embed_subs.setVisible(
            ctype == ContentType.SINGLE_VIDEO and (media.has_subtitles or media.has_auto_captions)
        )

        self._on_category_changed()

    def _on_category_changed(self) -> None:
        if self._media is None:
            return
        cat = self.category_combo.currentData()
        ctype = self._media.content_type
        settings = self._controller.config.settings

        self.format_combo.blockSignals(True)
        self.quality_combo.blockSignals(True)
        self.bitrate_combo.blockSignals(True)
        self.format_combo.clear()
        self.quality_combo.clear()
        self.bitrate_combo.clear()

        if cat in {"video", "video_only"}:
            self.format_row.setVisible(True)
            self.quality_row.setVisible(True)
            self.bitrate_row.setVisible(False)
            for fmt in VIDEO_FORMATS:
                self.format_combo.addItem(fmt.upper(), fmt)

            self.quality_combo.addItem(RESOLUTION_LABELS["best"], {"res": "best", "fmt": None})
            seen_fmt_ids: set[str] = set()
            for res in self._media.available_resolutions:
                label = RESOLUTION_LABELS.get(res, res)
                matched = self._find_best_format_for_res(self._media, res)
                if matched:
                    seen_fmt_ids.add(matched.format_id)
                    label = self._format_video_label(
                        label, matched, include_combined=(cat == "video")
                    )
                self.quality_combo.addItem(label, {"res": res, "fmt": matched})

            # Include additional distinct source streams (e.g. VP9/AV1/combined progressive)
            extra_videos = sorted(
                (
                    f
                    for f in self._media.formats
                    if f.has_video and f.format_id not in seen_fmt_ids
                ),
                key=lambda f: (f.height or 0, f.filesize_bytes or 0),
                reverse=True,
            )
            for vf in extra_videos:
                res_lbl = RESOLUTION_LABELS.get(
                    vf.resolution or "", vf.resolution or vf.quality_label
                )
                lbl = self._format_video_label(res_lbl, vf, include_combined=cat == "video")
                self.quality_combo.addItem(lbl, {"res": vf.resolution or "best", "fmt": vf})

            for i in range(self.quality_combo.count()):
                data = self.quality_combo.itemData(i)
                if isinstance(data, dict) and data.get("res") == settings.default_video_quality:
                    self.quality_combo.setCurrentIndex(i)
                    break
            self.quality_note_label.setText("")

        elif cat == "audio":
            self.format_row.setVisible(True)
            audio_streams = sorted(
                (f for f in self._media.formats if f.has_audio),
                key=lambda f: (
                    1 if f.is_audio_only else 0,
                    f.audio_bitrate_kbps or 0,
                    f.filesize_bytes or 0,
                ),
                reverse=True,
            )
            self.quality_row.setVisible(bool(audio_streams))
            self.bitrate_row.setVisible(True)
            self.quality_combo.addItem("Best available audio source", {"res": "best", "fmt": None})
            for af in audio_streams:
                br_str = f"{int(af.audio_bitrate_kbps)} kbps" if af.audio_bitrate_kbps else "Audio"
                codec_str = af.acodec.split(".")[0] if af.acodec else af.ext.upper()
                tag = "Source Audio" if af.is_audio_only else "From Video+Audio"
                size_str = f", {af.display_size}" if af.filesize_bytes else ""
                self.quality_combo.addItem(
                    f"{br_str} {af.ext.upper()} ({codec_str}, {tag}{size_str})",
                    {"res": "audio", "fmt": af},
                )

            self.format_combo.addItem("Original audio (no conversion)", "original")
            for fmt in AUDIO_FORMATS:
                self.format_combo.addItem(fmt.upper(), fmt)
            idx = self.format_combo.findData(settings.default_audio_format)
            if idx >= 0:
                self.format_combo.setCurrentIndex(idx)

            for br in AUDIO_BITRATES:
                lbl = (
                    "Best available source quality" if br == "best" else f"{br} kbps (converted)"
                )
                self.bitrate_combo.addItem(lbl, br)
            b_idx = self.bitrate_combo.findData(settings.default_audio_bitrate)
            if b_idx >= 0:
                self.bitrate_combo.setCurrentIndex(b_idx)
            self._update_audio_note()

        elif cat == "image":
            self.format_row.setVisible(True)
            self.quality_row.setVisible(False)
            self.bitrate_row.setVisible(False)
            for fmt in IMAGE_FORMATS:
                label = "Original image" if fmt == "original" else fmt.upper()
                self.format_combo.addItem(label, fmt)
            self.quality_note_label.setText("")

        else:
            # Original media without conversion OR direct file
            self.format_row.setVisible(False)
            is_media_stream = ctype in {ContentType.SINGLE_VIDEO, ContentType.MEDIA_STREAM}
            self.quality_row.setVisible(is_media_stream and bool(self._media.formats))
            self.bitrate_row.setVisible(False)
            if is_media_stream and self._media.formats:
                self.quality_combo.addItem(
                    "Best original stream (Video + Audio)", {"res": "best", "fmt": None}
                )
                for f in sorted(
                    self._media.formats,
                    key=lambda x: (
                        1 if (x.has_video and x.has_audio) else 0,
                        x.height or 0,
                        x.audio_bitrate_kbps or 0,
                    ),
                    reverse=True,
                ):
                    kind = (
                        "Video+Audio"
                        if (f.has_video and f.has_audio)
                        else ("Video only" if f.has_video else "Audio only")
                    )
                    lbl = f"{f.quality_label} • {f.ext.upper()} [{kind}]"
                    if f.filesize_bytes:
                        lbl = f"{lbl} ({f.display_size})"
                    self.quality_combo.addItem(lbl, {"res": f.resolution or "best", "fmt": f})
                self.quality_note_label.setText(
                    "Downloads the selected original source stream without re-encoding."
                )
            else:
                ext = (self._media.original_ext or "file").upper()
                resume_note = (
                    "Supports multi-connection & resume."
                    if self._media.supports_range
                    else "Single-connection download (server does not advertise Range support)."
                )
                self.quality_note_label.setText(f"Original {ext} file preserved. {resume_note}")

        self.format_combo.blockSignals(False)
        self.quality_combo.blockSignals(False)
        self.bitrate_combo.blockSignals(False)
        if ctype in {ContentType.DOCUMENT, ContentType.ARCHIVE, ContentType.DIRECT_FILE}:
            self.extras_widget.setVisible(False)
        self._update_estimated_size()

    def _update_audio_note(self) -> None:
        if self._media is None:
            return
        src_kbps = max(
            (f.audio_bitrate_kbps or 0.0 for f in self._media.formats if f.has_audio),
            default=0.0,
        )
        src_str = f"Source audio: ~{int(src_kbps)} kbps. " if src_kbps > 0 else ""
        self.quality_note_label.setText(
            f"{src_str}Note: Converting a lower-bitrate source to a higher bitrate "
            "does not improve original audio quality."
        )

    @staticmethod
    def _format_video_label(base: str, matched: FormatOption, *, include_combined: bool) -> str:
        extra: list[str] = [matched.ext.upper()]
        if matched.fps:
            extra.append(f"{int(matched.fps)}fps")
        if matched.vcodec:
            extra.append(matched.vcodec.split(".")[0])
        if include_combined:
            extra.append("Video+Audio" if matched.has_audio else "Merged w/ Audio")
        if matched.filesize_bytes:
            extra.append(matched.display_size)
        return f"{base}  ({', '.join(extra)})"

    def _update_estimated_size(self) -> None:
        if self._media is None:
            return
        q_data = self.quality_combo.currentData()
        matched: FormatOption | None = q_data.get("fmt") if isinstance(q_data, dict) else None
        if matched is not None and matched.filesize_bytes:
            prefix = "~" if matched.filesize_is_estimate else ""
            self.size_label.setText(
                f"Estimated size: {prefix}{format_bytes(matched.filesize_bytes)}"
            )
            return
        if self._media.content_length:
            self.size_label.setText(f"Size: {format_bytes(self._media.content_length)}")
        else:
            self.size_label.setText("Estimated size: Unknown")

    @staticmethod
    def _find_best_format_for_res(media: MediaMetadata, res: str) -> FormatOption | None:
        candidates = [f for f in media.formats if f.resolution == res and f.has_video]
        if not candidates:
            return None
        return max(
            candidates,
            key=lambda f: (1 if f.has_audio else 0, f.filesize_bytes or 0, f.fps or 0),
        )

    def _choose_directory(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Download Folder", self.dest_edit.text()
        )
        if chosen:
            self._custom_dir = Path(chosen)
            self.dest_edit.setText(chosen)

    def _start_download(self) -> None:
        if self._media is None:
            return
        cat = str(self.category_combo.currentData() or "original")
        fmt = self.format_combo.currentData()
        q_data = self.quality_combo.currentData()
        br = self.bitrate_combo.currentData()

        res: str | None = None
        matched_fmt: FormatOption | None = None
        if isinstance(q_data, dict):
            res = q_data.get("res")
            matched_fmt = q_data.get("fmt")
        elif isinstance(q_data, str):
            res = q_data

        source_fmt_id = matched_fmt.format_id if matched_fmt is not None else None
        source_is_combined = bool(
            matched_fmt is not None and matched_fmt.has_video and matched_fmt.has_audio
        )
        if source_fmt_id is None and cat in {"video", "video_only"} and res and res != "best":
            matched = self._find_best_format_for_res(self._media, str(res))
            if matched:
                source_fmt_id = matched.format_id
                source_is_combined = matched.has_video and matched.has_audio

        src_kbps = max(
            (f.audio_bitrate_kbps or 0.0 for f in self._media.formats if f.has_audio),
            default=0.0,
        ) or None

        options = DownloadOptions(
            category=cat,
            output_format=str(fmt) if fmt else None,
            target_resolution=str(res) if res else None,
            audio_bitrate=str(br) if br else None,
            source_format_id=source_fmt_id,
            source_is_combined=source_is_combined,
            download_thumbnail=self.chk_thumbnail.isChecked(),
            download_subtitles=self.chk_subtitles.isChecked(),
            download_auto_captions=self.chk_auto_captions.isChecked(),
            embed_subtitles=self.chk_embed_subs.isChecked(),
            video_only=(cat == "video_only"),
            audio_only=(cat == "audio"),
            keep_original=(cat == "original"),
            source_bitrate_kbps=src_kbps,
        )
        self._controller.enqueue_media(self._media, options, self._custom_dir)
        self.download_started.emit()

    def _on_thumbnail_loaded(self, url: str, data: QByteArray) -> None:
        if self._media and self._media.thumbnail_url == url:
            self._apply_thumbnail(data)

    def _apply_thumbnail(self, data: QByteArray) -> None:
        pix = QPixmap()
        if pix.loadFromData(data):
            scaled = pix.scaled(
                self.thumb_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.thumb_label.setPixmap(scaled)
