"""Cross-platform OS paths, binary discovery, and shell-free folder helpers."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from universal_downloader.core.constants import APP_IDENTIFIER


def windows_no_window_kwargs() -> dict[str, Any]:
    """Return subprocess kwargs that suppress console window creation on Windows."""
    if sys.platform.startswith("win"):
        creation_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return {"creationflags": creation_flag}
    return {}


def patch_yt_dlp_windows_popen() -> None:
    """Ensure yt-dlp subprocess calls on Windows never flash a visible CMD window."""
    if not sys.platform.startswith("win"):
        return
    try:
        import yt_dlp.utils as ydl_utils
        import yt_dlp.utils._utils as ydl_internal
    except ImportError:
        return

    popen_cls = getattr(ydl_internal, "Popen", None)
    if popen_cls is None or getattr(popen_cls, "_ud_no_window_patched", False):
        return

    orig_init = popen_cls.__init__
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    def _patched_init(self: Any, args: Any, *remaining: Any, **kwargs: Any) -> None:
        flags = int(kwargs.get("creationflags", 0) or 0)
        kwargs["creationflags"] = flags | create_no_window
        orig_init(self, args, *remaining, **kwargs)

    popen_cls.__init__ = _patched_init
    popen_cls._ud_no_window_patched = True
    if hasattr(ydl_utils, "Popen") and ydl_utils.Popen is not popen_cls:
        ydl_utils.Popen.__init__ = _patched_init
        ydl_utils.Popen._ud_no_window_patched = True


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def get_app_data_dir() -> Path:
    """Return the cross-platform application data directory."""
    if is_windows():
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "UniversalDownloader"
    if is_macos():
        return Path.home() / "Library" / "Application Support" / "UniversalDownloader"
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / APP_IDENTIFIER


def get_logs_dir() -> Path:
    return get_app_data_dir() / "logs"


def get_default_download_dir() -> Path:
    """Return ~/Downloads/UniversalDownloader cross-platform."""
    return Path.home() / "Downloads" / "UniversalDownloader"


def get_default_temp_dir() -> Path:
    return get_app_data_dir() / "temp"


def get_database_path() -> Path:
    return get_app_data_dir() / "downloader.db"


def find_executable(name: str, configured_path: str = "") -> Path | None:
    """Locate an executable safely by explicit config or PATH."""
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if candidate.is_file():
            return candidate
        # Allow configuring a directory containing the binary
        exe_name = f"{name}.exe" if is_windows() and not name.endswith(".exe") else name
        nested = candidate / exe_name
        if nested.is_file():
            return nested

    found = shutil.which(name)
    return Path(found) if found else None


def open_path_in_os(target: Path) -> bool:
    """Open a file or folder in the OS default viewer without shell=True."""
    resolved = target.resolve()
    if not resolved.exists():
        return False
    try:
        if is_windows():
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        elif is_macos():
            subprocess.Popen(["open", str(resolved)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(resolved)], shell=False)
        return True
    except OSError:
        return False


def reveal_in_folder(target: Path) -> bool:
    """Open the containing folder (and highlight file where supported)."""
    resolved = target.resolve()
    folder = resolved if resolved.is_dir() else resolved.parent
    if not folder.exists():
        return False
    try:
        if is_windows() and resolved.is_file():
            subprocess.Popen(["explorer", "/select,", str(resolved)], shell=False)
            return True
        return open_path_in_os(folder)
    except OSError:
        return False

