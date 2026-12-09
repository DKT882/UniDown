# Universal Media & File Downloader — Architecture Specification

## 1. Requirement Analysis

### 1.1 Functional Scope
The Universal Media & File Downloader is a cross-platform desktop application (Windows 10/11, Linux, macOS) that accepts URLs from media platforms (YouTube, Shorts, Music, Playlists, Instagram, Facebook, X/Twitter, LinkedIn, Snapchat, Pinterest, Reddit, TikTok, Vimeo, Dailymotion, SoundCloud, Twitch, Scribd where authorized, and other yt-dlp/gallery-dl supported sites) as well as direct HTTP/HTTPS files (documents, PDFs, archives, executables, images, audio, video).

Core functional pillars:
1. **Automatic URL Analysis**: Detect platform, content type (single video/audio/image, gallery, playlist, direct file, stream, or restricted/unsupported), and extract real metadata without fabricating formats or upscaling quality.
2. **Format & Quality Selection**: Dynamic video containers (MP4, WEBM, MKV, MOV, AVI) & resolutions (144p–8K + Best), audio formats (MP3, M4A, AAC, WAV, FLAC, OGG, OPUS) & bitrates (64–320 kbps + Best, distinguishing source vs. transcoded), image formats (JPG, JPEG, PNG, WEBP, GIF, BMP), subtitles, thumbnails, and raw direct files.
3. **Playlist & Gallery Support**: Paginated/virtualized selection list, global defaults with per-item overrides, resilient partial failure handling, and fallback quality resolution without silent upscaling.
4. **High-Performance Download Engine**: Asynchronous engine independent of the GUI. Defaults to 2 concurrent download tasks and 4 simultaneous byte-range chunks (for HTTP Range servers) or 4 concurrent fragments (for HLS/DASH via yt-dlp), configurable to 1/2/4/8/16 chunks and graceful single-stream fallback.
5. **Reliability & Recovery**: Explicit 12-state machine, SQLite persistence with atomic transactions, network interruption detection (`WAITING_FOR_NETWORK`) with exponential backoff + jitter, ETag/Last-Modified/Content-Range validation, expired URL re-extraction, pause/resume, clean task-scoped cancellation, and crash/restart recovery.
6. **Media Processing**: FFmpeg/FFprobe integration for stream merging (lossless copy preferred), format conversion, subtitle embedding, and graceful handling when FFmpeg is absent.
7. **User Interface**: PySide6 desktop GUI with light/dark/system themes, minimal main screen with dynamic Paste/Search button, non-blocking analysis, content preview, playlist/gallery selector, dedicated Download Manager with filters/search/actions, and Settings screen.

### 1.2 Non-Functional Scope
- **Zero Cloud/Account Dependency**: Fully local execution.
- **Security**: Strict HTTP/HTTPS validation, redirect & TLS verification, sanitized filenames, path traversal prevention, `shell=False` subprocess execution, untrusted metadata handling, redacted logs, no plaintext credential storage.
- **Performance**: Streaming I/O, bounded RAM, background asyncio runtime separate from the Qt GUI thread, lazy/virtualized playlist rendering.

---

## 2. Layered System Architecture

```text
┌──────────────────────────────────────────────────────────────────────┐
│                       Presentation Layer (PySide6)                    │
│  MainWindow ─► HomeScreen / PreviewScreen / PlaylistScreen /          │
│                DownloadManagerScreen / SettingsScreen                 │
│  Controllers (UI State) ◄─── Qt Signals (Thread-Safe Event Bridge)    │
└───────────────────────────────▲──────────────────────────────────────┘
                                │ AsyncCommands / Qt Signals
┌───────────────────────────────┴──────────────────────────────────────┐
│                    Application Services Layer                         │
│  AnalysisService │ DownloadService │ ConversionService               │
│  NetworkService  │ CleanupService  │ NotificationService             │
└──────┬───────────────────┬──────────────────┬────────────────────────┘
       │                   │                  │
┌──────▼──────┐   ┌────────▼────────┐  ┌──────▼────────────────────────┐
│ Extractors  │   │ Download Engine │  │ Persistence & Core            │
│ Registry    │   │ QueueManager    │  │ SQLite (WAL) Repositories     │
│ - yt-dlp    │   │ HttpDownloader  │  │ StateMachine (12 states)      │
│ - gallery-dl│   │ MediaDownloader │  │ Config / Constants / Events   │
│ - DirectHTTP│   │ ChunkManager    │  │ Logging (Rotating + Redacted) │
│             │   │ Retry/ResumeMgr │  │ Security & Path Validators    │
└─────────────┘   └─────────────────┘  └───────────────────────────────┘
```

