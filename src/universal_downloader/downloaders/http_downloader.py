"""Asynchronous multi-connection HTTP/HTTPS downloader with Range and fallback support."""

import asyncio
import time
from pathlib import Path

import httpx

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import (
    ALLOWED_CHUNK_COUNTS,
    MIN_MULTIPART_SIZE_BYTES,
    PROGRESS_FLUSH_INTERVAL_BYTES,
    STREAM_CHUNK_SIZE_BYTES,
)
from universal_downloader.core.exceptions import (
    ContentUnavailableError,
    DownloadCancelledError,
    DownloadPausedError,
    ExpiredMediaURLError,
    NetworkDisconnectedError,
    RateLimitedError,
    RestrictedContentError,
)
from universal_downloader.database.repositories import DownloadRepository
from universal_downloader.downloaders.base import (
    BaseDownloader,
    DownloadResult,
    ProgressCallback,
    ProgressSnapshot,
)
from universal_downloader.downloaders.chunk_manager import ChunkManager
from universal_downloader.models.download import ChunkRecord, DownloadTask
from universal_downloader.utils.file_utils import check_disk_space, sanitize_filename
from universal_downloader.utils.logging import get_logger
from universal_downloader.utils.validators import validate_redirect_url

logger = get_logger("downloaders.http")


class _TokenBucketLimiter:
    """Async byte-rate limiter shared across concurrent chunks of a task."""

    def __init__(self, bytes_per_second: float) -> None:
        self._rate = bytes_per_second
        self._tokens = bytes_per_second
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, num_bytes: int) -> None:
        if self._rate <= 0:
            return
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self._last
                self._last = now
                self._tokens = min(self._rate, self._tokens + elapsed * self._rate)
                if self._tokens >= num_bytes:
                    self._tokens -= num_bytes
                    return
                wait_for = (num_bytes - self._tokens) / self._rate
            await asyncio.sleep(min(wait_for, 0.25))


