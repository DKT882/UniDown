"""Direct HTTP/HTTPS file extractor and metadata prober."""

import asyncio
import mimetypes
import re
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

from universal_downloader.core.constants import ContentType
from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    ContentUnavailableError,
    NetworkDisconnectedError,
    RateLimitedError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.models.playlist import AnalysisResult
from universal_downloader.utils.file_utils import classify_extension, sanitize_filename
from universal_downloader.utils.validators import extract_domain, validate_redirect_url

_DIRECT_EXTENSIONS = frozenset(
    {
        ".pdf",
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".exe",
        ".msi",
        ".dmg",
        ".pkg",
        ".deb",
        ".rpm",
        ".AppImage",
        ".iso",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".csv",
        ".txt",
        ".epub",
        ".mp4",
        ".webm",
        ".mkv",
        ".mov",
        ".avi",
        ".mp3",
        ".m4a",
        ".aac",
        ".wav",
        ".flac",
        ".ogg",
        ".opus",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
        ".bmp",
        ".svg",
        ".apk",
        ".bin",
        ".json",
        ".xml",
    }
)

_FILENAME_STAR_RE = re.compile(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')?([^;\s]+)")


def parse_content_disposition_filename(header_value: str | None) -> str | None:
    """Safely extract filename from a Content-Disposition header."""
    if not header_value:
        return None
    star_match = _FILENAME_STAR_RE.search(header_value)
    if star_match:
        return sanitize_filename(unquote(star_match.group(1)), strip_directory=True)
    msg = Message()
    msg["content-disposition"] = header_value
    filename = msg.get_filename()
    if filename:
        return sanitize_filename(filename, strip_directory=True)
    return None


def looks_like_direct_file_url(url: str) -> bool:
    """Return True when the URL path ends with a known direct downloadable file extension."""
    path = urlparse(url).path
    suffix = Path(unquote(path)).suffix.lower()
    return suffix in _DIRECT_EXTENSIONS


class DirectHttpExtractor(BaseExtractor):
    """Fallback and fast-path extractor for direct HTTP/HTTPS file downloads."""

    name = "direct_http"
    priority = 900

    def can_handle(self, url: str) -> bool:
        return url.startswith(("http://", "https://"))

    async def analyze(
        self,
        url: str,
        *,
        cancel_event: asyncio.Event | None = None,
        proxy_url: str = "",
        timeout: float = 20.0,
    ) -> AnalysisResult:
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")

        client_kwargs: dict[str, object] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(timeout),
            "verify": True,
            "headers": {"User-Agent": "UniversalDownloader/1.0"},
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
                response = await self._probe_headers(client, url, cancel_event)
        except AnalysisCancelledError:
            raise
        except httpx.TimeoutException as exc:
            raise NetworkDisconnectedError(
                "Connection timed out while contacting the server.",
                details=str(exc),
            ) from exc
        except httpx.ConnectError as exc:
            raise NetworkDisconnectedError(
                "Unable to reach the server. Check your internet connection.",
                details=str(exc),
            ) from exc
        except httpx.HTTPError as exc:
            raise ContentUnavailableError(
                "Could not inspect the requested URL.",
                details=str(exc),
            ) from exc

        final_url = str(response.url)
        if not validate_redirect_url(final_url):
            raise RestrictedContentError("Blocked unsafe redirect target.")

        status = response.status_code
        if status == 429:
            retry_after = response.headers.get("Retry-After")
            delay = float(retry_after) if retry_after and retry_after.isdigit() else None
            raise RateLimitedError(retry_after=delay)
        if status in (401, 403):
            raise RestrictedContentError(
                "Access to this resource is restricted or requires authorization."
            )
        if status >= 400:
            raise ContentUnavailableError(
                f"The server returned HTTP {status} for this URL.",
                details=f"HTTP {status} from {final_url}",
            )

        content_type_header = response.headers.get("Content-Type", "")
        mime_type = content_type_header.split(";")[0].strip().lower()
        disposition = response.headers.get("Content-Disposition", "")

        # Reject bare HTML webpages that are not attachments and have no file extension
        if (
            mime_type in {"text/html", "application/xhtml+xml"}
            and "attachment" not in disposition.lower()
        ):
            raise UnsupportedURLError(
                "This webpage is not supported or does not point to a direct downloadable file.",
                details=f"MIME type {mime_type} with no attachment disposition",
            )

        filename = parse_content_disposition_filename(disposition)
        if not filename:
            raw_path_name = unquote(Path(urlparse(final_url).path).name)
            filename = sanitize_filename(raw_path_name, fallback="download", strip_directory=True)

        ext = Path(filename).suffix.lstrip(".").lower()
        if not ext and mime_type:
            guessed = mimetypes.guess_extension(mime_type) or ""
            ext = guessed.lstrip(".").lower()
            if ext and not filename.endswith(f".{ext}"):
                filename = f"{filename}.{ext}"

        content_length = self._parse_content_length(response.headers)
        accept_ranges = response.headers.get("Accept-Ranges", "").lower() == "bytes"
        if response.status_code == 206 and "content-range" in response.headers:
            accept_ranges = True

        etag = response.headers.get("ETag")
        last_modified = response.headers.get("Last-Modified")

        content_type = classify_extension(ext) if ext else ContentType.DIRECT_FILE
        title = Path(filename).stem or filename
        domain = extract_domain(final_url)

        fmt = FormatOption(
            format_id="direct",
            ext=ext or "bin",
            quality_label="Original file",
            filesize_bytes=content_length,
            filesize_is_estimate=False,
            has_video=content_type == ContentType.SINGLE_VIDEO,
            has_audio=content_type == ContentType.SINGLE_AUDIO,
            protocol="https" if final_url.startswith("https://") else "http",
            media_url=final_url,
        )

        metadata = MediaMetadata(
            url=url,
            extractor=self.name,
            platform=domain or "Direct HTTP",
            content_type=content_type,
            title=title,
            original_ext=ext or None,
            formats=[fmt],
            supports_range=accept_ranges,
            etag=etag,
            last_modified=last_modified,
            content_length=content_length,
            direct_url=final_url,
            filename_hint=filename,
        )
        return AnalysisResult(
            url=url,
            extractor=self.name,
            is_collection=False,
            media=metadata,
        )

    async def _probe_headers(
        self,
        client: httpx.AsyncClient,
        url: str,
        cancel_event: asyncio.Event | None,
    ) -> httpx.Response:
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")
        head_resp = await client.head(url)
        if head_resp.status_code in (405, 501, 403):
            if cancel_event and cancel_event.is_set():
                raise AnalysisCancelledError("URL analysis was cancelled.")
            async with client.stream(
                "GET", url, headers={"Range": "bytes=0-0"}
            ) as stream_resp:
                return stream_resp
        return head_resp

    @staticmethod
    def _parse_content_length(headers: httpx.Headers) -> int | None:
        content_range = headers.get("Content-Range")
        if content_range and "/" in content_range:
            total_part = content_range.rsplit("/", 1)[-1].strip()
            if total_part.isdigit():
                return int(total_part)
        raw_len = headers.get("Content-Length")
        if raw_len and raw_len.isdigit():
            return int(raw_len)
        return None