### 2.1 Threading & Event Bridge
- **GUI Thread (PySide6)**: Renders UI, processes user input, runs lightweight animations/progress bar updates throttled to ~10 Hz (every 100 ms) per active task.
- **Async Runtime Thread (`AsyncRuntime`)**: Runs a dedicated `asyncio` event loop in a background thread. All HTTPX requests, chunk downloads, SQLite persistence, retry timers, and subprocess process supervision execute here.
- **Worker ThreadPool**: Synchronous library calls (`yt_dlp.YoutubeDL.extract_info`, `gallery_dl`, `Pillow` image conversion) are dispatched via `asyncio.to_thread` / bounded `ThreadPoolExecutor` with cancellation hooks.
- **Event Bus**: Core `EventBus` emits typed domain events (`DownloadProgressEvent`, `StateChangedEvent`, `AnalysisCompletedEvent`, `NetworkStatusEvent`). The UI bridge subscribes and relays events to `QObject` signals (`Signal`) across threads safely.

---

## 3. Component Interfaces

### 3.1 Extractor Interface (`extractors/base.py`)
```python
class BaseExtractor(ABC):
    name: str
    priority: int

    @abstractmethod
    def can_handle(self, url: str) -> bool: ...

    @abstractmethod
    async def analyze(
        self, url: str, cancel_event: asyncio.Event | None = None
    ) -> AnalysisResult: ...
```
- **ExtractorRegistry**: Evaluates extractors in order (`yt_dlp`, `gallery_dl`, `direct_http`).
  - `YtDlpExtractor`: Handles video/audio platforms, HLS/DASH streams, and playlists. Returns real `FormatOption` entries, thumbnails, subtitles, and `PlaylistInfo`.
  - `GalleryDlExtractor`: Handles image galleries, multi-image posts (Instagram/Pinterest/Reddit/Twitter/etc.), and single-image extractors.
  - `DirectHttpExtractor`: Fallback via HTTP `HEAD` (with safe `GET` range probe fallback if `HEAD` returns 405/403) inspecting `Content-Type`, `Content-Length`, `Content-Disposition`, `Accept-Ranges`, `ETag`, and `Last-Modified`.

### 3.2 Downloader Interface (`downloaders/base.py`)
```python
class BaseDownloader(ABC):
    @abstractmethod
    async def download(
        self,
        task: DownloadTask,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> DownloadResult: ...
```
- **HttpDownloader**: Uses `ChunkManager` for multi-connection byte-range downloads (default 4 chunks, configurable 1/2/4/8/16) when `Accept-Ranges: bytes` and `Content-Length` are valid, or single-stream fallback otherwise.
- **MediaDownloader**: Wraps `yt-dlp` download execution with `concurrent_fragment_downloads=chunks`, custom `progress_hooks`, abort hook via `cancel_event`/`pause_event`, and `gallery-dl` item downloading for galleries.

---

## 4. Download State Machine

Explicit states in `models/download.py` and `core/state_machine.py`:

```text
QUEUED ──► ANALYZING ──► DOWNLOADING ──► MERGING ──► CONVERTING ──► VERIFYING ──► COMPLETED
  │           │              │  ▲           │            │             │
  │           │              ▼  │           │            │             │
  │           │           PAUSED            │            │             │
  │           │              │              │            │             │
  │           │              ▼              │            │             │
  │           │      WAITING_FOR_NETWORK    │            │             │
  │           │              │              │            │             │
  │           │              ▼              │            │             │
  │           └─────────► RETRYING ─────────┴────────────┴─────────────┘
  │                          │
  ├──────────────────────────┴─────────────────────────────────────────► CANCELLED (terminal)
  └────────────────────────────────────────────────────────────────────► FAILED (retryable -> QUEUED)
```

Rules:
- `CANCELLED` is strictly terminal: transitions out of `CANCELLED` are rejected to guarantee cancelled tasks never auto-restart.
- `FAILED` can only transition to `QUEUED` via explicit user retry (`retry()`).
- All state transitions acquire a per-task `asyncio.Lock` and persist atomically to SQLite before emitting UI events.

---

## 5. Database Schema (SQLite + WAL)

Schema versioned via `schema_migrations`:

1. `download_tasks`
   - `id TEXT PRIMARY KEY` (UUID4)
   - `url TEXT NOT NULL`
   - `extractor TEXT NOT NULL`
   - `content_type TEXT NOT NULL`
   - `title TEXT NOT NULL`
   - `platform TEXT NOT NULL`
   - `thumbnail_url TEXT`
   - `selected_format TEXT`
   - `selected_quality TEXT`
   - `options_json TEXT NOT NULL` (subtitles, audio_only, embedded_subs, container, etc.)
   - `destination_dir TEXT NOT NULL`
   - `destination_path TEXT`
   - `temp_dir TEXT NOT NULL`
   - `filename TEXT NOT NULL`
   - `status TEXT NOT NULL` (enum of 12 states)
   - `total_bytes INTEGER` (nullable if unknown)
   - `downloaded_bytes INTEGER NOT NULL DEFAULT 0`
   - `progress_percent REAL NOT NULL DEFAULT 0.0`
   - `speed_bps REAL NOT NULL DEFAULT 0.0`
   - `eta_seconds INTEGER`
   - `active_connections INTEGER NOT NULL DEFAULT 0`
   - `supports_resume INTEGER NOT NULL DEFAULT 0`
   - `etag TEXT`
   - `last_modified TEXT`
   - `resolved_media_url TEXT`
   - `media_url_expires_at TEXT`
   - `playlist_id TEXT`
   - `playlist_index INTEGER`
   - `queue_order INTEGER NOT NULL`
   - `retry_count INTEGER NOT NULL DEFAULT 0`
   - `error_code TEXT`
   - `error_message TEXT`
   - `error_details TEXT`
   - `created_at TEXT NOT NULL`
   - `updated_at TEXT NOT NULL`
   - `completed_at TEXT`

