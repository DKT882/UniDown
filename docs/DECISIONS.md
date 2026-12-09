# Architectural Decisions Log

## ADR-001: Dedicated Asyncio Thread + Qt Signals over `qasync`
- **Status**: Accepted
- **Context**: PySide6 6.12 uses the native Qt event loop. Mixing `qasync` with modal dialogs (`QFileDialog`, `QMessageBox`) or heavy subprocess management on Windows can cause re-entrancy deadlocks.
- **Decision**: Run `asyncio` inside a dedicated `AsyncRuntime` background daemon thread. Expose thread-safe submission (`submit(coro)`) and emit domain events over Qt `Signal`s to UI controllers.
- **Consequences**: Clean separation between core engine and PySide6; core engine is 100% testable with `pytest-asyncio` without requiring a Qt event loop.

## ADR-002: SQLite in WAL Mode with Repository Layer
- **Status**: Accepted
- **Context**: Concurrent download chunks and UI queries read/write task state simultaneously.
- **Decision**: Use SQLite with `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `busy_timeout=5000`, and an async-safe lock around write transactions.
- **Consequences**: Prevents `database is locked` errors and guarantees atomic state + chunk persistence across crashes.

## ADR-003: Pillow for Image Conversion, FFmpeg for Audio/Video
- **Status**: Accepted
- **Context**: Users need image conversion (JPG, JPEG, PNG, WEBP, GIF, BMP) alongside video/audio merging and transcoding.
- **Decision**: Use `Pillow` for still image format conversion (zero external binary dependency, instant execution) and `FFmpeg`/`FFprobe` for video/audio/animated GIF/subtitle processing.
- **Consequences**: Image conversion works even if FFmpeg is missing; FFmpeg remains focused on A/V streams.

## ADR-004: Strict Explicit State Machine
- **Status**: Accepted
- **Context**: Pause, resume, cancel, retry, and network outage handlers can race if state is mutated ad-hoc.
- **Decision**: Centralize all task status transitions in `DownloadStateMachine` protected by per-task `asyncio.Lock`. `CANCELLED` is terminal and forbids automatic restarts.
- **Consequences**: Predictable behavior and testable transition invariants.

## ADR-005: HTTPX for Direct Downloads & Probes
- **Status**: Accepted
- **Context**: Need modern async HTTP/1.1 & HTTP/2 streaming, strict TLS, timeout controls, and Range support.
- **Decision**: Use `httpx.AsyncClient` with `verify=True` (default), explicit redirect validation, and streaming `aiter_bytes`.
- **Consequences**: Bounded memory consumption and clean cancellation support.

