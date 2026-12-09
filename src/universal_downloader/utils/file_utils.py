"""Cross-platform filename sanitization, path traversal guard, and disk space helpers."""

import re
import shutil
from pathlib import Path

from universal_downloader.core.constants import (
    ARCHIVE_EXTENSIONS,
    AUDIO_EXTENSIONS,
    CATEGORY_FOLDERS,
    DOCUMENT_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ContentType,
    DuplicatePolicy,
)
from universal_downloader.core.exceptions import InsufficientDiskSpaceError, UnsafePathError

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")


def sanitize_filename(
    name: str,
    *,
    fallback: str = "download",
    max_length: int = 180,
    strip_directory: bool = False,
) -> str:
    """Sanitize a filename so it is safe on Windows, macOS, and Linux."""
    if not name or not name.strip():
        return fallback

    base = name.replace("\\", "/").split("/")[-1] if strip_directory else name
    cleaned = _ILLEGAL_CHARS_RE.sub("_", base)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")

    if not cleaned or cleaned in {".", ".."}:
        return fallback

    stem, _dot, ext = cleaned.partition(".") if "." in cleaned else (cleaned, "", "")
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"

    # Truncate preserving extension
    if ext:
        ext_part = f".{ext[:16]}"
        max_stem = max(16, max_length - len(ext_part))
        cleaned = f"{stem[:max_stem].rstrip(' .')}{ext_part}"
    else:
        cleaned = stem[:max_length].rstrip(" .")

    return cleaned or fallback


def ensure_within_directory(base_dir: Path, target_path: Path) -> Path:
    """Verify target_path resolves strictly inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_target = target_path.resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise UnsafePathError(
            "Blocked unsafe destination path outside the download folder.",
            details=f"{resolved_target} is outside {resolved_base}",
        ) from exc
    return resolved_target


def resolve_category_dir(
    base_dir: Path,
    content_type: ContentType,
    *,
    auto_categorize: bool = True,
    playlist_title: str | None = None,
    create_playlist_folders: bool = True,
) -> Path:
    """Determine the safe destination directory for a download."""
    base = base_dir.expanduser().resolve()
    target = base

    if playlist_title and create_playlist_folders:
        playlist_folder = sanitize_filename(playlist_title, fallback="Playlist", max_length=80)
        if auto_categorize:
            target = base / CATEGORY_FOLDERS["playlist"] / playlist_folder
        else:
            target = base / playlist_folder
    elif auto_categorize:
        folder = CATEGORY_FOLDERS.get(content_type.value, "Others")
        target = base / folder

    ensure_within_directory(base, target)
    target.mkdir(parents=True, exist_ok=True)
    return target


def classify_extension(ext: str) -> ContentType:
    """Classify a file extension into a ContentType."""
    normalized = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    if normalized in VIDEO_EXTENSIONS:
        return ContentType.SINGLE_VIDEO
    if normalized in AUDIO_EXTENSIONS:
        return ContentType.SINGLE_AUDIO
    if normalized == ".gif":
        return ContentType.GIF
    if normalized in IMAGE_EXTENSIONS:
        return ContentType.SINGLE_IMAGE
    if normalized in DOCUMENT_EXTENSIONS:
        return ContentType.DOCUMENT
    if normalized in ARCHIVE_EXTENSIONS:
        return ContentType.ARCHIVE
    return ContentType.DIRECT_FILE


def resolve_duplicate_path(
    dest_dir: Path,
    filename: str,
    policy: DuplicatePolicy = DuplicatePolicy.RENAME,
) -> tuple[Path, bool]:
    """Return (resolved_path, should_skip) honoring duplicate policy without overwriting."""
    safe_name = sanitize_filename(filename)
    candidate = ensure_within_directory(dest_dir, dest_dir / safe_name)

    if not candidate.exists():
        return candidate, False

    if policy == DuplicatePolicy.SKIP:
        return candidate, True

    if policy == DuplicatePolicy.RENAME:
        stem = candidate.stem
        suffix = candidate.suffix
        counter = 1
        while counter < 10_000:
            next_candidate = ensure_within_directory(
                dest_dir, dest_dir / f"{stem} ({counter}){suffix}"
            )
            if not next_candidate.exists():
                return next_candidate, False
            counter += 1
        raise UnsafePathError("Too many duplicate files in destination directory.")

    # DuplicatePolicy.ASK: UI prompts user before enqueueing or chooses rename fallback here
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while True:
        next_candidate = ensure_within_directory(
            dest_dir, dest_dir / f"{stem} ({counter}){suffix}"
        )
        if not next_candidate.exists():
            return next_candidate, False
        counter += 1


def check_disk_space(
    target_dir: Path, required_bytes: int | None, margin_bytes: int = 10_485_760
) -> None:
    """Verify sufficient free disk space before starting a download."""
    if required_bytes is None or required_bytes <= 0:
        return

    probe_dir = target_dir
    while not probe_dir.exists() and probe_dir != probe_dir.parent:
        probe_dir = probe_dir.parent

    usage = shutil.disk_usage(probe_dir)
    needed = required_bytes + margin_bytes
    if usage.free < needed:
        free_mb = usage.free / (1024 * 1024)
        need_mb = needed / (1024 * 1024)
        raise InsufficientDiskSpaceError(
            f"Insufficient disk space: {free_mb:.1f} MB free, need at least {need_mb:.1f} MB.",
            details=f"free={usage.free}, required={needed}, dir={probe_dir}",
        )


def format_bytes(num_bytes: int | float | None) -> str:
    """Format bytes into human-readable size string."""
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} PB"


def format_duration(seconds: float | int | None) -> str:
    """Format seconds into HH:MM:SS or MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"

