"""Universal webpage extractor for public HTML5 media, PDFs, documents, and archives."""

import asyncio
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx
import yt_dlp

from universal_downloader.core.constants import (
    ARCHIVE_EXTENSIONS,
    AUDIO_EXTENSIONS,
    DOCUMENT_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ContentType,
)
from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    ContentUnavailableError,
    NetworkDisconnectedError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.extractors.base import BaseExtractor
from universal_downloader.extractors.direct_extractor import DirectHttpExtractor
from universal_downloader.extractors.instagram_utils import (
    InstagramExtractedPost,
    clean_instagram_url,
    extract_instagram_slug,
    extract_media_from_instagram_html,
    is_instagram_url,
)
from universal_downloader.models.media import FormatOption, MediaMetadata
from universal_downloader.models.playlist import AnalysisResult, PlaylistInfo, PlaylistItem
from universal_downloader.utils.file_utils import classify_extension, sanitize_filename
from universal_downloader.utils.validators import extract_domain, is_valid_http_url

_DOWNLOADABLE_EXTENSIONS = (
    DOCUMENT_EXTENSIONS
    | ARCHIVE_EXTENSIONS
    | VIDEO_EXTENSIONS
    | AUDIO_EXTENSIONS
    | frozenset({".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".apk", ".iso", ".appimage"})
)
_MAX_HTML_BYTES = 2 * 1024 * 1024


class _LinkAndMediaHtmlParser(HTMLParser):
    """Lightweight HTML parser extracting meta tags, media elements, embeds, and file links."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.in_title = False
        self.in_script_ld = False
        self.title_parts: list[str] = []
        self.ld_parts: list[str] = []
        self.meta_tags: dict[str, list[str]] = {}
        self.pdf_candidates: list[tuple[str, str]] = []
        self.media_candidates: list[tuple[str, str]] = []
        self.file_candidates: list[tuple[str, str]] = []
        self.image_candidates: list[tuple[str, str]] = []
        self._current_a_href: str | None = None
        self._current_a_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        t = tag.lower()

        if t == "title":
            self.in_title = True
        elif t == "script" and attr_map.get("type", "").lower() == "application/ld+json":
            self.in_script_ld = True
        elif t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content") or ""
            if key and content:
                self.meta_tags.setdefault(key, []).append(content)
                abs_u = urljoin(self.base_url, content)
                if key in {"citation_pdf_url"} and is_valid_http_url(abs_u):
                    self.pdf_candidates.append((abs_u, "PDF Document"))
                elif key in {
                    "og:video",
                    "og:video:url",
                    "og:video:secure_url",
                    "twitter:player:stream",
                } and is_valid_http_url(abs_u):
                    self.media_candidates.append((abs_u, "Embedded Video"))
                elif key in {"og:audio", "og:audio:url", "og:audio:secure_url"}:
                    abs_u = urljoin(self.base_url, content)
                    if is_valid_http_url(abs_u):
                        self.media_candidates.append((abs_u, "Embedded Audio"))
                elif key in {"og:image", "og:image:secure_url", "twitter:image"}:
                    abs_u = urljoin(self.base_url, content)
                    if is_valid_http_url(abs_u):
                        self.image_candidates.append((abs_u, "Preview Image"))
        elif t == "link":
            rel = attr_map.get("rel", "").lower()
            ltype = attr_map.get("type", "").lower()
            href = attr_map.get("href", "")
            if href and ("pdf" in ltype or href.lower().endswith(".pdf")) and "alternate" in rel:
                abs_u = urljoin(self.base_url, href)
                if is_valid_http_url(abs_u):
                    self.pdf_candidates.append((abs_u, "PDF Document"))
        elif t in {"source", "video", "audio"}:
            src = attr_map.get("src") or attr_map.get("data-src") or ""
            if src:
                abs_u = urljoin(self.base_url, src)
                if is_valid_http_url(abs_u):
                    self.media_candidates.append((abs_u, f"{t.title()} Stream"))
        elif t in {"embed", "iframe", "object"}:
            src = attr_map.get("src") or attr_map.get("data") or ""
            if src:
                abs_u = urljoin(self.base_url, src)
                path_ext = Path(unquote(urlparse(abs_u).path)).suffix.lower()
                if is_valid_http_url(abs_u) and path_ext == ".pdf":
                    self.pdf_candidates.append((abs_u, "Embedded PDF"))
        elif t == "a":
            href = attr_map.get("href") or ""
            if href:
                self._current_a_href = urljoin(self.base_url, href)
                self._current_a_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t == "script" and self.in_script_ld:
            self.in_script_ld = False
            raw_ld = "".join(self.ld_parts).strip()
            self.ld_parts.clear()
            self._parse_json_ld(raw_ld)
        elif t == "a" and self._current_a_href:
            href = self._current_a_href
            label = " ".join(self._current_a_text).strip()
            self._current_a_href = None
            self._current_a_text = []
            if is_valid_http_url(href):
                ext = Path(unquote(urlparse(href).path)).suffix.lower()
                if ext in _DOWNLOADABLE_EXTENSIONS:
                    name = label or unquote(Path(urlparse(href).path).name)
                    if ext == ".pdf":
                        self.pdf_candidates.append((href, name))
                    else:
                        self.file_candidates.append((href, name))

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        elif self.in_script_ld:
            self.ld_parts.append(data)
        elif self._current_a_href is not None:
            self._current_a_text.append(data)

    def _parse_json_ld(self, raw: str) -> None:
        if not raw:
            return
        try:
            payload = json.loads(raw)
        except Exception:
            return
        nodes = payload if isinstance(payload, list) else [payload]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            for key in ("contentUrl", "url", "associatedMedia"):
                val = node.get(key)
                if isinstance(val, str) and is_valid_http_url(val):
                    ext = Path(unquote(urlparse(val).path)).suffix.lower()
                    if ext in VIDEO_EXTENSIONS or ext in AUDIO_EXTENSIONS:
                        self.media_candidates.append((val, str(node.get("name") or "Media")))
                    elif ext == ".pdf":
                        self.pdf_candidates.append((val, str(node.get("name") or "Document")))


class WebPageExtractor(BaseExtractor):
    """Universal fallback extractor for HTML5 media, embedded PDFs, archives, and public pages."""

    name = "webpage"
    priority = 850

    def __init__(self) -> None:
        self._direct = DirectHttpExtractor()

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

        target_url = clean_instagram_url(url)

        # 1. Try yt-dlp generic extractor for HTML5 players, RSS, and embedded videos
        yt_res = await self._try_ytdlp_generic(target_url, cancel_event, proxy_url, timeout)
        if yt_res is not None:
            return yt_res

        # 2. Fetch and inspect public HTML for PDFs, documents, archives, and OpenGraph media
        html, final_url, status_code = await self._fetch_html(
            target_url, cancel_event, proxy_url, timeout
        )
        domain = extract_domain(final_url)

        if is_instagram_url(target_url) or "instagram.com" in domain:
            ig_res = await self._try_instagram_html_and_embed(
                url, html, final_url, cancel_event, proxy_url, timeout
            )
            if ig_res is not None:
                return ig_res

        if status_code in (401, 403):
            if "scribd.com" in domain:
                raise RestrictedContentError(
                    "Scribd restricts full PDF downloads for this document to authorized or "
                    "subscribed accounts. Open-access documents or direct PDF links can be "
                    "downloaded directly."
                )
            raise RestrictedContentError(
                "This page requires login or access authorization and cannot be downloaded."
            )
        if status_code >= 400:
            raise ContentUnavailableError(f"The server returned HTTP {status_code} for this URL.")

        parser = _LinkAndMediaHtmlParser(final_url)
        parser.feed(html)

        page_title = (
            (parser.meta_tags.get("og:title") or [None])[0]
            or "".join(parser.title_parts).strip()
            or domain
        )

        # Deduplicate discovered downloadable targets in priority order
        ordered_targets: list[tuple[str, str]] = []
        seen_urls: set[str] = set()
        for url_str, label in (
            parser.pdf_candidates + parser.media_candidates + parser.file_candidates
        ):
            if url_str not in seen_urls:
                seen_urls.add(url_str)
                ordered_targets.append((url_str, label))

        if not ordered_targets and parser.image_candidates:
            for url_str, label in parser.image_candidates:
                if url_str not in seen_urls:
                    seen_urls.add(url_str)
                    ordered_targets.append((url_str, label))

        if not ordered_targets:
            if "scribd.com" in domain:
                raise RestrictedContentError(
                    "Scribd does not expose a direct public PDF download for this page "
                    "(requires an authorized Scribd account/subscription)."
                )
            if "instagram.com" in domain:
                raise RestrictedContentError(
                    "Instagram restricted anonymous access or rate-limited this post. "
                    "Try again later, or import browser cookies.txt in Settings -> Advanced "
                    "for login-protected posts."
                )
            raise UnsupportedURLError(
                "No downloadable media, PDF, or file links were found on this webpage."
            )

        if len(ordered_targets) == 1:
            target_url, label = ordered_targets[0]
            try:
                direct_res = await self._direct.analyze(
                    target_url,
                    cancel_event=cancel_event,
                    proxy_url=proxy_url,
                    timeout=timeout,
                )
                if direct_res.media is not None:
                    if not direct_res.media.title or direct_res.media.title == "download":
                        direct_res.media.title = page_title
                    return direct_res
            except Exception:
                pass
            return self._single_fallback_result(
                url, final_url, target_url, label or page_title, domain
            )

        # Multiple discovered resources -> return selectable collection matching their real types
        items: list[PlaylistItem] = []
        has_non_image = False
        for idx, (t_url, label) in enumerate(ordered_targets[:100], start=1):
            ext = Path(unquote(urlparse(t_url).path)).suffix.lstrip(".").lower() or "bin"
            ctype = classify_extension(ext)
            if ctype not in {ContentType.SINGLE_IMAGE, ContentType.GIF}:
                has_non_image = True
            raw_name = label or Path(urlparse(t_url).path).name or f"Item {idx}"
            safe_title = sanitize_filename(raw_name)
            meta = MediaMetadata(
                url=t_url,
                extractor="direct_http",
                platform=domain,
                content_type=ctype,
                title=safe_title,
                original_ext=ext,
                formats=[
                    FormatOption(
                        format_id="direct",
                        ext=ext,
                        quality_label=f"Original ({ext.upper()})",
                        has_video=(ctype == ContentType.SINGLE_VIDEO),
                        has_audio=(ctype == ContentType.SINGLE_AUDIO),
                        media_url=t_url,
                    )
                ],
                direct_url=t_url,
                filename_hint=f"{Path(safe_title).stem}.{ext}",
            )
            thumb = (
                t_url if ctype in {ContentType.SINGLE_IMAGE, ContentType.GIF} else None
            )
            items.append(
                PlaylistItem(
                    index=idx,
                    url=t_url,
                    title=safe_title,
                    thumbnail_url=thumb,
                    is_available=True,
                    selected=True,
                    metadata=meta,
                )
            )

        col_type = ContentType.PLAYLIST if has_non_image else ContentType.GALLERY
        playlist = PlaylistInfo(
            url=url,
            extractor=self.name,
            platform=domain,
            content_type=col_type,
            title=page_title,
            item_count=len(items),
            items=items,
        )
        return AnalysisResult(
            url=url,
            extractor=self.name,
            is_collection=True,
            playlist=playlist,
        )

    @staticmethod
    def _single_fallback_result(
        orig_url: str, page_url: str, target_url: str, title: str, domain: str
    ) -> AnalysisResult:
        ext = Path(unquote(urlparse(target_url).path)).suffix.lstrip(".").lower() or "bin"
        ctype = classify_extension(ext)
        safe_stem = sanitize_filename(Path(title).stem or title)
        return AnalysisResult(
            url=orig_url,
            extractor="direct_http",
            is_collection=False,
            media=MediaMetadata(
                url=target_url,
                extractor="direct_http",
                platform=domain,
                content_type=ctype,
                title=title,
                original_ext=ext,
                formats=[
                    FormatOption(
                        format_id="direct",
                        ext=ext,
                        quality_label=f"Original ({ext.upper()})",
                        media_url=target_url,
                    )
                ],
                direct_url=target_url,
                filename_hint=f"{safe_stem}.{ext}",
            ),
        )

    async def _try_ytdlp_generic(
        self,
        url: str,
        cancel_event: asyncio.Event | None,
        proxy_url: str,
        timeout: float,
    ) -> AnalysisResult | None:
        from universal_downloader.extractors.yt_dlp_extractor import YtDlpExtractor

        def _run() -> dict[str, object] | None:
            opts: dict[str, object] = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "ignoreerrors": True,
                "socket_timeout": timeout,
                "extract_flat": "in_playlist",
            }
            if proxy_url:
                opts["proxy"] = proxy_url
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=False)
            except Exception:
                return None

        info = await asyncio.to_thread(_run)
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelledError("URL analysis was cancelled.")
        if not info or not isinstance(info, dict):
            return None
        # Ensure real formats or valid playlist entries exist
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            entries = [e for e in (info.get("entries") or []) if e is not None]
            if not entries:
                return None
        elif not info.get("formats") and not info.get("url"):
            return None

        yt = YtDlpExtractor()
        try:
            return yt.normalize_info(url, info)
        except Exception:
            return None

    async def _fetch_html(
        self,
        url: str,
        cancel_event: asyncio.Event | None,
        proxy_url: str,
        timeout: float,
    ) -> tuple[str, str, int]:
        kwargs: dict[str, object] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(timeout),
            "verify": True,
            "headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        }
        if proxy_url:
            kwargs["proxy"] = proxy_url

        try:
            async with (
                httpx.AsyncClient(**kwargs) as client,  # type: ignore[arg-type]
                client.stream("GET", url) as resp,
            ):
                    if cancel_event and cancel_event.is_set():
                        raise AnalysisCancelledError("URL analysis was cancelled.")
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes(32768):
                        if cancel_event and cancel_event.is_set():
                            raise AnalysisCancelledError("URL analysis was cancelled.")
                        buf.extend(chunk)
                        if len(buf) >= _MAX_HTML_BYTES:
                            break
                    text = bytes(buf).decode(resp.encoding or "utf-8", errors="replace")
                    return text, str(resp.url), resp.status_code
        except AnalysisCancelledError:
            raise
        except (httpx.TimeoutException, httpx.ConnectError) as exc:
            raise NetworkDisconnectedError(
                "Connection error while reading webpage.", details=str(exc)
            ) from exc
        except httpx.HTTPError as exc:
            raise ContentUnavailableError(
                "Could not fetch webpage.", details=str(exc)
            ) from exc


    async def _try_instagram_html_and_embed(
        self,
        orig_url: str,
        initial_html: str,
        final_url: str,
        cancel_event: asyncio.Event | None,
        proxy_url: str,
        timeout: float,
    ) -> AnalysisResult | None:
        post = extract_media_from_instagram_html(initial_html, final_url)
        if post is None:
            slug = extract_instagram_slug(orig_url) or extract_instagram_slug(final_url)
            if slug:
                for suffix in ("embed/captioned/", "embed/"):
                    embed_url = f"https://www.instagram.com/p/{slug}/{suffix}"
                    try:
                        emb_html, emb_final, emb_status = await self._fetch_html(
                            embed_url, cancel_event, proxy_url, timeout
                        )
                    except (NetworkDisconnectedError, ContentUnavailableError):
                        continue
                    if emb_status < 400 and emb_html:
                        post = extract_media_from_instagram_html(emb_html, emb_final)
                        if post is not None:
                            break
        if post is None:
            return None
        return self._instagram_post_to_result(orig_url, post)

    def _instagram_post_to_result(
        self, orig_url: str, post: InstagramExtractedPost
    ) -> AnalysisResult:
        if len(post.items) == 1:
            it = post.items[0]
            ctype = (
                ContentType.SINGLE_VIDEO
                if it.media_type == "video"
                else (ContentType.GIF if it.ext == "gif" else ContentType.SINGLE_IMAGE)
            )
            stem = sanitize_filename(Path(post.title).stem or post.title)
            return AnalysisResult(
                url=orig_url,
                extractor=self.name,
                is_collection=False,
                media=MediaMetadata(
                    url=it.url,
                    extractor="instagram_web",
                    platform="Instagram",
                    content_type=ctype,
                    title=post.title,
                    uploader=post.uploader,
                    thumbnail_url=it.thumbnail_url,
                    original_ext=it.ext,
                    formats=[
                        FormatOption(
                            format_id="original",
                            ext=it.ext,
                            quality_label=f"Original ({it.ext.upper()})",
                            has_video=(it.media_type == "video"),
                            has_audio=(it.media_type == "video"),
                            media_url=it.url,
                        )
                    ],
                    direct_url=it.url,
                    filename_hint=f"{stem}.{it.ext}",
                ),
            )

        items: list[PlaylistItem] = []
        has_video = False
        for idx, it in enumerate(post.items, start=1):
            if it.media_type == "video":
                has_video = True
                ctype = ContentType.SINGLE_VIDEO
            else:
                ctype = ContentType.GIF if it.ext == "gif" else ContentType.SINGLE_IMAGE
            safe_title = sanitize_filename(it.title or f"Item {idx}")
            meta = MediaMetadata(
                url=it.url,
                extractor="instagram_web",
                platform="Instagram",
                content_type=ctype,
                title=safe_title,
                uploader=post.uploader,
                thumbnail_url=it.thumbnail_url,
                original_ext=it.ext,
                formats=[
                    FormatOption(
                        format_id="original",
                        ext=it.ext,
                        quality_label=f"Original ({it.ext.upper()})",
                        has_video=(it.media_type == "video"),
                        has_audio=(it.media_type == "video"),
                        media_url=it.url,
                    )
                ],
                direct_url=it.url,
                filename_hint=f"{Path(safe_title).stem}.{it.ext}",
            )
            items.append(
                PlaylistItem(
                    index=idx,
                    url=it.url,
                    title=safe_title,
                    thumbnail_url=it.thumbnail_url,
                    is_available=True,
                    selected=True,
                    metadata=meta,
                )
            )
        return AnalysisResult(
            url=orig_url,
            extractor=self.name,
            is_collection=True,
            playlist=PlaylistInfo(
                url=orig_url,
                extractor="instagram_web",
                platform="Instagram",
                content_type=ContentType.PLAYLIST if has_video else ContentType.GALLERY,
                title=post.title,
                uploader=post.uploader,
                thumbnail_url=post.thumbnail_url,
                item_count=len(items),
                items=items,
            ),
        )
