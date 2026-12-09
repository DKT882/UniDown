# Implementation Plan & Roadmap

## 1. Dependency Compatibility Analysis (Verified for Python 3.12.10)

| Package | Version Pin | Purpose | Compatibility Notes |
|---|---|---|---|
| Python | `>=3.12,<3.14` | Runtime | Verified `3.12.10` locally |
| `PySide6` | `>=6.8,<6.13` (6.12.1) | Native Qt6 GUI | Official wheels for Win/Linux/macOS; PyInstaller hook built-in |
| `yt-dlp` | `>=2025.12` (2026.12.6) | Media/playlist extraction & HLS/DASH download | Pure Python + optional external binaries |
| `gallery-dl` | `>=1.28` (1.32.22) | Image & gallery extraction | Pure Python, uses requests |
| `httpx` | `>=0.27,<0.30` (0.29.0) | Async HTTP/1.1 & HTTP/2 client | Async streaming + TLS via certifi/ssl |
| `pydantic` | `>=2.10,<3.0` (2.14.4) | Strict data & settings validation | Fast v2 core |
| `Pillow` | `>=11.0` (13.0.0) | Lightweight image conversion & thumbnails | Avoids launching FFmpeg for simple image conversions |
| `pytest` | `>=8.3` (9.2.0) | Test runner | Dev dependency |
| `pytest-asyncio` | `>=0.24` (1.5.0) | Async unit/integration tests | Dev dependency |
| `pytest-qt` | `>=4.4` (4.5.0) | PySide6 UI & responsiveness tests | Dev dependency |
| `ruff` | `>=0.8` (0.17.6) | Linter & formatter | Dev dependency |
| `pyinstaller` | `>=6.10` (6.22.3) | Standalone executable packaging | Dev dependency |

System dependencies:
- **FFmpeg & FFprobe** (detected `8.1.1` on PATH): Used via `asyncio.create_subprocess_exec` (`shell=False`) for stream merging, transcoding, and metadata probing. Gracefully optional: direct downloads and single-file streams work even if FFmpeg is unavailable, with clear warnings when merging/conversion is requested.

---

## 2. Development Roadmap

### Phase 0 — Planning and Architecture (Current)
- Workspace inspection, dependency verification, architecture, DB schema, state machine, risks, and acceptance criteria.

### Phase 1 — Project Foundation
- Create `pyproject.toml`, `.gitignore`, `LICENSE`, `README.md`, virtual environment `.venv` (Python 3.12).
- Implement `core/` (`constants.py`, `exceptions.py`, `config.py`, `events.py`, `state_machine.py`).
- Implement `utils/` (`logging.py` with sensitive data redaction, `validators.py`, `file_utils.py`, `platform_utils.py`).
- Implement `models/` (`settings.py`, `media.py`, `playlist.py`, `download.py`).
- Implement `database/` (`connection.py` with WAL + atomic ops, `migrations/`, `repositories.py`).
- Create minimal launchable PySide6 `MainWindow` shell and theme foundations.
- Verify with unit tests & Ruff.

### Phase 2 — Content Extraction
- Implement `BaseExtractor`, `ExtractorRegistry`, `DirectHttpExtractor`, `YtDlpExtractor`, `GalleryDlExtractor`.
- Implement `AnalysisService` with cancellation, duplicate request prevention, metadata normalization, and strict non-fabrication of formats.
- Unit & integration tests against local mock/HTTP server and mocked extractor payloads.

### Phase 3 — Core Download Engine
- Implement `ChunkManager`, `HttpDownloader` (4-chunk parallel + single-connection fallback), `MediaDownloader` (yt-dlp 4-fragment + gallery-dl items).
- Implement `QueueManager` (max 2 concurrent active tasks, reordering, batch ops), `DownloadService`, and file verification.
- Integration tests with controlled local HTTP test server (`Range`, no-Range, concurrent downloads, duplicate files, disk space).

### Phase 4 — Download Reliability
- Implement `RetryManager` (exponential backoff + jitter), `ResumeManager` (ETag/Last-Modified/Content-Range validation, expired URL re-extraction), `NetworkService`, and `CleanupService`.
- Implement application restart recovery (restore queue, paused, interrupted tasks from SQLite).
- Integration tests for pause/resume, network drop/reconnect, server failure, crash/restart recovery, cancel cleanup, and corrupted chunks.

