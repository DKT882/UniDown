"""Embedded Python extractor for Android (Chaquopy) using yt-dlp, gallery-dl, and HTML fallback."""

import html as _html_lib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse
from urllib.request import Request, urlopen

import certifi

os.environ.setdefault("SSL_CERT_FILE", certifi.where())
os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())

_IMAGE_CAROUSEL_RE = re.compile(
    r"(?:instagram\.com/(?:p|stories)/|pinterest\.[a-z.]+/pin/|reddit\.com/.+/gallery/|imgur\.com/|pixiv\.net/|deviantart\.com/|artstation\.com/)",
    re.IGNORECASE,
)
_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"}
_AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_DOC_EXTS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".epub"}
_ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"}
_BIN_EXTS = {".apk", ".exe", ".msi", ".dmg", ".iso"}
_ALL_DOWNLOADABLE_EXTS = (
    _VIDEO_EXTS | _AUDIO_EXTS | _DOC_EXTS | _ARCHIVE_EXTS | _BIN_EXTS
)


def _safe_int(val):
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _safe_float(val):
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _pick_thumbnail(info):
    if info.get("thumbnail"):
        return str(info["thumbnail"])
    thumbs = info.get("thumbnails")
    if isinstance(thumbs, list) and thumbs:
        last = thumbs[-1]
        if isinstance(last, dict) and last.get("url"):
            return str(last["url"])
    return None


def _clean_headers(raw_headers):
    if not isinstance(raw_headers, dict):
        return {}
    return {str(k): str(v) for k, v in raw_headers.items() if v is not None}


def _classify_ext(ext):
    dot_ext = f".{ext.lstrip('.').lower()}"
    if dot_ext in _VIDEO_EXTS:
        return "video"
    if dot_ext in _AUDIO_EXTS:
        return "audio"
    if dot_ext == ".gif":
        return "gif"
    if dot_ext in _IMAGE_EXTS:
        return "image"
    if dot_ext in _DOC_EXTS:
        return "document"
    if dot_ext in _ARCHIVE_EXTS:
        return "archive"
    return "other"


def _extract_subtitles(info):
    tracks = []
    for is_auto, key in ((False, "subtitles"), (True, "automatic_captions")):
        raw = info.get(key) or {}
        if not isinstance(raw, dict):
            continue
        for lang, entries in raw.items():
            if not entries or not isinstance(entries, list):
                continue
            first = entries[0] if isinstance(entries[0], dict) else {}
            if not first.get("url"):
                continue
            tracks.append(
                {
                    "language": str(lang),
                    "language_name": str(first.get("name") or lang),
                    "ext": str(first.get("ext") or "vtt"),
                    "is_auto": is_auto,
                    "url": str(first["url"]),
                }
            )
    return tracks


def _build_format_entry(
    *,
    format_id,
    ext,
    quality_label,
    category,
    resolution=None,
    height=None,
    fps=None,
    vcodec=None,
    acodec=None,
    abr=None,
    filesize_bytes=None,
    filesize_is_estimate=False,
    has_video=False,
    has_audio=False,
    media_url="",
    audio_media_url=None,
    mux_format=None,
    http_headers=None,
    audio_http_headers=None,
):
    return {
        "format_id": str(format_id),
        "ext": str(ext),
        "quality_label": str(quality_label),
        "category": category,
        "resolution": resolution,
        "height": height,
        "fps": fps,
        "vcodec": vcodec,
        "acodec": acodec,
        "abr": abr,
        "filesize_bytes": filesize_bytes,
        "filesize_is_estimate": filesize_is_estimate,
        "has_video": has_video,
        "has_audio": has_audio,
        "media_url": str(media_url),
        "audio_media_url": str(audio_media_url) if audio_media_url else None,
        "mux_format": mux_format,
        "http_headers": http_headers or {},
        "audio_http_headers": audio_http_headers or {},
    }


def _infer_image_ext(img_url):
    ext = Path(urlparse(str(img_url)).path).suffix.lstrip(".").lower()
    return ext if ext in {"jpg", "jpeg", "png", "webp", "gif", "bmp"} else "jpg"


def _supports_photo_fallback(url, platform):
    return "instagram" in platform.lower() or "instagram.com" in urlparse(url).netloc.lower()


