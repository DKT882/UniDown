"""FFmpeg, FFprobe, and Pillow media processing service with safe cancellation."""

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from PIL import Image

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, DownloadStatus
from universal_downloader.core.exceptions import (
    ConversionError,
    DownloadCancelledError,
    FFmpegUnavailableError,
)
from universal_downloader.downloaders.base import DownloadResult
from universal_downloader.models.download import DownloadTask
from universal_downloader.utils.file_utils import sanitize_filename
from universal_downloader.utils.logging import get_logger
from universal_downloader.utils.platform_utils import find_executable, windows_no_window_kwargs

logger = get_logger("services.conversion")

_AUDIO_CODEC_MAP = {
    "mp3": "libmp3lame",
    "m4a": "aac",
    "aac": "aac",
    "wav": "pcm_s16le",
    "flac": "flac",
    "ogg": "libvorbis",
    "opus": "libopus",
}


class ConversionService:
    """Handles FFprobe inspection, stream merging, A/V transcoding, and image conversion."""

    def __init__(self, config: ConfigManager) -> None:
        self._config = config

    def get_ffmpeg_path(self) -> Path | None:
        return find_executable("ffmpeg", self._config.settings.ffmpeg_path)

    def get_ffprobe_path(self) -> Path | None:
        return find_executable("ffprobe", self._config.settings.ffmpeg_path)

    async def probe_media(self, file_path: Path) -> dict[str, Any]:
        """Inspect media file streams and format metadata using ffprobe (shell=False)."""
        ffprobe = self.get_ffprobe_path()
        if ffprobe is None:
            raise FFmpegUnavailableError(
                "FFprobe is not available. Install FFmpeg/FFprobe or set its path in Settings."
            )

        proc = await asyncio.create_subprocess_exec(
            str(ffprobe),
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **windows_no_window_kwargs(),
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise ConversionError(
                "Failed to inspect media streams with FFprobe.",
                details=stderr.decode("utf-8", errors="replace"),
            )
        return json.loads(stdout.decode("utf-8", errors="replace"))

    async def process_download(
        self,
        task: DownloadTask,
        dl_result: DownloadResult,
        cancel_event: asyncio.Event,
        set_stage: Callable[[DownloadStatus, str | None], Awaitable[None]],
    ) -> Path:
        """Merge, convert, or embed subtitles as needed; returns path ready for verification."""
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled.")

        opts = task.options
        primary = dl_result.primary_file
        temp_dir = Path(task.temp_dir)

        # 1. Still image conversion via Pillow (no FFmpeg required)
        if (
            task.content_type in {ContentType.SINGLE_IMAGE, ContentType.GIF}
            and opts.output_format
            and opts.output_format != "original"
            and primary.exists()
            and primary.suffix.lstrip(".").lower() != opts.output_format.lower()
        ):
            await set_stage(
                DownloadStatus.CONVERTING,
                f"Converting image to {opts.output_format.upper()}...",
            )
            return await asyncio.to_thread(
                self._convert_image_sync, primary, temp_dir, opts.output_format.lower()
            )

        # 2. Check if separate video + audio streams need explicit FFmpeg merge
        if (
            dl_result.needs_ffmpeg_merge
            and dl_result.media_files
            and len(dl_result.media_files) >= 2
        ):
            await set_stage(DownloadStatus.MERGING, "Merging video and audio streams...")
            target_ext = (opts.output_format or "mp4").lower()
            stem = sanitize_filename(Path(task.filename).stem)
            merged_path = temp_dir / f"{stem}.{target_ext}"
            await self.merge_streams(
                dl_result.media_files[0],
                dl_result.media_files[1],
                merged_path,
                cancel_event=cancel_event,
            )
            primary = merged_path

        if not primary.exists():
            return primary

        current_ext = primary.suffix.lstrip(".").lower()
        target_ext = (opts.output_format or "").lower()
        stem = sanitize_filename(Path(task.filename).stem)

        # 3. Video-only stripping audio
        if opts.video_only and current_ext != "original":
            out_ext = (
                target_ext if target_ext and target_ext != "original" else (current_ext or "mp4")
            )
            out_path = temp_dir / f"{stem}.{out_ext}"
            if out_path == primary:
                out_path = temp_dir / f"{stem}_noaudio.{out_ext}"
            await set_stage(DownloadStatus.CONVERTING, "Removing audio track...")
            await self.strip_audio(primary, out_path, cancel_event=cancel_event)
            return out_path

        # 4. Audio-only extraction / transcoding
        if (
            (opts.audio_only or task.content_type == ContentType.SINGLE_AUDIO)
            and target_ext
            and target_ext != "original"
            and (
                current_ext != target_ext
                or (opts.audio_bitrate and opts.audio_bitrate != "best")
            )
        ):
            out_path = temp_dir / f"{stem}.{target_ext}"
            if out_path == primary:
                out_path = temp_dir / f"{stem}_conv.{target_ext}"
            await set_stage(
                DownloadStatus.CONVERTING,
                f"Converting audio to {target_ext.upper()}...",
            )
            await self.convert_audio(
                primary,
                out_path,
                target_format=target_ext,
                bitrate_kbps=opts.audio_bitrate,
                cancel_event=cancel_event,
            )
            return out_path

        # 5. Video container conversion / subtitle embedding
        sub_files = [
            p
            for p in dl_result.auxiliary_files
            if p.exists() and p.suffix.lower() in {".vtt", ".srt", ".ass"}
        ]
        needs_sub_embed = bool(opts.embed_subtitles and sub_files)
        needs_video_convert = (
            task.content_type in {ContentType.SINGLE_VIDEO, ContentType.MEDIA_STREAM}
            and not opts.keep_original
            and bool(target_ext)
            and target_ext != "original"
            and target_ext != current_ext
        )

        if needs_video_convert or needs_sub_embed:
            out_ext = target_ext if target_ext and target_ext != "original" else current_ext
            out_path = temp_dir / f"{stem}.{out_ext}"
            if out_path == primary:
                out_path = temp_dir / f"{stem}_proc.{out_ext}"
            await set_stage(
                DownloadStatus.CONVERTING,
                f"Processing media ({out_ext.upper()})...",
            )
            await self.convert_video(
                primary,
                out_path,
                target_ext=out_ext,
                subtitle_file=sub_files[0] if needs_sub_embed else None,
                cancel_event=cancel_event,
            )
            return out_path

        return primary

    async def merge_streams(
        self,
        video_path: Path,
        audio_path: Path,
        output_path: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        """Merge separate video and audio files, preferring lossless stream copy."""
        args = [
            "-y",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-c",
            "copy",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-shortest",
            str(output_path),
        ]
        try:
            await self._run_ffmpeg(args, cancel_event=cancel_event)
            return output_path
        except ConversionError:
            # Fallback when container (e.g. MP4) doesn't support source audio/video codec
            fallback_args = [
                "-y",
                "-i",
                str(video_path),
                "-i",
                str(audio_path),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-shortest",
                str(output_path),
            ]
            await self._run_ffmpeg(fallback_args, cancel_event=cancel_event)
            return output_path

    async def convert_audio(
        self,
        input_path: Path,
        output_path: Path,
        *,
        target_format: str,
        bitrate_kbps: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        codec = _AUDIO_CODEC_MAP.get(target_format.lower(), "aac")
        args = ["-y", "-i", str(input_path), "-vn", "-c:a", codec]
        if bitrate_kbps and bitrate_kbps != "best" and target_format.lower() not in {"wav", "flac"}:
            args.extend(["-b:a", f"{bitrate_kbps}k"])
        args.append(str(output_path))
        await self._run_ffmpeg(args, cancel_event=cancel_event)
        return output_path

    async def strip_audio(
        self,
        input_path: Path,
        output_path: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        args = ["-y", "-i", str(input_path), "-c:v", "copy", "-an", str(output_path)]
        try:
            await self._run_ffmpeg(args, cancel_event=cancel_event)
        except ConversionError:
            args = ["-y", "-i", str(input_path), "-c:v", "libx264", "-an", str(output_path)]
            await self._run_ffmpeg(args, cancel_event=cancel_event)
        return output_path

    async def convert_video(
        self,
        input_path: Path,
        output_path: Path,
        *,
        target_ext: str,
        subtitle_file: Path | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> Path:
        args = ["-y", "-i", str(input_path)]
        if subtitle_file is not None:
            args.extend(["-i", str(subtitle_file)])

        sub_codec = "mov_text" if target_ext == "mp4" else "srt"
        if subtitle_file is not None:
            args.extend(["-c", "copy", "-c:s", sub_codec])
        else:
            args.extend(["-c", "copy"])
        args.append(str(output_path))

        try:
            await self._run_ffmpeg(args, cancel_event=cancel_event)
            return output_path
        except ConversionError:
            # Transcode cleanly if container does not accept lossless stream copy
            v_codec = "libvpx-vp9" if target_ext == "webm" else "libx264"
            a_codec = "libopus" if target_ext == "webm" else "aac"
            transcode = [
                "-y",
                "-i",
                str(input_path),
            ]
            if subtitle_file is not None:
                transcode.extend(["-i", str(subtitle_file)])
            transcode.extend(["-c:v", v_codec, "-c:a", a_codec])
            if subtitle_file is not None:
                transcode.extend(["-c:s", sub_codec])
            transcode.append(str(output_path))
            await self._run_ffmpeg(transcode, cancel_event=cancel_event)
            return output_path

    async def _run_ffmpeg(
        self,
        args: list[str],
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        ffmpeg = self.get_ffmpeg_path()
        if ffmpeg is None:
            raise FFmpegUnavailableError(
                "FFmpeg is required for merging or converting media. "
                "Install FFmpeg or set its location in Settings -> Advanced."
            )

        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Conversion cancelled by user.")

        proc = await asyncio.create_subprocess_exec(
            str(ffmpeg),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **windows_no_window_kwargs(),
        )

        comm_task = asyncio.create_task(proc.communicate())
        cancel_task = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )

        try:
            wait_set = {comm_task} | ({cancel_task} if cancel_task is not None else set())
            done, _ = await asyncio.wait(wait_set, return_when=asyncio.FIRST_COMPLETED)

            if (
                cancel_task is not None
                and cancel_task in done
                and cancel_event
                and cancel_event.is_set()
            ):
                await self._terminate_process(proc)
                if not comm_task.done():
                    comm_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await comm_task
                raise DownloadCancelledError("Media processing cancelled by user.")

            _stdout, stderr = await comm_task
        except asyncio.CancelledError:
            await self._terminate_process(proc)
            if not comm_task.done():
                comm_task.cancel()
            raise DownloadCancelledError("Media processing cancelled.") from None
        finally:
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()

        if proc.returncode != 0:
            err_text = stderr.decode("utf-8", errors="replace").strip()
            details = (
                err_text[-1200:] if err_text else f"FFmpeg exited with code {proc.returncode}"
            )
            raise ConversionError(
                "FFmpeg failed while processing the media file.",
                details=details,
            )

    @staticmethod
    async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()

    @staticmethod
    def _convert_image_sync(source_path: Path, temp_dir: Path, target_ext: str) -> Path:
        out_path = temp_dir / f"{source_path.stem}.{target_ext}"
        if out_path == source_path:
            out_path = temp_dir / f"{source_path.stem}_converted.{target_ext}"
        fmt_map = {
            "jpg": "JPEG",
            "jpeg": "JPEG",
            "png": "PNG",
            "webp": "WEBP",
            "gif": "GIF",
            "bmp": "BMP",
        }
        pil_fmt = fmt_map.get(target_ext, target_ext.upper())
        with Image.open(source_path) as img:
            converted = img
            if pil_fmt in {"JPEG", "BMP"} and img.mode in {"RGBA", "P", "LA"}:
                converted = img.convert("RGB")
            converted.save(out_path, format=pil_fmt)
        return out_path
