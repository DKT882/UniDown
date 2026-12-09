"""Integration tests for Phase 6 FFmpeg/FFprobe/Pillow media processing."""

import asyncio
import shutil
from pathlib import Path

import pytest
from PIL import Image

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, DownloadStatus
from universal_downloader.core.exceptions import DownloadCancelledError, FFmpegUnavailableError
from universal_downloader.database.repositories import SettingsRepository
from universal_downloader.downloaders.base import DownloadResult
from universal_downloader.models.download import DownloadOptions, DownloadTask
from universal_downloader.services.conversion_service import ConversionService

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


async def _generate_test_av(
    ffmpeg: str, video_out: Path, audio_out: Path, duration: float = 1.0
) -> None:
    p1 = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=blue:s=160x120:d={duration}",
        "-c:v",
        "libx264",
        str(video_out),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await p1.communicate()
    assert p1.returncode == 0

    p2 = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:a",
        "aac",
        str(audio_out),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await p2.communicate()
    assert p2.returncode == 0


@pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg/FFprobe not installed on PATH")
@pytest.mark.asyncio
async def test_ffmpeg_merge_convert_probe_and_cancel(
    settings_repo: SettingsRepository, tmp_path: Path
) -> None:
    cfg = ConfigManager(settings_repo)
    svc = ConversionService(cfg)
    ffmpeg_path = str(svc.get_ffmpeg_path())

    v_in = tmp_path / "video.mp4"
    a_in = tmp_path / "audio.m4a"
    await _generate_test_av(ffmpeg_path, v_in, a_in, duration=1.0)

    merged = tmp_path / "merged.mp4"
    await svc.merge_streams(v_in, a_in, merged)
    assert merged.exists() and merged.stat().st_size > 0

    probed = await svc.probe_media(merged)
    codec_types = {s.get("codec_type") for s in probed.get("streams", [])}
    assert codec_types == {"video", "audio"}

    # Convert merged MP4 to MKV and MP3 audio
    mkv_out = tmp_path / "converted.mkv"
    await svc.convert_video(merged, mkv_out, target_ext="mkv")
    assert mkv_out.exists() and mkv_out.stat().st_size > 0

    mp3_out = tmp_path / "extracted.mp3"
    await svc.convert_audio(merged, mp3_out, target_format="mp3", bitrate_kbps="128")
    assert mp3_out.exists() and mp3_out.stat().st_size > 0

    # Cancellation during longer FFmpeg transcode
    long_v = tmp_path / "long_v.mp4"
    long_a = tmp_path / "long_a.m4a"
    await _generate_test_av(ffmpeg_path, long_v, long_a, duration=8.0)

    cancel_event = asyncio.Event()
    cancel_out = tmp_path / "cancelled.webm"
    transcode_task = asyncio.create_task(
        svc.convert_video(long_v, cancel_out, target_ext="webm", cancel_event=cancel_event)
    )
    await asyncio.sleep(0.15)
    cancel_event.set()
    with pytest.raises(DownloadCancelledError):
        await transcode_task


@pytest.mark.asyncio
async def test_pillow_image_conversion_without_ffmpeg(
    settings_repo: SettingsRepository, tmp_path: Path
) -> None:
    cfg = ConfigManager(settings_repo)
    svc = ConversionService(cfg)

    src_png = tmp_path / "pic.png"
    Image.new("RGBA", (32, 32), (255, 0, 0, 255)).save(src_png, format="PNG")

    task = DownloadTask(
        url="https://example.com/pic.png",
        extractor="direct_http",
        content_type=ContentType.SINGLE_IMAGE,
        title="pic",
        platform="example.com",
        options=DownloadOptions(category="image", output_format="jpg"),
        destination_dir=str(tmp_path / "out"),
        temp_dir=str(tmp_path),
        filename="pic.jpg",
    )
    dl_result = DownloadResult(
        primary_file=src_png, total_bytes=src_png.stat().st_size, auxiliary_files=[]
    )

    stages: list[DownloadStatus] = []

    async def set_stage(st: DownloadStatus, _note: str | None) -> None:
        stages.append(st)

    converted = await svc.process_download(task, dl_result, asyncio.Event(), set_stage)
    assert converted.suffix == ".jpg"
    assert converted.exists()
    assert DownloadStatus.CONVERTING in stages


@pytest.mark.asyncio
async def test_missing_ffmpeg_reports_clear_error(
    settings_repo: SettingsRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ConfigManager(settings_repo)
    cfg.update(
        cfg.settings.model_copy(update={"ffmpeg_path": str(tmp_path / "nonexistent_dir")})
    )
    monkeypatch.setattr(
        "universal_downloader.utils.platform_utils.shutil.which", lambda _name: None
    )

    svc = ConversionService(cfg)
    with pytest.raises(FFmpegUnavailableError):
        await svc.merge_streams(tmp_path / "v.mp4", tmp_path / "a.m4a", tmp_path / "out.mp4")