def _normalize_ytdlp_media(url, info, platform):
    raw_formats = list(info.get("formats") or [])
    if not raw_formats and info.get("url"):
        raw_formats = [
            {
                "format_id": info.get("format_id") or "default",
                "ext": info.get("ext") or "mp4",
                "url": info["url"],
                "vcodec": info.get("vcodec") or "h264",
                "acodec": info.get("acodec") or "aac",
                "height": info.get("height"),
                "fps": info.get("fps"),
                "http_headers": info.get("http_headers"),
            }
        ]

    if not raw_formats:
        img_url = _pick_thumbnail(info)
        if img_url and _supports_photo_fallback(url, platform):
            ext = _infer_image_ext(img_url)
            raw_title = str(info.get("title") or "Untitled Image")
            title = (
                f"Photo by {info.get('channel') or info.get('uploader') or raw_title[9:]}"
                if raw_title.startswith("Video by ")
                else raw_title
            )
            mtype = "gif" if ext == "gif" else "image"
            return {
                "is_collection": False,
                "extractor": "yt_dlp",
                "platform": platform,
                "content_type": mtype,
                "title": title,
                "description": info.get("description"),
                "uploader": info.get("uploader") or info.get("channel"),
                "thumbnail_url": img_url,
                "formats": [
                    _build_format_entry(
                        format_id="original",
                        ext=ext,
                        quality_label=f"Original ({ext.upper()})",
                        category="original",
                        has_video=False,
                        has_audio=False,
                        media_url=img_url,
                        http_headers=_clean_headers(info.get("http_headers")),
                    )
                ],
            }

    combined_streams = []
    video_only_streams = []
    audio_only_streams = []

    for fmt in raw_formats:
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        has_video = bool(vcodec and vcodec != "none")
        has_audio = bool(acodec and acodec != "none")
        media_url = fmt.get("url")
        ext = str(fmt.get("ext") or info.get("ext") or "mp4").lower()
        protocol = str(fmt.get("protocol") or "").lower()
        if not media_url or (not has_video and not has_audio):
            continue
        if ext == "mhtml" or (("m3u8" in protocol or "dash" in protocol) and not media_url.startswith("http")):
            continue

        height = _safe_int(fmt.get("height"))
        res = f"{height}p" if height else None
        fps = _safe_float(fmt.get("fps"))
        abr = _safe_float(fmt.get("abr"))
        tbr = _safe_float(fmt.get("tbr"))
        size = _safe_int(fmt.get("filesize")) or _safe_int(fmt.get("filesize_approx"))
        is_est = fmt.get("filesize") is None and fmt.get("filesize_approx") is not None
        headers = _clean_headers(fmt.get("http_headers") or info.get("http_headers"))

        item = {
            "format_id": str(fmt.get("format_id") or "default"),
            "ext": ext,
            "resolution": res,
            "height": height,
            "fps": fps,
            "vcodec": str(vcodec) if has_video else None,
            "acodec": str(acodec) if has_audio else None,
            "abr": abr,
            "tbr": tbr,
            "filesize_bytes": size,
            "filesize_is_estimate": is_est,
            "media_url": str(media_url),
            "http_headers": headers,
            "is_manifest": ("m3u8" in protocol or "mpd" in media_url),
        }

        if has_video and has_audio:
            combined_streams.append(item)
        elif has_video and not has_audio:
            video_only_streams.append(item)
        elif has_audio and not has_video:
            audio_only_streams.append(item)

    if any(not s["is_manifest"] for s in video_only_streams):
        video_only_streams = [s for s in video_only_streams if not s["is_manifest"]]
    if any(not s["is_manifest"] for s in audio_only_streams):
        audio_only_streams = [s for s in audio_only_streams if not s["is_manifest"]]
    if any(not s["is_manifest"] for s in combined_streams):
        combined_streams = [s for s in combined_streams if not s["is_manifest"]]

    audio_only_streams.sort(
        key=lambda a: (a["abr"] or a["tbr"] or 0.0, a["filesize_bytes"] or 0),
        reverse=True,
    )
    video_only_streams.sort(
        key=lambda v: (
            v["height"] or 0,
            1 if (v["vcodec"] or "").startswith(("avc1", "h264")) else 0,
            v["fps"] or 0.0,
            v["filesize_bytes"] or 0,
        ),
        reverse=True,
    )
    combined_streams.sort(
        key=lambda c: (c["height"] or 0, c["filesize_bytes"] or 0),
        reverse=True,
    )

    best_aac_audio = next(
        (
            a
            for a in audio_only_streams
            if a["ext"] in {"m4a", "mp4", "aac"}
            or (a["acodec"] or "").startswith("mp4a")
        ),
        None,
    )
    best_webm_audio = next(
        (
            a
            for a in audio_only_streams
            if a["ext"] == "webm" or (a["acodec"] or "").startswith(("opus", "vorbis"))
        ),
        None,
    )

    video_audio_options = []
    for c in combined_streams:
        fps_str = f" {int(c['fps'])}fps" if c["fps"] and c["fps"] > 30 else ""
        vc = c["vcodec"].split(".")[0] if c["vcodec"] else c["ext"].upper()
        lbl = f"{c['resolution'] or 'Video'}{fps_str} {c['ext'].upper()} ({vc} + Audio)"
        video_audio_options.append(
            _build_format_entry(
                format_id=c["format_id"],
                ext=c["ext"],
                quality_label=lbl,
                category="video_audio",
                resolution=c["resolution"],
                height=c["height"],
                fps=c["fps"],
                vcodec=c["vcodec"],
                acodec=c["acodec"],
                filesize_bytes=c["filesize_bytes"],
                filesize_is_estimate=c["filesize_is_estimate"],
                has_video=True,
                has_audio=True,
                media_url=c["media_url"],
                http_headers=c["http_headers"],
            )
        )

    for v in video_only_streams:
        vc_lower = (v["vcodec"] or "").lower()
        paired_audio = None
        mux_fmt = None

        if v["ext"] == "mp4" and best_aac_audio is not None:
            if not vc_lower.startswith("av01"):
                paired_audio = best_aac_audio
                mux_fmt = "mp4"
        elif v["ext"] == "webm" and best_webm_audio is not None:
            paired_audio = best_webm_audio
            mux_fmt = "webm"

        if paired_audio is None or mux_fmt is None:
            continue

        fps_str = f" {int(v['fps'])}fps" if v["fps"] and v["fps"] > 30 else ""
        vc_short = v["vcodec"].split(".")[0] if v["vcodec"] else v["ext"].upper()
        ac_short = (
            paired_audio["acodec"].split(".")[0]
            if paired_audio["acodec"]
            else paired_audio["ext"].upper()
        )
        total_size = None
        if v["filesize_bytes"] is not None and paired_audio["filesize_bytes"] is not None:
            total_size = v["filesize_bytes"] + paired_audio["filesize_bytes"]
        elif v["filesize_bytes"] is not None:
            total_size = v["filesize_bytes"]

        lbl = f"{v['resolution'] or 'Video'}{fps_str} {mux_fmt.upper()} ({vc_short} + {ac_short})"
        video_audio_options.append(
            _build_format_entry(
                format_id=f"{v['format_id']}+{paired_audio['format_id']}",
                ext=mux_fmt,
                quality_label=lbl,
                category="video_audio",
                resolution=v["resolution"],
                height=v["height"],
                fps=v["fps"],
                vcodec=v["vcodec"],
                acodec=paired_audio["acodec"],
                filesize_bytes=total_size,
                filesize_is_estimate=True,
                has_video=True,
                has_audio=True,
                media_url=v["media_url"],
                audio_media_url=paired_audio["media_url"],
                mux_format=mux_fmt,
                http_headers=v["http_headers"],
                audio_http_headers=paired_audio["http_headers"],
            )
        )

    video_audio_options.sort(
        key=lambda o: (
            o["height"] or 0,
            1 if o["ext"] == "mp4" else 0,
            1 if (o["vcodec"] or "").startswith(("avc1", "h264")) else 0,
            o["fps"] or 0.0,
        ),
        reverse=True,
    )

    audio_options = []
    for a in audio_only_streams:
        br = int(a["abr"] or a["tbr"] or 0)
        ac_short = a["acodec"].split(".")[0] if a["acodec"] else a["ext"].upper()
        lbl = f"{br} kbps {a['ext'].upper()} ({ac_short})" if br > 0 else f"Audio {a['ext'].upper()} ({ac_short})"
        audio_options.append(
            _build_format_entry(
                format_id=a["format_id"],
                ext=a["ext"],
                quality_label=lbl,
                category="audio",
                acodec=a["acodec"],
                abr=a["abr"] or a["tbr"],
                filesize_bytes=a["filesize_bytes"],
                filesize_is_estimate=a["filesize_is_estimate"],
                has_video=False,
                has_audio=True,
                media_url=a["media_url"],
                http_headers=a["http_headers"],
            )
        )

    video_only_options = []
    for v in video_only_streams:
        fps_str = f" {int(v['fps'])}fps" if v["fps"] and v["fps"] > 30 else ""
        vc_short = v["vcodec"].split(".")[0] if v["vcodec"] else v["ext"].upper()
        lbl = f"{v['resolution'] or 'Video'}{fps_str} {v['ext'].upper()} ({vc_short}, No Audio)"
        video_only_options.append(
            _build_format_entry(
                format_id=v["format_id"],
                ext=v["ext"],
                quality_label=lbl,
                category="video_only",
                resolution=v["resolution"],
                height=v["height"],
                fps=v["fps"],
                vcodec=v["vcodec"],
                filesize_bytes=v["filesize_bytes"],
                filesize_is_estimate=v["filesize_is_estimate"],
                has_video=True,
                has_audio=False,
                media_url=v["media_url"],
                http_headers=v["http_headers"],
            )
        )

    all_formats = video_audio_options + audio_options + video_only_options
    has_vid = bool(video_audio_options or video_only_options)
    ctype = "video" if has_vid else ("audio" if audio_options else "other")

    return {
        "is_collection": False,
        "extractor": "yt_dlp",
        "platform": platform,
        "content_type": ctype,
        "title": str(info.get("title") or "Untitled Media"),
        "description": info.get("description"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration_seconds": _safe_float(info.get("duration")),
        "thumbnail_url": _pick_thumbnail(info),
        "subtitles": _extract_subtitles(info),
        "formats": all_formats,
    }


_SPECIFIC_EXTRACTORS = None


def _has_specific_ytdlp_extractor(url):
    global _SPECIFIC_EXTRACTORS
    if _SPECIFIC_EXTRACTORS is None:
        import yt_dlp

        _SPECIFIC_EXTRACTORS = tuple(
            ie
            for ie in yt_dlp.extractor.gen_extractors()
            if getattr(ie, "IE_NAME", "") != "generic"
        )
    return any(ie.suitable(url) for ie in _SPECIFIC_EXTRACTORS)


def _try_ytdlp(url, proxy_url="", timeout=20.0, *, allow_generic=False, cookies_path=""):
    import yt_dlp

    if not allow_generic and not _has_specific_ytdlp_extractor(url):
        return None

    is_instagram = "instagram.com" in urlparse(url).netloc.lower()
    captured_errors = []

    class _SilentLogger:
        def debug(self, msg):
            pass

        def warning(self, msg):
            pass

        def error(self, msg):
            lower = str(msg).lower()
            if is_instagram and ("no video formats found" in lower or "no video in this post" in lower):
                return
            captured_errors.append(str(msg))

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "ignore_no_formats_error": is_instagram,
        "extract_flat": "in_playlist",
        "socket_timeout": float(timeout),
        "logger": _SilentLogger(),
    }
    if proxy_url:
        opts["proxy"] = proxy_url
    if cookies_path and os.path.isfile(cookies_path):
        opts["cookiefile"] = cookies_path

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        if captured_errors:
            raise RuntimeError(captured_errors[-1])
        return None

    platform = str(info.get("extractor_key") or info.get("extractor") or urlparse(url).netloc)
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        raw_entries = list(info.get("entries") or [])
        items = []
        avail_count = 0
        for idx, entry in enumerate(raw_entries, start=1):
            if entry is None:
                items.append(
                    {
                        "index": idx,
                        "url": "",
                        "title": f"Unavailable item #{idx}",
                        "media_type": "video",
                        "is_available": False,
                        "unavailable_reason": "Private or deleted",
                    }
                )
                continue

            entry_thumb = _pick_thumbnail(entry)
            if entry.get("formats"):
                norm = _normalize_ytdlp_media(url, entry, platform)
                if norm and norm.get("formats"):
                    avail_count += 1
                    raw_t = str(entry.get("title") or norm.get("title") or f"Item #{idx}")
                    item_title = f"{raw_t} (#{idx})" if len(raw_entries) > 1 and raw_t.startswith("Video by ") else raw_t
                    items.append(
                        {
                            "index": idx,
                            "url": str(entry.get("webpage_url") or entry.get("url") or url),
                            "title": item_title,
                            "duration_seconds": _safe_float(entry.get("duration")),
                            "thumbnail_url": entry_thumb,
                            "media_type": norm["content_type"] if norm["content_type"] in {"video", "audio"} else "video",
                            "formats": norm["formats"],
                            "http_headers": _clean_headers(entry.get("http_headers") or info.get("http_headers")),
                            "is_available": True,
                        }
                    )
                    continue

            if not entry.get("formats") and entry_thumb and _supports_photo_fallback(url, platform):
                img_ext = _infer_image_ext(entry_thumb)
                uploader_name = str(entry.get("channel") or entry.get("uploader") or platform)
                raw_t = str(entry.get("title") or f"Photo {idx}")
                photo_title = (
                    f"Photo {idx} - {uploader_name}"
                    if raw_t.startswith("Video by ")
                    else (f"{raw_t} (#{idx})" if len(raw_entries) > 1 else raw_t)
                )
                avail_count += 1
                items.append(
                    {
                        "index": idx,
                        "url": entry_thumb,
                        "title": photo_title,
                        "duration_seconds": None,
                        "thumbnail_url": entry_thumb,
                        "ext": img_ext,
                        "media_type": "gif" if img_ext == "gif" else "image",
                        "http_headers": _clean_headers(entry.get("http_headers") or info.get("http_headers")),
                        "is_available": True,
                    }
                )
                continue

            eurl = str(entry.get("webpage_url") or entry.get("url") or "")
            is_avail = bool(eurl)
            if is_avail:
                avail_count += 1
            vcodec = entry.get("vcodec")
            acodec = entry.get("acodec")
            mtype = "audio" if (acodec and acodec != "none" and (not vcodec or vcodec == "none")) else "video"
            items.append(
                {
                    "index": idx,
                    "url": eurl,
                    "title": str(entry.get("title") or f"Item #{idx}"),
                    "duration_seconds": _safe_float(entry.get("duration")),
                    "thumbnail_url": entry_thumb,
                    "media_type": mtype,
                    "is_available": is_avail,
                }
            )
        if avail_count == 0:
            if captured_errors:
                raise RuntimeError(captured_errors[-1])
            return None

        avail_types = {i["media_type"] for i in items if i["is_available"]}
        if avail_types <= {"image", "gif"}:
            col_type = "gallery"
        elif avail_types == {"audio"}:
            col_type = "audio_playlist"
        elif avail_types & {"image", "gif"} and avail_types & {"video", "audio"}:
            col_type = "mixed_carousel"
        else:
            col_type = "playlist"

        return {
            "is_collection": True,
            "extractor": "yt_dlp",
            "platform": platform,
            "content_type": col_type,
            "title": str(info.get("title") or f"{platform} Playlist"),
            "thumbnail_url": _pick_thumbnail(info) or next((i["thumbnail_url"] for i in items if i.get("thumbnail_url")), None),
            "items": items,
        }

    if not info.get("formats") and not info.get("url"):
        if _pick_thumbnail(info) and _supports_photo_fallback(url, platform):
            return _normalize_ytdlp_media(url, info, platform)
        return None
    return _normalize_ytdlp_media(url, info, platform)


