"""Unit tests for Phase 1 foundation: validators, state machine, DB, config, logging."""

from pathlib import Path

import pytest

from universal_downloader.core.async_runtime import AsyncRuntime
from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType, DownloadStatus, DuplicatePolicy
from universal_downloader.core.exceptions import (
    InsufficientDiskSpaceError,
    InvalidStateTransitionError,
    InvalidURLError,
    UnsafePathError,
)
from universal_downloader.core.state_machine import DownloadStateMachine
from universal_downloader.database.repositories import DownloadRepository, SettingsRepository
from universal_downloader.models.download import ChunkRecord, DownloadTask
from universal_downloader.models.settings import AppSettings
from universal_downloader.utils.file_utils import (
    check_disk_space,
    ensure_within_directory,
    resolve_duplicate_path,
    sanitize_filename,
)
from universal_downloader.utils.logging import redact_sensitive_text
from universal_downloader.utils.platform_utils import (
    is_windows,
    patch_yt_dlp_windows_popen,
    windows_no_window_kwargs,
)
from universal_downloader.utils.validators import is_valid_http_url, validate_and_normalize_url


def test_url_validation_accepts_valid_and_rejects_invalid() -> None:
    assert is_valid_http_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert is_valid_http_url("http://localhost:8080/file.zip")
    assert is_valid_http_url("http://127.0.0.1:9000/video.mp4")
    assert not is_valid_http_url("not a url")
    assert not is_valid_http_url("ftp://example.com/file.zip")
    assert not is_valid_http_url("file:///etc/passwd")
    assert not is_valid_http_url("javascript:alert(1)")
    assert not is_valid_http_url("")

    normalized = validate_and_normalize_url("HTTPS://Example.COM/path/file.pdf#page=2")
    assert normalized == "https://Example.COM/path/file.pdf"

    with pytest.raises(InvalidURLError):
        validate_and_normalize_url("plain search query")


def test_filename_sanitization_and_path_traversal_guard(tmp_path: Path) -> None:
    assert sanitize_filename("../../etc/passwd", strip_directory=True) == "passwd"
    assert sanitize_filename('bad<>:"/\\|?*name.mp4') == "bad_________name.mp4"
    assert sanitize_filename("CON.txt") == "_CON.txt"
    assert sanitize_filename("   ...  ") == "download"

    inside = ensure_within_directory(tmp_path, tmp_path / "Videos" / "movie.mp4")
    assert inside == (tmp_path / "Videos" / "movie.mp4").resolve()

    with pytest.raises(UnsafePathError):
        ensure_within_directory(tmp_path, tmp_path.parent / "escape.txt")


def test_duplicate_filename_policies(tmp_path: Path) -> None:
    existing = tmp_path / "sample.mp4"
    existing.write_bytes(b"data")

    renamed, skip = resolve_duplicate_path(tmp_path, "sample.mp4", DuplicatePolicy.RENAME)
    assert not skip
    assert renamed.name == "sample (1).mp4"

    skipped_path, skip_flag = resolve_duplicate_path(tmp_path, "sample.mp4", DuplicatePolicy.SKIP)
    assert skip_flag
    assert skipped_path == existing.resolve()


def test_disk_space_check_raises_when_too_large(tmp_path: Path) -> None:
    with pytest.raises(InsufficientDiskSpaceError):
        check_disk_space(tmp_path, required_bytes=10**18)


def test_state_machine_transitions_and_terminal_cancelled() -> None:
    assert DownloadStateMachine.can_transition(DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING)
    assert DownloadStateMachine.can_transition(DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED)
    assert DownloadStateMachine.can_transition(DownloadStatus.PAUSED, DownloadStatus.DOWNLOADING)
    assert DownloadStateMachine.can_transition(
        DownloadStatus.DOWNLOADING, DownloadStatus.WAITING_FOR_NETWORK
    )
    assert DownloadStateMachine.can_transition(DownloadStatus.FAILED, DownloadStatus.QUEUED)

    # Cancelled is strictly terminal
    for target in DownloadStatus:
        if target != DownloadStatus.CANCELLED:
            assert not DownloadStateMachine.can_transition(DownloadStatus.CANCELLED, target)
            with pytest.raises(InvalidStateTransitionError):
                DownloadStateMachine.assert_transition(DownloadStatus.CANCELLED, target)


def test_settings_validation_and_persistence(
    settings_repo: SettingsRepository, tmp_path: Path
) -> None:
    cfg = ConfigManager(settings_repo)
    assert cfg.settings.chunks_per_download == 4
    assert cfg.settings.max_concurrent_downloads == 2
    assert cfg.settings.clipboard_monitoring is False

    updated = cfg.settings.model_copy(
        update={
            "chunks_per_download": 8,
            "default_download_dir": str(tmp_path / "DL"),
            "default_audio_bitrate": "320",
        }
    )
    cfg.update(updated)

    reloaded = ConfigManager(settings_repo)
    assert reloaded.settings.chunks_per_download == 8
    assert reloaded.settings.default_audio_bitrate == "320"

    with pytest.raises(ValueError):
        AppSettings(chunks_per_download=3)


def test_database_task_and_chunk_persistence(
    download_repo: DownloadRepository, tmp_path: Path
) -> None:
    task = DownloadTask(
        url="https://example.com/archive.zip",
        extractor="direct_http",
        content_type=ContentType.ARCHIVE,
        title="archive",
        platform="example.com",
        destination_dir=str(tmp_path),
        temp_dir=str(tmp_path / "tmp"),
        filename="archive.zip",
        queue_order=download_repo.next_queue_order(),
    )
    download_repo.add_task(task)
    download_repo.save_chunks(
        task.id,
        [
            ChunkRecord(
                task_id=task.id,
                chunk_index=0,
                start_byte=0,
                end_byte=99,
                downloaded_bytes=50,
                part_path=str(tmp_path / "chunk_0.part"),
                status="downloading",
            )
        ],
    )

    fetched = download_repo.get_task(task.id)
    assert fetched is not None
    assert fetched.filename == "archive.zip"
    chunks = download_repo.get_chunks(task.id)
    assert len(chunks) == 1
    assert chunks[0].downloaded_bytes == 50

    download_repo.update_chunk_progress(task.id, 0, 100, "completed")
    assert download_repo.get_chunks(task.id)[0].is_complete

    download_repo.delete_task(task.id)
    assert download_repo.get_task(task.id) is None
    assert download_repo.get_chunks(task.id) == []


def test_log_redaction() -> None:
    raw = (
        "GET https://user:secretpass@proxy.local:8080/path"
        "?token=abc123&ok=1 Authorization: Bearer xyz999"
    )
    redacted = redact_sensitive_text(raw)
    assert "secretpass" not in redacted
    assert "abc123" not in redacted
    assert "xyz999" not in redacted


def test_async_runtime_executes_coroutines() -> None:
    runtime = AsyncRuntime()
    runtime.start()
    try:
        async def add(a: int, b: int) -> int:
            return a + b

        result = runtime.submit(add(2, 3)).result(timeout=3.0)
        assert result == 5
    finally:
        runtime.stop()


def test_windows_no_window_subprocess_flags() -> None:
    kwargs = windows_no_window_kwargs()
    if is_windows():
        assert "creationflags" in kwargs
        assert kwargs["creationflags"] != 0
        patch_yt_dlp_windows_popen()
        import yt_dlp.utils._utils as ydl_internal

        assert getattr(ydl_internal.Popen, "_ud_no_window_patched", False) is True
    else:
        assert kwargs == {}