2. `download_chunks`
   - `task_id TEXT NOT NULL REFERENCES download_tasks(id) ON DELETE CASCADE`
   - `chunk_index INTEGER NOT NULL`
   - `start_byte INTEGER NOT NULL`
   - `end_byte INTEGER NOT NULL`
   - `downloaded_bytes INTEGER NOT NULL DEFAULT 0`
   - `part_path TEXT NOT NULL`
   - `status TEXT NOT NULL` (`pending`, `downloading`, `completed`, `failed`)
   - `PRIMARY KEY (task_id, chunk_index)`

3. `app_settings`
   - `key TEXT PRIMARY KEY`
   - `value_json TEXT NOT NULL`
   - `updated_at TEXT NOT NULL`

4. `schema_migrations`
   - `version INTEGER PRIMARY KEY`
   - `applied_at TEXT NOT NULL`

---

## 6. Download Engine & Recovery Design

### 6.1 Multi-Connection HTTP Chunking
1. Probe URL (`HEAD` + fallback `GET Range: bytes=0-0` when needed). Validate scheme (`http`/`https`), redirects, and TLS.
2. Check disk space against `Content-Length` (+ safety margin) before starting.
3. If `Accept-Ranges == "bytes"` and `Content-Length >= MIN_MULTIPART_SIZE` (e.g., 512 KiB) and configured `chunks > 1`:
   - Split `[0, total_bytes - 1]` into `N` non-overlapping ranges (`N in {1,2,4,8,16}`, default `4`).
   - Save chunk metadata in `download_chunks`.
   - Download chunks concurrently with `httpx.AsyncClient` streaming (`aiter_bytes(65536)`), writing directly to `<temp_dir>/chunk_<index>.part`.
   - Periodically flush chunk `downloaded_bytes` to SQLite (e.g. every 256 KiB or on pause/error).
4. Merge parts sequentially into `<temp_dir>/output.tmp`, verify byte count (`actual_size == total_bytes`), and atomically move/rename (with duplicate policy handling) into final destination directory.
5. If Range is unsupported or size is unknown: fall back to single-connection stream, notify user via task status note (`"Single-connection download (server does not support resume/ranges)"`).

### 6.2 Network Interruption & Expired URL Recovery
- Network/transient errors (`httpx.ConnectError`, `httpx.ReadTimeout`, `httpx.RemoteProtocolError`, DNS failure, HTTP 429/5xx, `yt-dlp` network error):
  - Transition to `WAITING_FOR_NETWORK` (on connectivity loss) or `RETRYING` (on transient server error / rate limit).
  - Preserve `.part` files and SQLite chunk progress.
  - Probe connectivity periodically (DNS/HTTP probe to target or reliable endpoint check) with exponential backoff + jitter (`min(base * 2^attempt + jitter, max_delay)`).
  - On reconnect: validate `ETag` / `Last-Modified` / `Content-Range`. If mismatched, restart cleanly with warning; if URL expired (403/410 from CDN), re-run extractor on `original_url`, confirm compatible stream/size, and resume remaining bytes.

---

## 7. UI Navigation Flow

```text
┌─────────────────────────────────────────────────────────────────┐
│ Top Navigation Bar:  [ Home ]   [ Downloads (badge) ]  [⚙ Settings] │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│   HomeScreen (Empty input -> "Paste from Clipboard")            │
│       │ (Input has text -> "Search" / Enter)                    │
│       ▼                                                         │
│   Analyzing Overlay / State (Spinner + Status + Cancel Button)  │
│       │                                                         │
│       ├──► Single Item ──► ContentPreviewScreen                 │
│       │                     (Thumb, Meta, Format/Quality,       │
│       │                      Extras, Folder, Download)          │
│       │                                                         │
│       └──► Playlist / Gallery ──► PlaylistScreen                │
│                                    (Global options, Virtual/    │
│                                     Lazy list, Per-item         │
│                                     override, Download Selected)│
│                                                                 │
│   DownloadManagerScreen (Filters, Search, Sort, Batch Actions,  │
│                          Real-time Task Cards + Diagnostics)    │
│   SettingsScreen (General, Downloads, Advanced + Diagnostics)   │
└─────────────────────────────────────────────────────────────────┘
```