def _try_gallery_dl(url, proxy_url="", timeout=20.0, cookies_path=""):
    from gallery_dl import config as gdl_config, exception as gdl_exception, extractor as gdl_extractor
    from gallery_dl.job import DataJob

    extr = gdl_extractor.find(url)
    if extr is None:
        return None
    gdl_config.set(("extractor",), "timeout", float(timeout))
    if proxy_url:
        gdl_config.set(("extractor",), "proxy", proxy_url)
    if cookies_path and os.path.isfile(cookies_path):
        gdl_config.set(("extractor",), "cookies", cookies_path)

    class _CapJob(DataJob):
        def handle_url(self, item_url, kwdict):
            super().handle_url(item_url, kwdict)
            if len(self.data_urls) >= 300:
                raise gdl_exception.StopExtraction()

    job = _CapJob(extr, file=None, resolve=True)
    job.run()
    if not job.data_urls:
        return None

    first_meta = job.data_meta[0] if job.data_meta else {}
    platform = str(first_meta.get("category") or urlparse(url).netloc)
    if len(job.data_urls) == 1:
        item_url = job.data_urls[0]
        ext = str(first_meta.get("extension") or Path(urlparse(item_url).path).suffix.lstrip(".") or "jpg").lower()
        mtype = _classify_ext(ext)
        return {
            "is_collection": False,
            "extractor": "gallery_dl",
            "platform": platform,
            "content_type": mtype,
            "title": str(first_meta.get("title") or first_meta.get("filename") or f"{platform} media"),
            "thumbnail_url": first_meta.get("thumbnail") or (None if mtype == "video" else item_url),
            "formats": [
                _build_format_entry(
                    format_id="original",
                    ext=ext,
                    quality_label=f"Original ({ext.upper()})",
                    category="video_audio" if mtype == "video" else "original",
                    has_video=(mtype == "video"),
                    has_audio=(mtype == "video"),
                    media_url=item_url,
                )
            ],
        }

    items = []
    has_video = False
    has_image = False
    for idx, item_url in enumerate(job.data_urls, start=1):
        meta = job.data_meta[idx - 1] if idx - 1 < len(job.data_meta) else {}
        ext = str(meta.get("extension") or Path(urlparse(item_url).path).suffix.lstrip(".") or "jpg").lower()
        mtype = _classify_ext(ext)
        if mtype == "video":
            has_video = True
        else:
            has_image = True
        items.append(
            {
                "index": idx,
                "url": item_url,
                "title": str(meta.get("title") or meta.get("filename") or f"Slide {idx}"),
                "thumbnail_url": meta.get("thumbnail") or (None if mtype == "video" else item_url),
                "ext": ext,
                "media_type": mtype,
                "is_available": True,
            }
        )
    col_type = "mixed_carousel" if (has_video and has_image) else ("playlist" if has_video else "gallery")
    return {
        "is_collection": True,
        "extractor": "gallery_dl",
        "platform": platform,
        "content_type": col_type,
        "title": str(first_meta.get("title") or f"{platform} ({len(items)} items)"),
        "thumbnail_url": job.data_urls[0],
        "items": items,
    }


