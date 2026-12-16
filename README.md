# Universal Media & File Downloader (UniDown)

A cross-platform desktop & Android application for analyzing, selecting, and reliably downloading videos, audio, images, carousels, galleries, playlists, PDFs, and direct files.

## Download for Users (No Setup Required)

Download the ready-to-use installers from the [**Latest GitHub Release**](https://github.com/DKT882/UniDown/releases/latest):
- **Windows**: Download `UniDown-Windows-x64.exe` (single-file app) or `UniDown-Windows-x64-Portable.zip` and double-click to run.
- **Android**: Download `UniDown-Android.apk` and install it on your phone (tap **Scan app** or **Install without scanning** if Google Play Protect prompts for a first-time sideloaded APK). Use the Android **Share** icon in YouTube, Instagram, Chrome, etc. to send links directly to **Universal Downloader**.

---

## Screenshots

### Desktop (Windows / Linux / macOS)

| Home (Dark Frosted Fog) | Video & Format Preview |
| :---: | :---: |
| ![Desktop Home](docs/screenshots/desktop/01_home_dark_glass.png) | ![Desktop Preview](docs/screenshots/desktop/02_preview_video_formats.png) |

| Carousel & Playlist Thumbnails | Download Manager |
| :---: | :---: |
| ![Desktop Playlist](docs/screenshots/desktop/03_playlist_carousel_thumbnails.png) | ![Desktop Downloads](docs/screenshots/desktop/04_downloads_manager.png) |

| Compact Settings (Dark Fog Glass) | Settings (Light Glass) |
| :---: | :---: |
| ![Desktop Settings Dark](docs/screenshots/desktop/05_settings_dark_glass_compact.png) | ![Desktop Settings Light](docs/screenshots/desktop/06_settings_light_glass.png) |

### Android Mobile App

| Home (Dark Fog) | Carousel Thumbnails | Video Formats |
| :---: | :---: | :---: |
| ![Android Home](docs/screenshots/android/01_home_dark_glass.png) | ![Android Carousel](docs/screenshots/android/02_carousel_thumbnails.png) | ![Android Preview](docs/screenshots/android/03_video_formats_preview.png) |

| Downloads Manager | Settings (Dark Fog) | Settings (Light Glass) |
| :---: | :---: | :---: |
| ![Android Downloads](docs/screenshots/android/04_downloads_list.png) | ![Android Settings Dark](docs/screenshots/android/05_settings_dark_glass.png) | ![Android Settings Light](docs/screenshots/android/06_settings_light_glass.png) |

---

## Key Features

- **Minimal Landing Experience**: Centered URL input with a dynamic `"Paste from Clipboard"` / `"Search"` button, URL validation, and non-blocking asynchronous analysis.
- **Extensible Extraction**: Supports `yt-dlp` platforms, `gallery-dl` image galleries, and a fast `direct_http` extractor for PDFs, archives, documents, and binary files.
- **Dynamic Format & Quality Options**: Displays only real formats and options relevant to the detected content type, never upscaling or fabricating unavailable qualities.
- **Playlists & Galleries**: Virtualized list supporting large collections, global defaults, per-item quality/format overrides, and resilient handling of unavailable items.
- **Multi-Connection Download Engine**: Uses 4 concurrent byte-range chunks (configurable 1–16) or 4 concurrent HLS/DASH fragments by default, with automatic single-connection fallback when servers do not support `Range`.
- **Network & Crash Recovery**: SQLite WAL persistence preserves chunk progress across network dropouts (`WAITING_FOR_NETWORK` with auto-reconnect), pause/resume, and application restarts, plus expired URL re-extraction.
- **FFmpeg & Pillow Processing**: Lossless stream merging (`-c copy` preferred), A/V format conversion, subtitle embedding, and still image conversion, with graceful handling when FFmpeg is absent.

---

## Installation & Development Setup

### Prerequisites
- Python **3.12** or newer (`3.12.10` verified)
- **FFmpeg & FFprobe** (optional for direct file downloads; required for merging separate A/V streams and transcoding)

### FFmpeg Setup
- **Windows**: `winget install Gyan.FFmpeg` (or download static builds and configure the path in **Settings -> Advanced**)
- **Ubuntu / Debian**: `sudo apt update && sudo apt install -y ffmpeg`
- **Fedora**: `sudo dnf install -y ffmpeg`
- **macOS**: `brew install ffmpeg`

### Automated Setup Scripts
- **Windows (PowerShell)**:
  ```powershell
  .\scripts\setup_dev.ps1
  ```
- **Linux / macOS**:
  ```bash
  chmod +x scripts/setup_dev.sh
  ./scripts/setup_dev.sh
  ```

### Manual Virtual Environment Setup
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### Launching the Application (No Console Window on Windows)
- **Standalone EXE**: `.\dist\UniversalDownloader\UniversalDownloader.exe`
- **Virtual Env GUI Launcher**: `.\.venv\Scripts\universal-downloader.exe` (or double-click `scripts\launch_windows.vbs`)
- **CLI Module**: `.\.venv\Scripts\pythonw.exe -m universal_downloader`

---

## Android Mobile App & Share Sheet APK

The `mobile/` directory contains a Flutter + Chaquopy (embedded Python 3.12 with `yt-dlp` and `gallery-dl`) Android application supporting:
- **Android Share Sheet (`ACTION_SEND`)**: Tap the **Share** icon in YouTube, Chrome, Instagram, TikTok, Reddit, or any app and choose **Universal Downloader** to analyze and download the link automatically.
- **Multi-Connection HTTP Engine**: 4-chunk parallel downloads with pause/resume/cancel and MediaStore saving to `Downloads/UniversalDownloader/`.

### Building the Android APK
```powershell
.\scripts\build_android_apk.ps1
```
Output APK: `mobile/build/app/outputs/flutter-apk/app-release.apk`
Install onto a connected phone via ADB:
```powershell
adb install -r mobile\build\app\outputs\flutter-apk\app-release.apk
```

---

## Running Tests & Linting

```powershell
ruff check src tests
pytest tests -v
```

---

## Packaging Standalone Builds (PyInstaller)

### Windows Executable
```powershell
.\scripts\build_windows.ps1
```
Output: `dist/UniversalDownloader/UniversalDownloader.exe`

### Linux Standalone Build
```bash
chmod +x scripts/build_linux.sh
./scripts/build_linux.sh
```
Output: `dist/UniversalDownloader/UniversalDownloader`

*(Note: Packaging scripts do not require users to install Python on target machines. FFmpeg can be placed on the system `PATH` or configured in **Settings -> Advanced**.)*

---

## Documentation
- [Architecture Specification](docs/ARCHITECTURE.md)
- [Implementation Plan](docs/IMPLEMENTATION_PLAN.md)
- [Architectural Decisions](docs/DECISIONS.md)
- [Test Report](docs/TEST_REPORT.md)
- [Known Limitations](docs/KNOWN_LIMITATIONS.md)
- [Progress Tracker](docs/PROGRESS.md)
