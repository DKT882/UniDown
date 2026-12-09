"""Embedded Python extractor for Android (Chaquopy) using yt-dlp and gallery-dl."""

import json
import os
from urllib.parse import urlparse

import certifi

# Ensure HTTPS requests inside Android Chaquopy locate the bundled CA certificate store.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())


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


def _normalize_ytdlp_media(url, info, platform):
    raw_formats = list(info.get("formats") or [])
    formats = []
    for fmt in raw_formats:
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        has_video = bool(vcodec and vcodec != "none")
        has_audio = bool(acodec and acodec != "none")
        media_url = fmt.get("url")
        if not media_url or (not has_video and not has_audio):
            continue
        # On Android without local ffmpeg binary, prioritize progressive streams (video+audio) or audio-only
        height = _safe_int(fmt.get("height"))
        res = f"{height}p" if height else None
        abr = _safe_float(fmt.get("abr"))
        size = _safe_int(fmt.get("filesize")) or _safe_int(fmt.get("filesize_approx"))
        is_est = fmt.get("filesize") is None and fmt.get("filesize_approx") is not None

        if has_video and has_audio:
            label = f"{res or 'Video'} ({fmt.get('ext', 'mp4').upper()})"
        elif has_audio and not has_video:
            label = f"Audio {int(abr)} kbps ({fmt.get('ext', 'm4a').upper()})" if abr else f"Audio ({fmt.get('ext', 'm4a').upper()})"
        else:
            label = f"{res or 'Video only'} ({fmt.get('ext', 'mp4').upper()}, no audio)"

        formats.append(
            {
                "format_id": str(fmt.get("format_id") or "best"),
                "ext": str(fmt.get("ext") or info.get("ext") or "mp4"),
                "quality_label": label,
                "resolution": res,
                "height": height,
                "fps": _safe_float(fmt.get("fps")),
                "has_video": has_video,
                "has_audio": has_audio,
                "filesize_bytes": size,
                "filesize_is_estimate": is_est,
                "media_url": str(media_url),
            }
        )

    # Sort combined video+audio highest resolution first, then audio-only, then video-only
    formats.sort(
        key=lambda f: (
            1 if (f["has_video"] and f["has_audio"]) else (0 if f["has_audio"] else -1),
            f["height"] or 0,
            f["filesize_bytes"] or 0,
        ),
        reverse=True,
    )

    has_vid = any(f["has_video"] for f in formats)
    ctype = "video" if has_vid else ("audio" if formats else "other")

    return {
        "is_collection": False,
        "extractor": "yt_dlp",
        "platform": platform,
        "content_type": ctype,
        "title": str(info.get("title") or "Untitled Media"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration_seconds": _safe_float(info.get("duration")),
        "thumbnail_url": _pick_thumbnail(info),
        "formats": formats,
    }


def _try_ytdlp(url):
    import yt_dlp

    has_specific = False
    for ie in yt_dlp.extractor.gen_extractors():
        if getattr(ie, "IE_NAME", "") != "generic" and ie.suitable(url):
            has_specific = True
            break
    if not has_specific:
        return None

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "extract_flat": "in_playlist",
        "socket_timeout": 20,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        return None

    platform = str(info.get("extractor_key") or info.get("extractor") or urlparse(url).netloc)
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        items = []
        for idx, entry in enumerate(list(info.get("entries") or []), start=1):
            if entry is None:
                items.append(
                    {
                        "index": idx,
                        "url": "",
                        "title": f"Unavailable item #{idx}",
                        "is_available": False,
                        "unavailable_reason": "Private or deleted",
                    }
                )
                continue
            eurl = str(entry.get("webpage_url") or entry.get("url") or "")
            items.append(
                {
                    "index": idx,
                    "url": eurl,
                    "title": str(entry.get("title") or f"Item #{idx}"),
                    "duration_seconds": _safe_float(entry.get("duration")),
                    "thumbnail_url": _pick_thumbnail(entry),
                    "is_available": bool(eurl),
                }
            )
        return {
            "is_collection": True,
            "extractor": "yt_dlp",
            "platform": platform,
            "content_type": "playlist",
            "title": str(info.get("title") or f"{platform} Playlist"),
            "thumbnail_url": _pick_thumbnail(info),
            "items": items,
        }

    return _normalize_ytdlp_media(url, info, platform)


def _try_gallery_dl(url):
    from gallery_dl import config as gdl_config, exception as gdl_exception, extractor as gdl_extractor
    from gallery_dl.job import DataJob

    extr = gdl_extractor.find(url)
    if extr is None:
        return None
    gdl_config.set(("extractor",), "timeout", 20.0)

    class _CapJob(DataJob):
        def handle_url(self, item_url, kwdict):
            super().handle_url(item_url, kwdict)
            if len(self.data_urls) >= 200:
                raise gdl_exception.StopExtraction()

    job = _CapJob(extr, file=None, resolve=True)
    job.run()
    if not job.data_urls:
        return None

    first_meta = job.data_meta[0] if job.data_meta else {}
    platform = str(first_meta.get("category") or urlparse(url).netloc)
    if len(job.data_urls) == 1:
        img_url = job.data_urls[0]
        ext = str(first_meta.get("extension") or "jpg").lstrip(".").lower()
        return {
            "is_collection": False,
            "extractor": "gallery_dl",
            "platform": platform,
            "content_type": "gif" if ext == "gif" else "image",
            "title": str(first_meta.get("title") or first_meta.get("filename") or "Image"),
            "thumbnail_url": img_url,
            "formats": [
                {
                    "format_id": "original",
                    "ext": ext,
                    "quality_label": f"Original ({ext.upper()})",
                    "has_video": False,
                    "has_audio": False,
                    "media_url": img_url,
                }
            ],
        }

    items = []
    for idx, img_url in enumerate(job.data_urls, start=1):
        meta = job.data_meta[idx - 1] if idx - 1 < len(job.data_meta) else {}
        ext = str(meta.get("extension") or "jpg").lstrip(".").lower()
        items.append(
            {
                "index": idx,
                "url": img_url,
                "title": str(meta.get("title") or meta.get("filename") or f"Image {idx}"),
                "thumbnail_url": img_url,
                "ext": ext,
                "is_available": True,
            }
        )
    return {
        "is_collection": True,
        "extractor": "gallery_dl",
        "platform": platform,
        "content_type": "gallery",
        "title": str(first_meta.get("title") or f"{platform} Gallery ({len(items)} items)"),
        "thumbnail_url": job.data_urls[0],
        "items": items,
    }


def analyze_url_json(url: str) -> str:
    """Analyze URL with yt-dlp / gallery-dl and return JSON payload."""
    try:
        res = None
        last_err = None
        try:
            res = _try_ytdlp(url)
        except Exception as exc:
            last_err = str(exc)

        if res is None:
            try:
                res = _try_gallery_dl(url)
            except Exception as exc:
                last_err = str(exc)

        if res is None:
            return json.dumps({"ok": False, "fallback_direct": True, "error": last_err or ""})
        return json.dumps({"ok": True, "data": res})
    except Exception as exc:
        return json.dumps({"ok": False, "fallback_direct": True, "error": str(exc)})