class _HtmlLinkParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.in_title = False
        self.title_parts = []
        self.og_title = None
        self.pdfs = []
        self.media = []
        self.files = []
        self.images = []
        self._a_href = None
        self._a_text = []

    def handle_starttag(self, tag, attrs):
        am = {k.lower(): (v or "").strip() for k, v in attrs}
        t = tag.lower()
        if t == "title":
            self.in_title = True
        elif t == "meta":
            key = (am.get("property") or am.get("name") or "").lower()
            val = am.get("content") or ""
            if key == "og:title" and val:
                self.og_title = val
            elif key == "citation_pdf_url" and val:
                self.pdfs.append((urljoin(self.base_url, val), "PDF Document"))
            elif key in {"og:video", "og:video:url", "og:video:secure_url"} and val:
                self.media.append((urljoin(self.base_url, val), "Video"))
            elif key in {"og:audio", "og:audio:url", "og:audio:secure_url"} and val:
                self.media.append((urljoin(self.base_url, val), "Audio"))
            elif key in {"og:image", "og:image:secure_url"} and val:
                self.images.append((urljoin(self.base_url, val), "Image"))
        elif t == "link":
            href = am.get("href") or ""
            if href and ("pdf" in am.get("type", "").lower() or href.lower().endswith(".pdf")):
                self.pdfs.append((urljoin(self.base_url, href), "PDF Document"))
        elif t in {"source", "video", "audio"}:
            src = am.get("src") or am.get("data-src") or ""
            if src:
                self.media.append((urljoin(self.base_url, src), f"{t.title()} Stream"))
        elif t in {"iframe", "embed", "object"}:
            src = am.get("src") or am.get("data") or ""
            if src and src.lower().split("?")[0].endswith(".pdf"):
                self.pdfs.append((urljoin(self.base_url, src), "Embedded PDF"))
        elif t == "a":
            href = am.get("href") or ""
            if href:
                self._a_href = urljoin(self.base_url, href)
                self._a_text = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t == "a" and self._a_href:
            href = self._a_href
            label = " ".join(self._a_text).strip()
            self._a_href = None
            self._a_text = []
            if href.startswith(("http://", "https://")):
                ext = Path(unquote(urlparse(href).path)).suffix.lower()
                if ext == ".pdf":
                    self.pdfs.append((href, label or Path(urlparse(href).path).name))
                elif ext in _ALL_DOWNLOADABLE_EXTS:
                    self.files.append((href, label or Path(urlparse(href).path).name))

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        elif self._a_href is not None:
            self._a_text.append(data)


