"""Embedded Python extractor for Android (Chaquopy) using yt-dlp and gallery-dl."""

import json
import os
from urllib.parse import urlparse

import certifi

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


def _clean_headers(raw_headers):
    if not isinstance(raw_headers, dict):
        return {}
    return {str(k): str(v) for k, v in raw_headers.items() if v is not None}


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
        "category": category,  # video_audio | audio | video_only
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


def _normalize_ytdlp_media(url, info, platform):
    raw_formats = list(info.get("formats") or [])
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
        # Skip non-HTTP manifests like m3u8/mpd that raw HTTP range downloader cannot fetch directly
        # unless there are no direct HTTP streams; still keep https/http direct media URLs first.
        if not media_url or (not has_video and not has_audio):
            continue
        if ext == "mhtml" or "m3u8" in protocol or "dash" in protocol:
            if not media_url.startswith("http"):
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

    # Filter out manifest-only entries if direct HTTP streams exist
    if any(not s["is_manifest"] for s in video_only_streams):
        video_only_streams = [s for s in video_only_streams if not s["is_manifest"]]
    if any(not s["is_manifest"] for s in audio_only_streams):
        audio_only_streams = [s for s in audio_only_streams if not s["is_manifest"]]
    if any(not s["is_manifest"] for s in combined_streams):
        combined_streams = [s for s in combined_streams if not s["is_manifest"]]

    # Sort streams highest quality first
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

    # Find best compatible audio streams for Android native MediaMuxer:
    # - MPEG_4 muxer accepts AAC (m4a / mp4a)
    # - WEBM muxer accepts Opus/Vorbis (webm)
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
    # 1. Add native combined Video+Audio streams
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

    # 2. Pair Video-only streams with compatible Audio-only streams via Android MediaMuxer
    for v in video_only_streams:
        vc_lower = (v["vcodec"] or "").lower()
        paired_audio = None
        mux_fmt = None

        if v["ext"] == "mp4" and best_aac_audio is not None:
            # Prefer avc1/hvc1 for universal MediaMuxer MPEG_4 support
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

    # Sort Video+Audio highest resolution first, preferring MP4/H264 at equal heights
    video_audio_options.sort(
        key=lambda o: (
            o["height"] or 0,
            1 if o["ext"] == "mp4" else 0,
            1 if (o["vcodec"] or "").startswith(("avc1", "h264")) else 0,
            o["fps"] or 0.0,
        ),
        reverse=True,
    )

    # 3. Audio-only options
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

    # 4. Video-only (no audio) options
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
        "uploader": info.get("uploader") or info.get("channel"),
        "duration_seconds": _safe_float(info.get("duration")),
        "thumbnail_url": _pick_thumbnail(info),
        "formats": all_formats,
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
                _build_format_entry(
                    format_id="original",
                    ext=ext,
                    quality_label=f"Original ({ext.upper()})",
                    category="original",
                    media_url=img_url,
                )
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
