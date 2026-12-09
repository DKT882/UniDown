"""Controlled local async HTTP/1.1 test server for reliable integration tests."""

import asyncio
import contextlib
import hashlib
from dataclasses import dataclass, field


@dataclass
class ServerRoute:
    """Configurable virtual file or endpoint on the local test HTTP server."""

    content: bytes
    content_type: str = "application/octet-stream"
    supports_range: bool = True
    etag: str | None = None
    last_modified: str = "Wed, 21 Oct 2025 07:28:00 GMT"
    content_disposition: str | None = None
    reject_head: bool = False
    drop_after_bytes: int | None = None
    drop_count: int = 0
    fail_status_sequence: list[int] = field(default_factory=list)
    rate_limit_retry_after: int | None = None
    delay_per_chunk_s: float = 0.0
    requests_seen: int = 0

    def __post_init__(self) -> None:
        if self.etag is None:
            digest = hashlib.sha256(self.content).hexdigest()[:16]
            self.etag = f'"{digest}"'


class LocalTestHttpServer:
    """Async HTTP/1.1 server supporting Range, throttling, interruptions, and failures."""

    def __init__(self) -> None:
        self.routes: dict[str, ServerRoute] = {}
        self.redirects: dict[str, str] = {}
        self.offline: bool = False
        self._server: asyncio.AbstractServer | None = None
        self.port: int = 0

    def add_route(self, path: str, route: ServerRoute) -> str:
        if not path.startswith("/"):
            path = f"/{path}"
        self.routes[path] = route
        return self.url_for(path)

    def url_for(self, path: str) -> str:
        if not path.startswith("/"):
            path = f"/{path}"
        return f"http://127.0.0.1:{self.port}{path}"

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = sock.getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            if self.offline:
                writer.close()
                return

            request_line_raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not request_line_raw:
                return
            request_line = request_line_raw.decode("latin-1").strip()
            parts = request_line.split()
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]

            headers: dict[str, str] = {}
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if line in (b"\r\n", b"\n", b""):
                    break
                decoded = line.decode("latin-1").strip()
                if ":" in decoded:
                    k, v = decoded.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if target in self.redirects:
                loc = self.redirects[target]
                resp = (
                    "HTTP/1.1 302 Found\r\n"
                    f"Location: {loc}\r\n"
                    "Content-Length: 0\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("latin-1")
                writer.write(resp)
                await writer.drain()
                return

            route = self.routes.get(target)
            if route is None:
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\n"
                    b"Connection: close\r\n\r\nNot Found"
                )
                await writer.drain()
                return

            route.requests_seen += 1

            if route.fail_status_sequence:
                status = route.fail_status_sequence.pop(0)
                extra = ""
                if status == 429 and route.rate_limit_retry_after is not None:
                    extra = f"Retry-After: {route.rate_limit_retry_after}\r\n"
                writer.write(
                    (
                        f"HTTP/1.1 {status} Error\r\n"
                        f"{extra}"
                        "Content-Length: 0\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("latin-1")
                )
                await writer.drain()
                return

            if method == "HEAD" and route.reject_head:
                writer.write(
                    b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n"
                    b"Connection: close\r\n\r\n"
                )
                await writer.drain()
                return

            total = len(route.content)
            range_header = headers.get("range")
            status_line = "HTTP/1.1 200 OK"
            start = 0
            end = total - 1
            extra_headers = []

            if route.supports_range and range_header and range_header.startswith("bytes="):
                spec = range_header.removeprefix("bytes=").split(",")[0].strip()
                start_s, _, end_s = spec.partition("-")
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else total - 1
                end = min(end, total - 1)
                if start >= total or start > end:
                    writer.write(
                        f"HTTP/1.1 416 Range Not Satisfiable\r\n"
                        f"Content-Range: bytes */{total}\r\n"
                        "Content-Length: 0\r\nConnection: close\r\n\r\n".encode("latin-1")
                    )
                    await writer.drain()
                    return
                status_line = "HTTP/1.1 206 Partial Content"
                extra_headers.append(f"Content-Range: bytes {start}-{end}/{total}")

            payload = route.content[start : end + 1] if total > 0 else b""
            resp_headers = [
                status_line,
                f"Content-Type: {route.content_type}",
                f"Content-Length: {len(payload)}",
                f"ETag: {route.etag}",
                f"Last-Modified: {route.last_modified}",
                "Connection: close",
            ]
            if route.supports_range:
                resp_headers.append("Accept-Ranges: bytes")
            if route.content_disposition:
                resp_headers.append(f"Content-Disposition: {route.content_disposition}")
            resp_headers.extend(extra_headers)

            header_bytes = ("\r\n".join(resp_headers) + "\r\n\r\n").encode("latin-1")
            writer.write(header_bytes)
            await writer.drain()

            if method == "HEAD":
                return

            sent = 0
            chunk_sz = 16 * 1024
            should_drop = route.drop_after_bytes is not None and route.drop_count > 0
            if should_drop:
                route.drop_count -= 1

            while sent < len(payload):
                piece = payload[sent : sent + chunk_sz]
                if should_drop and route.drop_after_bytes is not None:
                    remaining_before_drop = route.drop_after_bytes - sent
                    if remaining_before_drop <= 0:
                        writer.close()
                        return
                    if len(piece) > remaining_before_drop:
                        writer.write(piece[:remaining_before_drop])
                        await writer.drain()
                        writer.close()
                        return
                writer.write(piece)
                await writer.drain()
                sent += len(piece)
                if route.delay_per_chunk_s > 0:
                    await asyncio.sleep(route.delay_per_chunk_s)
        except Exception:
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()