_SJS_RE = re.compile(r"<script\b[^>]*\bdata-sjs[^>]*>(\{.+?\})</script>", re.DOTALL)
_IG_POST_RE = re.compile(r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([^/?#]+)", re.IGNORECASE)
_DROPPED_IG_QUERY = {"knvt", "igsh", "igshid", "fbclid"}


def _clean_instagram_url(url):
    host = urlparse(url).netloc.lower()
    if not ("instagram.com" in host or host == "instagr.am"):
        return url
    parsed = urlparse(url)
    path = re.sub(r"/reels/([^/]+)", r"/reel/\1", parsed.path, flags=re.IGNORECASE)
    kept_q = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _DROPPED_IG_QUERY and not k.lower().startswith("utm_")
    ]
    return urlunparse(parsed._replace(path=path, query=urlencode(kept_q)))


def _best_ig_candidate(node, key):
    cands = node.get(key)
    if not isinstance(cands, list) or not cands:
        return None
    best_url = None
    best_score = -1
    for item in cands:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        score = w * h if (w and h) else (w or h or int(item.get("type") or 0))
        if score >= best_score:
            best_score = score
            best_url = str(item["url"])
    return best_url


def _find_ig_media_dict(obj):
    if isinstance(obj, dict):
        if isinstance(obj.get("if_not_gated_logged_out"), dict):
            return obj["if_not_gated_logged_out"]
        for key in ("xig_polaris_media", "xdt_shortcode_media", "shortcode_media"):
            val = obj.get(key)
            if isinstance(val, dict):
                if isinstance(val.get("if_not_gated_logged_out"), dict):
                    return val["if_not_gated_logged_out"]
                if any(
                    k in val
                    for k in (
                        "carousel_media",
                        "edge_sidecar_to_children",
                        "display_url",
                        "video_url",
                        "image_versions2",
                    )
                ):
                    return val
        if isinstance(obj.get("items"), list) and obj["items"] and isinstance(obj["items"][0], dict):
            first = obj["items"][0]
            if any(k in first for k in ("carousel_media", "image_versions2", "video_versions")):
                return first
        for v in obj.values():
            found = _find_ig_media_dict(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for elem in obj:
            found = _find_ig_media_dict(elem)
            if found is not None:
                return found
    return None


def _ig_node_to_item(node, uploader, idx):
    if not isinstance(node, dict):
        return None
    vid_url = node.get("video_url") or _best_ig_candidate(node, "video_versions")
    img_vers = node.get("image_versions2") if isinstance(node.get("image_versions2"), dict) else {}
    img_url = (
        node.get("display_url")
        or _best_ig_candidate(img_vers, "candidates")
        or _best_ig_candidate(node, "display_resources")
    )
    is_vid = bool(vid_url) or node.get("is_video") is True or node.get("media_type") == 2
    if is_vid and isinstance(vid_url, str) and vid_url.startswith("http"):
        ext = Path(unquote(urlparse(vid_url).path)).suffix.lstrip(".").lower()
        ext = ext if ext in {"mp4", "mov", "webm"} else "mp4"
        thumb = img_url if isinstance(img_url, str) and img_url.startswith("http") else None
        return {
            "index": idx,
            "url": vid_url,
            "title": f"Video {idx} - {uploader}" if uploader else f"Video {idx}",
            "ext": ext,
            "media_type": "video",
            "thumbnail_url": thumb,
            "is_available": True,
        }
    if isinstance(img_url, str) and img_url.startswith("http"):
        ext = Path(unquote(urlparse(img_url).path)).suffix.lstrip(".").lower()
        ext = ext if ext in {"jpg", "jpeg", "png", "webp", "gif"} else "jpg"
        return {
            "index": idx,
            "url": img_url,
            "title": f"Photo {idx} - {uploader}" if uploader else f"Photo {idx}",
            "ext": ext,
            "media_type": "gif" if ext == "gif" else "image",
            "thumbnail_url": img_url,
            "is_available": True,
        }
    return None


def _ig_items_to_data(items, title="Instagram Post", uploader=None):
    if not items:
        return None
    if len(items) == 1:
        it = items[0]
        mtype = it["media_type"]
        ext = it["ext"]
        return {
            "is_collection": False,
            "extractor": "instagram_web",
            "platform": "Instagram",
            "content_type": mtype,
            "title": title,
            "uploader": uploader,
            "thumbnail_url": it.get("thumbnail_url"),
            "formats": [
                _build_format_entry(
                    format_id="original",
                    ext=ext,
                    quality_label=f"Original ({ext.upper()})",
                    category="video_audio" if mtype == "video" else "original",
                    has_video=(mtype == "video"),
                    has_audio=(mtype == "video"),
                    media_url=it["url"],
                )
            ],
        }

    has_video = any(i["media_type"] == "video" for i in items)
    has_image = any(i["media_type"] in {"image", "gif"} for i in items)
    col_type = "mixed_carousel" if (has_video and has_image) else ("playlist" if has_video else "gallery")
    return {
        "is_collection": True,
        "extractor": "instagram_web",
        "platform": "Instagram",
        "content_type": col_type,
        "title": title,
        "uploader": uploader,
        "thumbnail_url": next((i.get("thumbnail_url") for i in items if i.get("thumbnail_url")), None),
        "items": items,
    }


def _parse_instagram_payload(payload):
    media = _find_ig_media_dict(payload)
    if not media:
        return None
    user_node = media.get("user") or media.get("owner") or {}
    uploader = None
    if isinstance(user_node, dict):
        uploader = user_node.get("username") or user_node.get("full_name")
        if uploader is not None:
            uploader = str(uploader)

    raw_children = []
    if isinstance(media.get("carousel_media"), list):
        raw_children = [c for c in media["carousel_media"] if isinstance(c, dict)]
    elif isinstance(media.get("edge_sidecar_to_children"), dict):
        edges = media["edge_sidecar_to_children"].get("edges") or []
        raw_children = [e["node"] for e in edges if isinstance(e, dict) and isinstance(e.get("node"), dict)]

    items = []
    if raw_children:
        for idx, child in enumerate(raw_children, start=1):
            parsed = _ig_node_to_item(child, uploader, idx)
            if parsed is not None:
                items.append(parsed)
    else:
        single = _ig_node_to_item(media, uploader, 1)
        if single is not None:
            items.append(single)

    if not items:
        return None

    cap = media.get("caption")
    cap_txt = cap.get("text") if isinstance(cap, dict) else None
    if not cap_txt and isinstance(media.get("edge_media_to_caption"), dict):
        edges = media["edge_media_to_caption"].get("edges") or []
        if edges and isinstance(edges[0], dict) and isinstance(edges[0].get("node"), dict):
            cap_txt = edges[0]["node"].get("text")
    default_title = f"Post by {uploader}" if uploader else "Instagram Post"
    title = str(cap_txt).splitlines()[0][:120].strip() if cap_txt else default_title
    return _ig_items_to_data(items, title=title or default_title, uploader=uploader)


def _parse_instagram_html(raw_html):
    for m in _SJS_RE.finditer(raw_html):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        parsed = _parse_instagram_payload(data)
        if parsed is not None:
            return parsed

    gql_m = re.search(r'"gql_data"\s*:\s*(\{.+?\})\s*,\s*"[a-zA-Z0-9_]+"', raw_html, re.DOTALL)
    if gql_m:
        try:
            parsed = _parse_instagram_payload(json.loads(gql_m.group(1)))
            if parsed is not None:
                return parsed
        except Exception:
            pass

    unescaped = raw_html.replace(r"\/", "/").replace(r"\u0026", "&")
    vid_urls = list(dict.fromkeys(re.findall(r'"video_url"\s*:\s*"(https?://[^"]+)"', unescaped)))
    disp_urls = list(
        dict.fromkeys(
            u
            for u in re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', unescaped)
            if "profile_pic" not in u and "/s150x150/" not in u and "/s320x320/" not in u
        )
    )
    items = []
    idx = 1
    for vu in vid_urls:
        vc = _html_lib.unescape(vu)
        ext = Path(unquote(urlparse(vc).path)).suffix.lstrip(".").lower()
        items.append(
            {
                "index": idx,
                "url": vc,
                "title": f"Video {idx}",
                "ext": ext if ext in {"mp4", "mov", "webm"} else "mp4",
                "media_type": "video",
                "thumbnail_url": _html_lib.unescape(disp_urls[0]) if disp_urls else None,
                "is_available": True,
            }
        )
        idx += 1
    for du in disp_urls:
        dc = _html_lib.unescape(du)
        ext = Path(unquote(urlparse(dc).path)).suffix.lstrip(".").lower()
        items.append(
            {
                "index": idx,
                "url": dc,
                "title": f"Photo {idx}",
                "ext": ext if ext in {"jpg", "jpeg", "png", "webp", "gif"} else "jpg",
                "media_type": "gif" if ext == "gif" else "image",
                "thumbnail_url": dc,
                "is_available": True,
            }
        )
        idx += 1

    if not items:
        img_m = re.search(r'<img[^>]+class="[^"]*EmbeddedMediaImage[^"]*"[^>]+src="([^"]+)"', raw_html)
        if img_m:
            iu = _html_lib.unescape(img_m.group(1))
            ext = Path(unquote(urlparse(iu).path)).suffix.lstrip(".").lower()
            ext = ext if ext in {"jpg", "jpeg", "png", "webp", "gif"} else "jpg"
            items.append(
                {
                    "index": 1,
                    "url": iu,
                    "title": "Instagram Photo",
                    "ext": ext,
                    "media_type": "gif" if ext == "gif" else "image",
                    "thumbnail_url": iu,
                    "is_available": True,
                }
            )
    return _ig_items_to_data(items)


def _try_webpage_html(url, timeout=20.0):
    ctx = ssl.create_default_context(cafile=certifi.where())
    req = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    domain = urlparse(url).netloc.lower()
    try:
        with urlopen(req, timeout=float(timeout), context=ctx) as resp:
            ctype_hdr = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype_hdr:
                return {"redirect_direct_url": resp.geturl()}
            raw = resp.read(2 * 1024 * 1024)
            html = raw.decode("utf-8", errors="replace")
            final_url = resp.geturl()
            domain = urlparse(final_url).netloc.lower()
    except HTTPError as exc:
        if exc.code in (401, 403):
            if "scribd.com" in domain:
                return {
                    "restricted_error": (
                        "Scribd restricts full PDF downloads for this document to authorized or "
                        "subscribed accounts. Publicly accessible documents or direct PDF links "
                        "can be downloaded directly."
                    )
                }
            return {"restricted_error": f"Access denied by server (HTTP {exc.code})."}
        return None
    except URLError:
        return None

    parser = _HtmlLinkParser(final_url)
    parser.feed(html)
    title = parser.og_title or "".join(parser.title_parts).strip() or domain

    ordered = []
    seen = set()
    for u, lbl in parser.pdfs + parser.media + parser.files:
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            ordered.append((u, lbl))
    if not ordered:
        for u, lbl in parser.images:
            if u.startswith(("http://", "https://")) and u not in seen:
                seen.add(u)
                ordered.append((u, lbl))

    if not ordered:
        if "instagram.com" in domain:
            ig_data = _parse_instagram_html(html)
            if ig_data is not None:
                return {"data": ig_data}
            slug_m = _IG_POST_RE.search(url) or _IG_POST_RE.search(final_url)
            if slug_m:
                slug = slug_m.group(1)
                for suffix in ("embed/captioned/", "embed/"):
                    emb_url = f"https://www.instagram.com/p/{slug}/{suffix}"
                    try:
                        emb_req = Request(
                            emb_url,
                            headers={
                                "User-Agent": (
                                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                                ),
                                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                            },
                        )
                        with urlopen(emb_req, timeout=float(timeout), context=ctx) as eresp:
                            emb_html = eresp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
                        ig_data = _parse_instagram_html(emb_html)
                        if ig_data is not None:
                            return {"data": ig_data}
                    except Exception:
                        continue
            return {
                "restricted_error": (
                    "Instagram restricted anonymous access or requires login for this post. "
                    "Sign in via Instagram in-app browser or try again later."
                ),
                "is_instagram": True,
                "needs_webview": True,
            }
        if "scribd.com" in domain:
            return {
                "restricted_error": (
                    "Scribd does not expose a direct public PDF download for this page "
                    "(requires an authorized Scribd account/subscription)."
                )
            }
        return None

    if len(ordered) == 1:
        return {"redirect_direct_url": ordered[0][0]}

    items = []
    types_seen = set()
    for idx, (u, lbl) in enumerate(ordered[:100], start=1):
        ext = Path(unquote(urlparse(u).path)).suffix.lstrip(".").lower() or "bin"
        mtype = _classify_ext(ext)
        types_seen.add(mtype)
        items.append(
            {
                "index": idx,
                "url": u,
                "title": lbl or Path(urlparse(u).path).name or f"Item {idx}",
                "ext": ext,
                "media_type": mtype,
                "thumbnail_url": u if mtype in {"image", "gif"} else None,
                "is_available": True,
            }
        )
    if types_seen <= {"image", "gif"}:
        col_type = "gallery"
    elif types_seen <= {"document", "archive", "other"}:
        col_type = "files"
    elif types_seen == {"audio"}:
        col_type = "audio_playlist"
    else:
        col_type = "mixed_carousel"

    return {
        "data": {
            "is_collection": True,
            "extractor": "webpage",
            "platform": domain,
            "content_type": col_type,
            "title": title,
            "thumbnail_url": next((i["thumbnail_url"] for i in items if i["thumbnail_url"]), None),
            "items": items,
        }
    }


def analyze_url_json(
    url: str, proxy_url: str = "", timeout: float = 20.0, cookies_path: str = ""
) -> str:
    """Analyze URL with smart routing across yt-dlp, gallery-dl, and universal HTML fallback."""
    try:
        res = None
        last_err = None
        target_url = _clean_instagram_url(url)
        is_instagram = "instagram.com" in urlparse(target_url).netloc.lower()
        has_cookies = bool(cookies_path and os.path.isfile(cookies_path))
        prefer_gallery = bool(_IMAGE_CAROUSEL_RE.search(target_url)) and (not is_instagram or has_cookies)

        steps = (
            (_try_gallery_dl, _try_ytdlp) if prefer_gallery else (_try_ytdlp, _try_gallery_dl)
        )
        for fn in steps:
            try:
                res = fn(target_url, proxy_url=proxy_url, timeout=timeout, cookies_path=cookies_path)
                if res is not None:
                    return json.dumps({"ok": True, "data": res})
            except Exception as exc:
                last_err = str(exc)

        # Universal yt-dlp generic fallback (arbitrary HTML5 video/audio websites)
        try:
            res = _try_ytdlp(
                target_url,
                proxy_url=proxy_url,
                timeout=timeout,
                allow_generic=True,
                cookies_path=cookies_path,
            )
            if res is not None:
                return json.dumps({"ok": True, "data": res})
        except Exception as exc:
            last_err = str(exc)

        # Universal HTML parser fallback (PDFs, documents, archives, OpenGraph & Instagram embed)
        web = _try_webpage_html(target_url, timeout=timeout)
        if isinstance(web, dict):
            if web.get("redirect_direct_url"):
                return json.dumps(
                    {
                        "ok": False,
                        "fallback_direct": True,
                        "redirect_direct_url": web["redirect_direct_url"],
                    }
                )
            if web.get("restricted_error"):
                return json.dumps(
                    {
                        "ok": False,
                        "fallback_direct": False,
                        "is_instagram": bool(web.get("is_instagram") or is_instagram),
                        "needs_webview": bool(web.get("needs_webview") or is_instagram),
                        "clean_url": target_url,
                        "error": web["restricted_error"],
                    }
                )
            if web.get("data"):
                return json.dumps({"ok": True, "data": web["data"]})

        if is_instagram:
            return json.dumps(
                {
                    "ok": False,
                    "fallback_direct": False,
                    "is_instagram": True,
                    "needs_webview": True,
                    "clean_url": target_url,
                    "error": last_err
                    or "Instagram restricted anonymous access or requires login for this post.",
                }
            )

        return json.dumps({"ok": False, "fallback_direct": True, "error": last_err or ""})
    except Exception as exc:
        return json.dumps({"ok": False, "fallback_direct": True, "error": str(exc)})


def parse_instagram_webview_payload_json(url: str, raw_payload: str) -> str:
    """Normalize JSON, HTML script data, or DOM media URLs returned by Android WebView."""
    try:
        payload_obj = json.loads(raw_payload)
    except Exception:
        parsed = _parse_instagram_html(raw_payload)
        if parsed is not None:
            return json.dumps({"ok": True, "data": parsed})
        return json.dumps({"ok": False, "error": "Could not parse Instagram WebView response."})

    if isinstance(payload_obj, dict):
        for candidate_key in ("graphql", "polaris"):
            sub = payload_obj.get(candidate_key)
            if sub:
                parsed = _parse_instagram_payload(sub)
                if parsed is not None:
                    return json.dumps({"ok": True, "data": parsed})

        sjs_list = payload_obj.get("sjs")
        if isinstance(sjs_list, list):
            for entry in sjs_list:
                try:
                    node = json.loads(entry) if isinstance(entry, str) else entry
                except Exception:
                    continue
                parsed = _parse_instagram_payload(node)
                if parsed is not None:
                    return json.dumps({"ok": True, "data": parsed})

        dom_items = payload_obj.get("dom_media")
        if isinstance(dom_items, list) and dom_items:
            norm_items = []
            seen = set()
            for m in dom_items:
                if not isinstance(m, dict):
                    continue
                mu = str(m.get("url") or "").strip()
                mtype = "video" if m.get("type") == "video" else "image"
                if not mu.startswith("http") or mu in seen:
                    continue
                seen.add(mu)
                idx = len(norm_items) + 1
                ext = Path(unquote(urlparse(mu).path)).suffix.lstrip(".").lower()
                if mtype == "video":
                    ext = ext if ext in {"mp4", "mov", "webm"} else "mp4"
                else:
                    ext = ext if ext in {"jpg", "jpeg", "png", "webp", "gif"} else "jpg"
                norm_items.append(
                    {
                        "index": idx,
                        "url": mu,
                        "title": f"{'Video' if mtype == 'video' else 'Photo'} {idx}",
                        "ext": ext,
                        "media_type": mtype,
                        "thumbnail_url": None if mtype == "video" else mu,
                        "is_available": True,
                    }
                )
            data = _ig_items_to_data(
                norm_items,
                title=str(payload_obj.get("title") or "Instagram Post"),
                uploader=payload_obj.get("uploader"),
            )
            if data is not None:
                return json.dumps({"ok": True, "data": data})

        parsed = _parse_instagram_payload(payload_obj)
        if parsed is not None:
            return json.dumps({"ok": True, "data": parsed})

    return json.dumps({"ok": False, "error": "No downloadable Instagram media found."})


def get_diagnostics_json() -> str:
    """Return embedded Python, yt-dlp, and gallery-dl versions."""
    yt_ver = "unknown"
    gdl_ver = "unknown"
    try:
        import yt_dlp.version

        yt_ver = str(yt_dlp.version.__version__)
    except Exception:
        pass
    try:
        import gallery_dl.version

        gdl_ver = str(gallery_dl.version.__version__)
    except Exception:
        pass
    return json.dumps(
        {
            "python": sys.version.split()[0],
            "yt_dlp": yt_ver,
            "gallery_dl": gdl_ver,
        }
    )