class HttpDownloader(BaseDownloader):
    """Downloads direct HTTP/HTTPS files using multi-chunk Range or single-stream fallback."""

    def __init__(
        self,
        repo: DownloadRepository,
        config: ConfigManager,
        *,
        min_multipart_bytes: int = MIN_MULTIPART_SIZE_BYTES,
    ) -> None:
        self._repo = repo
        self._config = config
        self._min_multipart_bytes = min_multipart_bytes

    async def download(
        self,
        task: DownloadTask,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> DownloadResult:
        self._check_control_flags(cancel_event, pause_event)

        settings = self._config.settings
        target_url = task.resolved_media_url or task.url
        temp_dir = Path(task.temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=True)
        dest_dir = Path(task.destination_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)

        client_kwargs: dict[str, object] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(settings.connection_timeout, read=60.0),
            "verify": True,
            "headers": {"User-Agent": "UniversalDownloader/1.0"},
        }
        if settings.proxy_url:
            client_kwargs["proxy"] = settings.proxy_url

        async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
            probe = await self._probe(client, target_url, task, cancel_event, pause_event)
            total_bytes = probe["total_bytes"]
            supports_range = probe["supports_range"]
            etag = probe["etag"]
            last_modified = probe["last_modified"]
            final_url = probe["final_url"]

            if not validate_redirect_url(final_url):
                raise RestrictedContentError("Blocked unsafe redirect target.")

            # Validate resume compatibility if metadata changed on server
            metadata_changed = False
            if (
                task.total_bytes is not None
                and total_bytes is not None
                and task.total_bytes != total_bytes
            ):
                metadata_changed = True
            if task.etag and etag and task.etag != etag:
                metadata_changed = True
            if task.last_modified and last_modified and task.last_modified != last_modified:
                metadata_changed = True

            if metadata_changed:
                logger.warning(
                    "Remote metadata changed for task %s; clearing stale partial data.", task.id
                )
                self._clear_temp_parts(temp_dir)
                self._repo.delete_chunks(task.id)
                task.downloaded_bytes = 0
                task.status_note = "Remote file changed; restarting download."

            task.total_bytes = total_bytes
            task.supports_resume = supports_range
            task.etag = etag
            task.last_modified = last_modified
            self._repo.update_task(task)

            check_disk_space(dest_dir, total_bytes)
            check_disk_space(temp_dir, total_bytes)

            requested_chunks = task.options.max_chunks or settings.chunks_per_download
            if requested_chunks not in ALLOWED_CHUNK_COUNTS:
                requested_chunks = settings.chunks_per_download

            limiter = (
                _TokenBucketLimiter(settings.speed_limit_kbps * 1024.0)
                if settings.speed_limit_kbps > 0
                else None
            )

            output_file = temp_dir / sanitize_filename(task.filename, strip_directory=True)

            if (
                supports_range
                and total_bytes is not None
                and total_bytes >= self._min_multipart_bytes
                and requested_chunks > 1
            ):
                await self._download_multipart(
                    client=client,
                    url=final_url,
                    task=task,
                    total_bytes=total_bytes,
                    num_chunks=requested_chunks,
                    temp_dir=temp_dir,
                    output_file=output_file,
                    limiter=limiter,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                )
            else:
                note = (
                    "Single-connection download (server does not support Range/resume)"
                    if not supports_range
                    else (
                        "Single-connection download (unknown total file size)"
                        if total_bytes is None
                        else None
                    )
                )
                task.status_note = note
                await self._download_single(
                    client=client,
                    url=final_url,
                    task=task,
                    total_bytes=total_bytes,
                    supports_range=supports_range,
                    temp_dir=temp_dir,
                    output_file=output_file,
                    limiter=limiter,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                )

        return DownloadResult(
            primary_file=output_file,
            total_bytes=output_file.stat().st_size,
            auxiliary_files=[],
        )

    async def _probe(
        self,
        client: httpx.AsyncClient,
        url: str,
        task: DownloadTask,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> dict[str, object]:
        self._check_control_flags(cancel_event, pause_event)
        try:
            resp = await client.head(url)
            if resp.status_code in (405, 501, 403):
                async with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as get_resp:
                    self._check_http_status(get_resp, task)
                    return self._extract_probe_dict(get_resp)
            self._check_http_status(resp, task)
            return self._extract_probe_dict(resp)
        except (
            DownloadCancelledError,
            DownloadPausedError,
            RateLimitedError,
            ExpiredMediaURLError,
            RestrictedContentError,
            ContentUnavailableError,
        ):
            raise
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
            raise NetworkDisconnectedError(
                "Connection lost while probing file metadata.",
                details=str(exc),
            ) from exc
        except httpx.HTTPError as exc:
            raise NetworkDisconnectedError(
                "Network error while probing file metadata.",
                details=str(exc),
            ) from exc

    @staticmethod
    def _extract_probe_dict(resp: httpx.Response) -> dict[str, object]:
        headers = resp.headers
        total_bytes: int | None = None
        content_range = headers.get("Content-Range")
        if content_range and "/" in content_range:
            tail = content_range.rsplit("/", 1)[-1].strip()
            if tail.isdigit():
                total_bytes = int(tail)
        if total_bytes is None:
            cl = headers.get("Content-Length")
            if cl and cl.isdigit():
                total_bytes = int(cl)

        supports_range = headers.get("Accept-Ranges", "").lower() == "bytes" or (
            resp.status_code == 206 and bool(content_range)
        )
        return {
            "total_bytes": total_bytes,
            "supports_range": supports_range,
            "etag": headers.get("ETag"),
            "last_modified": headers.get("Last-Modified"),
            "final_url": str(resp.url),
        }

    @staticmethod
    def _check_http_status(resp: httpx.Response, task: DownloadTask) -> None:
        code = resp.status_code
        if code == 429:
            ra = resp.headers.get("Retry-After")
            delay = float(ra) if ra and ra.isdigit() else None
            raise RateLimitedError(retry_after=delay, details=f"HTTP 429 on {resp.url}")
        if code in (401, 403, 410):
            if task.extractor != "direct_http" or task.resolved_media_url:
                raise ExpiredMediaURLError(
                    "The media download URL expired and needs to be refreshed.",
                    details=f"HTTP {code} on {resp.url}",
                )
            raise RestrictedContentError(
                f"Access denied by server (HTTP {code}).",
                details=f"HTTP {code} on {resp.url}",
            )
        if code >= 500:
            raise NetworkDisconnectedError(
                f"Server temporarily unavailable (HTTP {code}).",
                details=f"HTTP {code} on {resp.url}",
            )
        if code >= 400:
            raise ContentUnavailableError(
                f"Server returned HTTP {code} for this file.",
                details=f"HTTP {code} on {resp.url}",
            )

    async def _download_multipart(
        self,
        *,
        client: httpx.AsyncClient,
        url: str,
        task: DownloadTask,
        total_bytes: int,
        num_chunks: int,
        temp_dir: Path,
        output_file: Path,
        limiter: _TokenBucketLimiter | None,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> None:
        existing = self._repo.get_chunks(task.id)
        chunks, is_compatible = ChunkManager.validate_existing_chunks(existing, total_bytes)
        if not is_compatible:
            self._clear_temp_parts(temp_dir)
            chunks = ChunkManager.plan_chunks(task.id, total_bytes, num_chunks, temp_dir)
            self._repo.save_chunks(task.id, chunks)
        else:
            self._repo.save_chunks(task.id, chunks)

        chunk_bytes = {c.chunk_index: c.downloaded_bytes for c in chunks}
        active_set: set[int] = set()
        start_time = time.monotonic()
        initial_downloaded = sum(chunk_bytes.values())

        def emit_progress(force_note: str | None = None) -> None:
            total_dl = sum(chunk_bytes.values())
            elapsed = max(0.001, time.monotonic() - start_time)
            session_bytes = max(0, total_dl - initial_downloaded)
            speed = session_bytes / elapsed
            remaining = max(0, total_bytes - total_dl)
            eta = int(remaining / speed) if speed > 1.0 else None
            progress_cb(
                ProgressSnapshot(
                    downloaded_bytes=total_dl,
                    total_bytes=total_bytes,
                    speed_bps=speed,
                    eta_seconds=eta,
                    active_connections=len(active_set),
                    status_note=force_note or task.status_note,
                )
            )

        emit_progress()

        async def run_chunk(chunk: ChunkRecord) -> None:
            if chunk.is_complete:
                return
            part_path = Path(chunk.part_path)
            part_path.parent.mkdir(parents=True, exist_ok=True)
            already = (
                min(part_path.stat().st_size, chunk.total_bytes) if part_path.exists() else 0
            )

            if already >= chunk.total_bytes:
                chunk_bytes[chunk.chunk_index] = chunk.total_bytes
                self._repo.update_chunk_progress(
                    task.id, chunk.chunk_index, chunk.total_bytes, "completed"
                )
                return

            range_start = chunk.start_byte + already
            range_end = chunk.end_byte
            headers = {"Range": f"bytes={range_start}-{range_end}"}
            active_set.add(chunk.chunk_index)
            bytes_since_flush = 0
            written = already

            try:
                async with client.stream("GET", url, headers=headers) as resp:
                    self._check_http_status(resp, task)
                    if resp.status_code != 206:
                        raise NetworkDisconnectedError(
                            "Server did not honor byte-range request during chunk download.",
                            details=f"Expected 206, got {resp.status_code}",
                        )
                    mode = "ab" if already > 0 else "wb"
                    with part_path.open(mode) as fh:
                        async for piece in resp.aiter_bytes(STREAM_CHUNK_SIZE_BYTES):
                            self._check_control_flags(cancel_event, pause_event)
                            if limiter is not None:
                                await limiter.acquire(len(piece))
                            remaining_allowed = chunk.total_bytes - written
                            if len(piece) > remaining_allowed:
                                piece = piece[:remaining_allowed]
                            if not piece:
                                break
                            fh.write(piece)
                            written += len(piece)
                            bytes_since_flush += len(piece)
                            chunk_bytes[chunk.chunk_index] = written
                            emit_progress()
                            if bytes_since_flush >= PROGRESS_FLUSH_INTERVAL_BYTES:
                                fh.flush()
                                self._repo.update_chunk_progress(
                                    task.id, chunk.chunk_index, written, "downloading"
                                )
                                bytes_since_flush = 0
                            if written >= chunk.total_bytes:
                                break

                if written < chunk.total_bytes:
                    raise NetworkDisconnectedError(
                        "Connection closed prematurely before chunk completed.",
                        details=f"Chunk {chunk.chunk_index}: {written}/{chunk.total_bytes}",
                    )
                self._repo.update_chunk_progress(task.id, chunk.chunk_index, written, "completed")
            except (DownloadCancelledError, DownloadPausedError):
                self._repo.update_chunk_progress(task.id, chunk.chunk_index, written, "pending")
                raise
            except (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.RemoteProtocolError,
                httpx.ReadError,
            ) as exc:
                self._repo.update_chunk_progress(task.id, chunk.chunk_index, written, "pending")
                raise NetworkDisconnectedError(
                    "Connection interrupted during download.", details=str(exc)
                ) from exc
            finally:
                active_set.discard(chunk.chunk_index)

        await asyncio.gather(*(run_chunk(c) for c in chunks))
        emit_progress()

        # Merge chunks sequentially in a worker thread
        updated_chunks = self._repo.get_chunks(task.id)
        await asyncio.to_thread(
            ChunkManager.merge_chunks, updated_chunks, output_file, total_bytes
        )

    async def _download_single(
        self,
        *,
        client: httpx.AsyncClient,
        url: str,
        task: DownloadTask,
        total_bytes: int | None,
        supports_range: bool,
        temp_dir: Path,
        output_file: Path,
        limiter: _TokenBucketLimiter | None,
        progress_cb: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> None:
        part_path = temp_dir / "single.part"
        offset = 0
        headers: dict[str, str] = {}
        if supports_range and part_path.exists():
            offset = part_path.stat().st_size
            if total_bytes is not None and offset > total_bytes:
                part_path.unlink(missing_ok=True)
                offset = 0
            elif offset > 0 and (total_bytes is None or offset < total_bytes):
                headers["Range"] = f"bytes={offset}-"

        if total_bytes is not None and offset == total_bytes and part_path.exists():
            part_path.replace(output_file)
            return

        written = offset
        start_time = time.monotonic()

        try:
            async with client.stream("GET", url, headers=headers) as resp:
                self._check_http_status(resp, task)
                if offset > 0 and resp.status_code == 200:
                    # Server ignored Range header; restart from 0 cleanly
                    offset = 0
                    written = 0
                mode = "ab" if offset > 0 and resp.status_code == 206 else "wb"
                with part_path.open(mode) as fh:
                    async for piece in resp.aiter_bytes(STREAM_CHUNK_SIZE_BYTES):
                        self._check_control_flags(cancel_event, pause_event)
                        if limiter is not None:
                            await limiter.acquire(len(piece))
                        fh.write(piece)
                        written += len(piece)
                        elapsed = max(0.001, time.monotonic() - start_time)
                        speed = (written - offset) / elapsed
                        eta = (
                            int((total_bytes - written) / speed)
                            if total_bytes and speed > 1.0
                            else None
                        )
                        progress_cb(
                            ProgressSnapshot(
                                downloaded_bytes=written,
                                total_bytes=total_bytes,
                                speed_bps=speed,
                                eta_seconds=eta,
                                active_connections=1,
                                status_note=task.status_note,
                            )
                        )
        except (DownloadCancelledError, DownloadPausedError):
            raise
        except (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
            httpx.ReadError,
        ) as exc:
            raise NetworkDisconnectedError(
                "Connection interrupted while downloading.", details=str(exc)
            ) from exc

        if total_bytes is not None and written != total_bytes:
            raise NetworkDisconnectedError(
                "Download ended before the expected file size was received.",
                details=f"received={written}, expected={total_bytes}",
            )

        if output_file.exists():
            output_file.unlink()
        part_path.replace(output_file)

    @staticmethod
    def _clear_temp_parts(temp_dir: Path) -> None:
        for part in temp_dir.glob("*.part"):
            part.unlink(missing_ok=True)

    @staticmethod
    def _check_control_flags(cancel_event: asyncio.Event, pause_event: asyncio.Event) -> None:
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")
        if pause_event.is_set():
            raise DownloadPausedError("Download paused by user.")
