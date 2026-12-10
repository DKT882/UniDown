"""High-level download service creating tasks and delegating queue control."""

from pathlib import Path
from uuid import uuid4

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, FallbackPreference
from universal_downloader.downloaders.queue_manager import QueueManager
from universal_downloader.models.download import DownloadOptions, DownloadTask
from universal_downloader.models.media import MediaMetadata
from universal_downloader.models.playlist import AnalysisResult, PlaylistInfo, PlaylistItem
from universal_downloader.utils.file_utils import resolve_category_dir, sanitize_filename


class DownloadService:
    """Translates analyzed media/playlists into queued DownloadTask instances."""

    def __init__(self, queue_manager: QueueManager, config: ConfigManager) -> None:
        self._queue = queue_manager
        self._config = config

    @property
    def queue(self) -> QueueManager:
        return self._queue

    async def enqueue_media(
        self,
        media: MediaMetadata,
        options: DownloadOptions,
        *,
        custom_destination_dir: Path | None = None,
        playlist_id: str | None = None,
        playlist_title: str | None = None,
        playlist_index: int | None = None,
    ) -> DownloadTask:
        """Create and enqueue a DownloadTask for a single MediaMetadata item."""
        settings = self._config.settings
        base_dir = custom_destination_dir or Path(settings.default_download_dir)
        dest_dir = resolve_category_dir(
            base_dir,
            media.content_type,
            auto_categorize=settings.auto_categorize if custom_destination_dir is None else False,
            playlist_title=playlist_title,
            create_playlist_folders=settings.create_playlist_folders,
        )

        ext = self._resolve_extension(media, options)
        raw_title = media.filename_hint or media.title
        stem = Path(raw_title).stem if Path(raw_title).suffix else raw_title
        filename = sanitize_filename(f"{stem}.{ext}" if ext else stem, strip_directory=True)

        task_id = str(uuid4())
        task_temp_dir = Path(settings.temp_dir) / task_id
        task_temp_dir.mkdir(parents=True, exist_ok=True)

        resolved_direct = media.direct_url
        if not resolved_direct and media.formats:
            if options.source_format_id:
                matched = next(
                    (f for f in media.formats if f.format_id == options.source_format_id), None
                )
                if matched:
                    resolved_direct = matched.media_url
            elif media.content_type in {ContentType.SINGLE_IMAGE, ContentType.GIF}:
                resolved_direct = media.formats[0].media_url

        quality_label = (
            options.target_resolution
            or (f"{options.audio_bitrate} kbps" if options.audio_bitrate else None)
            or "best"
        )

        task = DownloadTask(
            id=task_id,
            url=media.url,
            extractor=media.extractor,
            content_type=media.content_type,
            title=media.title,
            platform=media.platform,
            thumbnail_url=media.thumbnail_url,
            selected_format=ext,
            selected_quality=quality_label,
            options=options,
            destination_dir=str(dest_dir),
            temp_dir=str(task_temp_dir),
            filename=filename,
            total_bytes=media.content_length,
            supports_resume=media.supports_range,
            etag=media.etag,
            last_modified=media.last_modified,
            resolved_media_url=resolved_direct,
            playlist_id=playlist_id,
            playlist_index=playlist_index,
        )
        return await self._queue.enqueue(task)

    async def enqueue_playlist(
        self,
        playlist: PlaylistInfo,
        selected_items: list[PlaylistItem],
        global_options: DownloadOptions,
        *,
        custom_destination_dir: Path | None = None,
    ) -> list[DownloadTask]:
        """Enqueue all available selected items of a playlist/gallery."""
        playlist_id = str(uuid4())
        created: list[DownloadTask] = []

        for item in selected_items:
            if not item.selected or not item.is_available or not item.url:
                continue

            item_opts = global_options.model_copy()
            if item.override_category:
                item_opts.category = item.override_category
            if item.override_format:
                item_opts.output_format = item.override_format
            if item.override_quality:
                item_opts.target_resolution = item.override_quality

            if item.metadata is not None:
                media = item.metadata
                if media.content_type in {
                    ContentType.SINGLE_IMAGE,
                    ContentType.GIF,
                    ContentType.DOCUMENT,
                    ContentType.ARCHIVE,
                    ContentType.DIRECT_FILE,
                }:
                    item_opts.audio_only = False
                    item_opts.video_only = False
                    item_opts.target_resolution = None
                    if media.content_type in {
                        ContentType.DOCUMENT,
                        ContentType.ARCHIVE,
                        ContentType.DIRECT_FILE,
                    }:
                        item_opts.category = "original"
                        item_opts.output_format = None
                        item_opts.keep_original = True
                elif (
                    item_opts.target_resolution
                    and item_opts.target_resolution != "best"
                    and media.available_resolutions
                ):
                    item_opts.target_resolution = self.resolve_fallback_resolution(
                        item_opts.target_resolution,
                        media.available_resolutions,
                        self._config.settings.quality_fallback,
                    )
            else:
                ctype = (
                    ContentType.SINGLE_IMAGE
                    if playlist.content_type == ContentType.GALLERY
                    else ContentType.SINGLE_VIDEO
                )
                media = MediaMetadata(
                    url=item.url,
                    extractor=playlist.extractor,
                    platform=playlist.platform,
                    content_type=ctype,
                    title=item.title,
                    uploader=item.uploader or playlist.uploader,
                    duration_seconds=item.duration_seconds,
                    thumbnail_url=item.thumbnail_url,
                )

            task = await self.enqueue_media(
                media,
                item_opts,
                custom_destination_dir=custom_destination_dir,
                playlist_id=playlist_id,
                playlist_title=playlist.title,
                playlist_index=item.index,
            )
            created.append(task)

        return created

    async def enqueue_analysis_result(
        self,
        result: AnalysisResult,
        options: DownloadOptions,
        *,
        custom_destination_dir: Path | None = None,
    ) -> list[DownloadTask]:
        if result.is_collection and result.playlist is not None:
            return await self.enqueue_playlist(
                result.playlist,
                result.playlist.items,
                options,
                custom_destination_dir=custom_destination_dir,
            )
        if result.media is not None:
            task = await self.enqueue_media(
                result.media,
                options,
                custom_destination_dir=custom_destination_dir,
            )
            return [task]
        return []

    @staticmethod
    def resolve_fallback_resolution(
        requested: str,
        available: list[str],
        preference: FallbackPreference,
    ) -> str:
        """Select closest lower (or closest available) resolution without ever upscaling."""
        if requested == "best" or not available:
            return "best"
        if requested in available:
            return requested
        try:
            req_height = int(requested.rstrip("p"))
        except ValueError:
            return available[0]

        parsed = []
        for res in available:
            try:
                parsed.append((int(res.rstrip("p")), res))
            except ValueError:
                continue
        if not parsed:
            return available[0]

        parsed.sort(key=lambda pair: pair[0], reverse=True)
        lower_or_equal = [pair for pair in parsed if pair[0] <= req_height]
        if lower_or_equal:
            return lower_or_equal[0][1]

        if preference == FallbackPreference.CLOSEST_ANY:
            return min(parsed, key=lambda pair: abs(pair[0] - req_height))[1]

        # Never silently upscale; pick highest available below or lowest available if all higher
        return parsed[-1][1]

    @staticmethod
    def _resolve_extension(media: MediaMetadata, options: DownloadOptions) -> str:
        if options.output_format and options.output_format != "original":
            return options.output_format.lower()
        if options.audio_only and media.content_type == ContentType.SINGLE_VIDEO:
            return "m4a"
        if media.original_ext:
            return media.original_ext.lower()
        if media.formats:
            return media.formats[0].ext.lower()
        if media.content_type == ContentType.SINGLE_VIDEO:
            return "mp4"
        if media.content_type == ContentType.SINGLE_AUDIO:
            return "mp3"
        if media.content_type == ContentType.SINGLE_IMAGE:
            return "jpg"
        return "bin"