### Phase 5 — Complete User Interface
- Implement `MainWindow` with top navigation, theme manager (Light/Dark/System).
- Implement `HomeScreen` (minimal layout, dynamic "Paste from Clipboard" / "Search" button, non-blocking clipboard error).
- Implement analysis loading state with cancel.
- Implement `ContentPreviewScreen` (dynamic controls per content type, format/quality selectors, extras, destination chooser).
- Implement `PlaylistScreen` (lazy/virtualized item list, global & per-item overrides, fallback handling).
- Implement `DownloadManagerScreen` (filters, search, sort, real-time cards, diagnostics drawer, actions).
- Implement `SettingsScreen` (General, Downloads, Advanced, Diagnostics, system tray).
- Test UI responsiveness and flows with `pytest-qt`.

### Phase 6 — Media Processing
- Implement `ConversionService` wrapping FFmpeg & FFprobe (`shell=False`, progress parsing, cancellation termination).
- Implement video/audio lossless merging (`-c copy` when compatible), video/audio conversion, subtitle embedding/downloading, thumbnail downloading, and Pillow image conversion.
- Test merging, conversion, cancellation during conversion, and missing-FFmpeg behavior.

### Phase 7 — Testing and Optimization
- Execute full 22+ scenario automated test suite.
- Perform memory/CPU profiling, security audit, Ruff lint/format clean pass.
- Update `docs/TEST_REPORT.md`.

### Phase 8 — Packaging and Documentation
- Create PyInstaller spec & build scripts for Windows and Linux.
- Build and smoke-test Windows standalone executable.
- Finalize `README.md`, installation/FFmpeg docs, and `docs/KNOWN_LIMITATIONS.md`.

---

## 3. Technical Risks & Mitigation Strategies

| Risk | Impact | Mitigation |
|---|---|---|
| Qt / asyncio event loop deadlock during modal dialogs | GUI freeze | Run `asyncio` in a dedicated background thread; bridge via Qt signals. |
| Large playlist memory/UI lag (1,000+ items) | High RAM / slow UI | Use `QListView` with virtualized `QAbstractListModel` + lazy thumbnail fetching. |
| Subprocess zombie processes on cancel (FFmpeg/yt-dlp) | File locks on Windows | Track subprocess PIDs, terminate gracefully then kill process tree, close handles before deleting temp dir. |
| Partial chunk corruption on resume after server file change | Corrupt output file | Validate `ETag`, `Last-Modified`, and `Content-Range` before resuming; verify merged byte size. |
| Expired CDN URLs during pause/network outage | Resume failure | Store original URL + extractor; re-extract on 403/410 and verify content compatibility before resuming. |
| Rate limiting / IP blocks from aggressive chunking | HTTP 429 / failed tasks | Respect `Retry-After`, fall back to fewer connections, configurable concurrency, exponential backoff + jitter. |
| Missing FFmpeg on user machine | Merge/convert fails | Probe FFmpeg at startup & in diagnostics; allow single-file/direct downloads and show clear install guidance. |
| Path traversal or illegal filenames across OSes | Security / write error | Sanitize filenames strictly, resolve paths via `Path.resolve()`, enforce containment inside target dir. |

---

## 4. Final Acceptance Criteria
- Application starts cleanly in PySide6 with minimal Home screen and Light/Dark/System themes.
- Dynamic "Paste from Clipboard" / "Search" button works and validates URLs without background clipboard polling.
- Asynchronous URL analysis extracts real metadata without freezing GUI or inventing unavailable formats.
- 4-chunk parallel HTTP download works against Range servers and falls back cleanly on non-Range servers.
- Download queue enforces max concurrent tasks (default 2), supports pause/resume/cancel/retry/reorder.
- Network disconnection transitions to `WAITING_FOR_NETWORK`, preserves chunks in SQLite, and auto-resumes on reconnection.
- App restart restores queued/paused/interrupted downloads cleanly.
- Cancellation terminates active tasks/subprocesses and deletes only task-specific temporary files.
- FFmpeg merges streams and converts formats; missing FFmpeg is handled gracefully.
- All automated tests (22+ required scenarios) and `ruff check` pass.
- PyInstaller packaging builds and runs on Windows (and spec/scripts provided for Linux).

