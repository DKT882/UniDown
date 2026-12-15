"""Unit and integration tests for Phase 2 content extraction and metadata normalization."""

import asyncio
import contextlib
import importlib.util
import json
from pathlib import Path

import pytest
from tests.fixtures.http_server import LocalTestHttpServer, ServerRoute

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import ContentType
from universal_downloader.core.exceptions import (
    AnalysisCancelledError,
    RestrictedContentError,
    UnsupportedURLError,
)
from universal_downloader.database.repositories import SettingsRepository
from universal_downloader.extractors.direct_extractor import DirectHttpExtractor
from universal_downloader.extractors.gallery_extractor import GalleryDlExtractor
from universal_downloader.extractors.registry import ExtractorRegistry
from universal_downloader.extractors.webpage_extractor import WebPageExtractor
from universal_downloader.extractors.yt_dlp_extractor import YtDlpExtractor
from universal_downloader.services.analysis_service import AnalysisService


@pytest.mark.asyncio
async def test_direct_http_extractor_detects_pdf_and_range_metadata() -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        payload = b"%PDF-1.7\n" + b"0" * 4096
        url = server.add_route(
            "/docs/manual.pdf",
            ServerRoute(
                content=payload,
                content_type="application/pdf",
                supports_range=True,
                content_disposition='attachment; filename="../../User Guide.pdf"',
            ),
        )
        extractor = DirectHttpExtractor()
        result = await extractor.analyze(url)
        assert not result.is_collection
        assert result.media is not None
        assert result.media.content_type == ContentType.DOCUMENT
        assert result.media.filename_hint == "User Guide.pdf"
        assert result.media.supports_range is True
        assert result.media.content_length == len(payload)
        assert result.media.formats[0].ext == "pdf"
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_direct_http_extractor_head_fallback_and_html_rejection() -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        archive_url = server.add_route(
            "/files/release.zip",
            ServerRoute(
                content=b"PK\x03\x04" + b"x" * 1024,
                content_type="application/zip",
                supports_range=True,
                reject_head=True,
            ),
        )
        html_url = server.add_route(
            "/webpage",
            ServerRoute(content=b"<html><body>Hello</body></html>", content_type="text/html"),
        )
        extractor = DirectHttpExtractor()
        result = await extractor.analyze(archive_url)
        assert result.media is not None
        assert result.media.content_type == ContentType.ARCHIVE
        assert result.media.supports_range is True

        with pytest.raises(UnsupportedURLError):
            await extractor.analyze(html_url)
    finally:
        await server.stop()


def test_yt_dlp_normalization_does_not_fabricate_formats() -> None:
    extractor = YtDlpExtractor()
    raw_info = {
        "id": "abc123",
        "title": "Sample Video",
        "extractor_key": "Youtube",
        "uploader": "Test Channel",
        "duration": 125.0,
        "thumbnail": "https://img.example.com/thumb.jpg",
        "ext": "mp4",
        "formats": [
            {
                "format_id": "137",
                "ext": "mp4",
                "width": 1920,
                "height": 1080,
                "fps": 60,
                "vcodec": "avc1.640028",
                "acodec": "none",
                "vbr": 4200,
                "filesize": 52_000_000,
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128,
                "filesize_approx": 2_000_000,
            },
        ],
        "subtitles": {
            "en": [{"ext": "vtt", "name": "English", "url": "https://example.com/en.vtt"}]
        },
        "automatic_captions": {
            "es": [{"ext": "vtt", "name": "Spanish", "url": "https://example.com/es.vtt"}]
        },
    }
    res = extractor.normalize_info("https://www.youtube.com/watch?v=abc123", raw_info)
    assert not res.is_collection
    assert res.media is not None
    assert res.media.content_type == ContentType.SINGLE_VIDEO
    assert res.media.available_resolutions == ["1080p"]  # Only real format height
    assert len(res.media.formats) == 2
    assert res.media.formats[0].filesize_is_estimate is False
    assert res.media.formats[1].filesize_is_estimate is True
    assert res.media.has_subtitles
    assert res.media.has_auto_captions


def test_yt_dlp_playlist_normalization_handles_unavailable_items() -> None:
    extractor = YtDlpExtractor()
    raw_playlist = {
        "_type": "playlist",
        "title": "Demo Playlist",
        "extractor_key": "YoutubeTab",
        "uploader": "Curator",
        "entries": [
            {
                "id": "v1",
                "title": "Available Clip",
                "webpage_url": "https://www.youtube.com/watch?v=v1",
                "duration": 60,
                "thumbnail": "https://img.example.com/v1.jpg",
            },
            None,  # Unavailable / deleted video
            {
                "id": "v3",
                "title": "Members Video",
                "webpage_url": "https://www.youtube.com/watch?v=v3",
                "availability": "subscriber_only",
            },
        ],
    }
    res = extractor.normalize_info("https://www.youtube.com/playlist?list=PL1", raw_playlist)
    assert res.is_collection
    assert res.playlist is not None
    assert res.playlist.content_type == ContentType.PLAYLIST
    assert res.playlist.item_count == 3
    assert res.playlist.items[0].is_available is True
    assert res.playlist.items[1].is_available is False
    assert res.playlist.items[2].is_available is False


def test_gallery_dl_normalization_single_and_collection() -> None:
    extractor = GalleryDlExtractor()
    single = extractor.normalize_results(
        "https://example.com/p/1",
        ["https://cdn.example.com/pic1.png"],
        [{"category": "pinterest", "title": "Wallpaper", "extension": "png"}],
        [],
    )
    assert not single.is_collection
    assert single.media is not None
    assert single.media.content_type == ContentType.SINGLE_IMAGE

    gallery = extractor.normalize_results(
        "https://example.com/gallery/2",
        ["https://cdn.example.com/1.jpg", "https://cdn.example.com/2.gif"],
        [{"category": "reddit", "title": "Album"}, {"category": "reddit", "extension": "gif"}],
        [],
    )
    assert gallery.is_collection
    assert gallery.playlist is not None
    assert gallery.playlist.content_type == ContentType.GALLERY
    assert gallery.playlist.item_count == 2
    assert gallery.playlist.items[1].metadata is not None
    assert gallery.playlist.items[1].metadata.content_type == ContentType.GIF


def test_yt_dlp_error_mapping_blocks_drm_and_private() -> None:
    err = YtDlpExtractor._map_ydl_error("ERROR: This video is DRM protected.")
    assert isinstance(err, RestrictedContentError)
    err2 = YtDlpExtractor._map_ydl_error("ERROR: Sign in to confirm your age or private video")
    assert isinstance(err2, RestrictedContentError)


@pytest.mark.asyncio
async def test_analysis_service_deduplicates_and_cancels(
    settings_repo: SettingsRepository, tmp_path: Path
) -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        route = ServerRoute(
            content=b"data" * 512,
            content_type="application/octet-stream",
            delay_per_chunk_s=0.0,
        )
        url = server.add_route("/file.bin", route)
        cfg = ConfigManager(settings_repo)
        cfg.update(cfg.settings.model_copy(update={"default_download_dir": str(tmp_path)}))

        service = AnalysisService(ExtractorRegistry(), cfg)
        res1, res2 = await asyncio.gather(service.analyze(url), service.analyze(url))
        assert res1.media is not None and res2.media is not None
        assert route.requests_seen == 1  # Deduplicated concurrent request

        # Verify cancellation works cleanly
        slow_task = asyncio.create_task(service.analyze(url))
        service.cancel(url)
        with contextlib.suppress(AnalysisCancelledError):
            await slow_task
    finally:
        await server.stop()


def test_android_extractor_produces_video_audio_audio_only_and_video_only() -> None:
    mod_path = (
        Path(__file__).resolve().parents[2]
        / "mobile"
        / "android"
        / "app"
        / "src"
        / "main"
        / "python"
        / "android_extractor.py"
    )
    spec = importlib.util.spec_from_file_location("android_extractor", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    raw_info = {
        "title": "Sample 4K Clip",
        "duration": 60,
        "formats": [
            {
                "format_id": "18",
                "ext": "mp4",
                "height": 360,
                "vcodec": "avc1",
                "acodec": "mp4a.40.2",
                "filesize": 4_000_000,
                "url": "https://cdn.example.com/360_av.mp4",
            },
            {
                "format_id": "137",
                "ext": "mp4",
                "height": 1080,
                "fps": 60,
                "vcodec": "avc1.640028",
                "acodec": "none",
                "filesize": 40_000_000,
                "url": "https://cdn.example.com/1080_v.mp4",
            },
            {
                "format_id": "313",
                "ext": "webm",
                "height": 2160,
                "fps": 60,
                "vcodec": "vp9",
                "acodec": "none",
                "filesize": 90_000_000,
                "url": "https://cdn.example.com/2160_v.webm",
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128,
                "filesize": 1_500_000,
                "url": "https://cdn.example.com/audio.m4a",
            },
            {
                "format_id": "251",
                "ext": "webm",
                "vcodec": "none",
                "acodec": "opus",
                "abr": 160,
                "filesize": 1_800_000,
                "url": "https://cdn.example.com/audio.webm",
            },
        ],
    }
    res = mod._normalize_ytdlp_media("https://youtube.com/watch?v=1", raw_info, "Youtube")
    cats = {f["category"] for f in res["formats"]}
    assert cats == {"video_audio", "audio", "video_only"}
    va = [f for f in res["formats"] if f["category"] == "video_audio"]
    assert any(f["resolution"] == "2160p" and f["audio_media_url"] for f in va)
    assert any(f["resolution"] == "1080p" and f["audio_media_url"] for f in va)
    assert any(f["resolution"] == "360p" and f["audio_media_url"] is None for f in va)


@pytest.mark.asyncio
async def test_webpage_extractor_discovers_pdfs_and_multi_file_pages() -> None:
    server = LocalTestHttpServer()
    await server.start()
    try:
        pdf_url = server.add_route(
            "/papers/paper.pdf",
            ServerRoute(content=b"%PDF-1.7\n" + b"a" * 512, content_type="application/pdf"),
        )
        zip_url = server.add_route(
            "/releases/app.zip",
            ServerRoute(content=b"PK\x03\x04" + b"b" * 512, content_type="application/zip"),
        )
        single_pdf_page = server.add_route(
            "/abs/2301",
            ServerRoute(
                content=(
                    f"<html><head><title>Research Paper</title>"
                    f'<meta name="citation_pdf_url" content="{pdf_url}">'
                    f"</head><body>Abstract</body></html>"
                ).encode(),
                content_type="text/html",
            ),
        )
        multi_file_page = server.add_route(
            "/downloads",
            ServerRoute(
                content=(
                    f"<html><head><title>Downloads</title></head><body>"
                    f'<a href="{pdf_url}">Manual PDF</a>'
                    f'<a href="{zip_url}">App Zip</a>'
                    f"</body></html>"
                ).encode(),
                content_type="text/html",
            ),
        )

        extractor = WebPageExtractor()
        res_single = await extractor.analyze(single_pdf_page)
        assert not res_single.is_collection
        assert res_single.media is not None
        assert res_single.media.content_type == ContentType.DOCUMENT
        assert res_single.media.direct_url == pdf_url

        res_multi = await extractor.analyze(multi_file_page)
        assert res_multi.is_collection
        assert res_multi.playlist is not None
        assert res_multi.playlist.item_count == 2
    finally:
        await server.stop()


def test_yt_dlp_all_unavailable_carousel_triggers_fallback() -> None:
    from universal_downloader.core.exceptions import ContentUnavailableError

    extractor = YtDlpExtractor()
    raw_instagram_none = {
        "_type": "playlist",
        "title": "Post by user",
        "extractor_key": "Instagram",
        "entries": [None, None, None],
    }
    with pytest.raises(ContentUnavailableError):
        extractor.normalize_info("https://www.instagram.com/p/C123/", raw_instagram_none)


def test_registry_prioritizes_gallery_dl_for_carousels(tmp_path: Path) -> None:
    reg = ExtractorRegistry()
    # Non-Instagram image galleries still try gallery_dl first
    ordered_reddit = reg._order_candidates("https://www.reddit.com/r/pics/gallery/abc/")
    assert ordered_reddit[0].name == "gallery_dl"

    # Without cookies, Instagram tries yt_dlp first (supports anonymous GraphQL/SSR)
    ordered_ig = reg._order_candidates("https://www.instagram.com/p/C123456/")
    assert ordered_ig[0].name == "yt_dlp"

    # With cookies, Instagram tries gallery_dl first
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    ordered_ig_auth = reg._order_candidates(
        "https://www.instagram.com/p/C123456/", cookies_file=str(cookies)
    )
    assert ordered_ig_auth[0].name == "gallery_dl"


def test_yt_dlp_normalizes_instagram_photo_carousel_and_single_photo() -> None:
    extractor = YtDlpExtractor()
    raw_carousel = {
        "_type": "playlist",
        "title": "Post by creator",
        "extractor_key": "Instagram",
        "entries": [
            {
                "id": "p1",
                "title": "Video by creator",
                "channel": "creator",
                "webpage_url": "https://www.instagram.com/p/ABC/",
                "formats": [],
                "thumbnails": [
                    {"url": "https://cdn.example.com/p1_s150.jpg"},
                    {"url": "https://cdn.example.com/p1_full.jpg"},
                ],
            },
            {
                "id": "p2",
                "title": "Video by creator",
                "channel": "creator",
                "webpage_url": "https://www.instagram.com/p/ABC/",
                "formats": [
                    {
                        "format_id": "dash-1",
                        "ext": "mp4",
                        "height": 1080,
                        "vcodec": "avc1",
                        "acodec": "mp4a.40.2",
                        "url": "https://cdn.example.com/p2_vid.mp4",
                    }
                ],
                "thumbnails": [{"url": "https://cdn.example.com/p2_thumb.jpg"}],
            },
        ],
    }
    res_mixed = extractor.normalize_info("https://www.instagram.com/p/ABC/", raw_carousel)
    assert res_mixed.is_collection
    assert res_mixed.playlist is not None
    assert res_mixed.playlist.item_count == 2
    assert res_mixed.playlist.items[0].url == "https://cdn.example.com/p1_full.jpg"
    assert res_mixed.playlist.items[0].metadata is not None
    assert res_mixed.playlist.items[0].metadata.content_type == ContentType.SINGLE_IMAGE
    assert res_mixed.playlist.items[1].metadata is not None
    assert res_mixed.playlist.items[1].metadata.content_type == ContentType.SINGLE_VIDEO

    # Photo-only carousel -> classified as GALLERY
    raw_photos_only = {
        "_type": "playlist",
        "title": "Post by creator",
        "extractor_key": "Instagram",
        "entries": [raw_carousel["entries"][0]],
    }
    res_gallery = extractor.normalize_info("https://www.instagram.com/p/ABC/", raw_photos_only)
    assert res_gallery.playlist is not None
    assert res_gallery.playlist.content_type == ContentType.GALLERY

    # Single photo Instagram post -> SINGLE_IMAGE
    res_single = extractor.normalize_info(
        "https://www.instagram.com/p/SINGLE/",
        {
            "id": "SINGLE",
            "title": "Video by creator",
            "channel": "creator",
            "extractor_key": "Instagram",
            "formats": [],
            "thumbnails": [{"url": "https://cdn.example.com/single_full.jpg"}],
        },
    )
    assert not res_single.is_collection
    assert res_single.media is not None
    assert res_single.media.content_type == ContentType.SINGLE_IMAGE
    assert res_single.media.direct_url == "https://cdn.example.com/single_full.jpg"


def test_instagram_url_cleaning_and_slug_extraction() -> None:
    from universal_downloader.extractors.instagram_utils import (
        clean_instagram_url,
        extract_instagram_slug,
    )

    cleaned = clean_instagram_url(
        "https://www.instagram.com/p/Db3ba20lZ8U/?knvt=d&igsh=abc&img_index=2&utm_source=ig"
    )
    assert cleaned == "https://www.instagram.com/p/Db3ba20lZ8U/?img_index=2"
    assert clean_instagram_url("https://www.instagram.com/reels/XYZ123/?igsh=foo") == (
        "https://www.instagram.com/reel/XYZ123/"
    )
    assert extract_instagram_slug(cleaned) == "Db3ba20lZ8U"


def test_instagram_html_and_webview_payload_extraction() -> None:
    from universal_downloader.extractors.instagram_utils import extract_media_from_instagram_html

    polaris_obj = {
        "require": [
            [
                "ScheduledServerJS",
                "handle",
                None,
                [
                    {
                        "__bbox": {
                            "result": {
                                "data": {
                                    "xig_polaris_media": {
                                        "if_not_gated_logged_out": {
                                            "user": {"username": "mclalan_"},
                                            "caption": {"text": "Carousel caption"},
                                            "carousel_media": [
                                                {
                                                    "media_type": 1,
                                                    "image_versions2": {
                                                        "candidates": [
                                                            {
                                                                "width": 1080,
                                                                "height": 1350,
                                                                "url": "https://cdn.example.com/slide1.jpg",
                                                            }
                                                        ]
                                                    },
                                                },
                                                {
                                                    "media_type": 2,
                                                    "video_versions": [
                                                        {
                                                            "width": 1080,
                                                            "height": 1920,
                                                            "url": "https://cdn.example.com/slide2.mp4",
                                                        }
                                                    ],
                                                    "image_versions2": {
                                                        "candidates": [
                                                            {
                                                                "width": 1080,
                                                                "height": 1920,
                                                                "url": "https://cdn.example.com/slide2_thumb.jpg",
                                                            }
                                                        ]
                                                    },
                                                },
                                            ],
                                        }
                                    }
                                }
                            }
                        }
                    }
                ],
            ]
        ]
    }
    html = (
        f'<html><script type="application/json" data-sjs>{json.dumps(polaris_obj)}</script></html>'
    )
    post = extract_media_from_instagram_html(html, "https://www.instagram.com/p/Db3ba20lZ8U/")
    assert post is not None
    assert post.uploader == "mclalan_"
    assert post.title == "Carousel caption"
    assert len(post.items) == 2
    assert (
        post.items[0].media_type == "image"
        and post.items[0].url == "https://cdn.example.com/slide1.jpg"
    )
    assert (
        post.items[1].media_type == "video"
        and post.items[1].url == "https://cdn.example.com/slide2.mp4"
    )

    mod_path = (
        Path(__file__).resolve().parents[2]
        / "mobile"
        / "android"
        / "app"
        / "src"
        / "main"
        / "python"
        / "android_extractor.py"
    )
    spec = importlib.util.spec_from_file_location("android_extractor", mod_path)
    assert spec is not None and spec.loader is not None
    ae = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ae)

    wv_json = json.dumps({"sjs": [json.dumps(polaris_obj)], "dom_media": []})
    parsed = json.loads(
        ae.parse_instagram_webview_payload_json("https://www.instagram.com/p/Db3ba20lZ8U/", wv_json)
    )
    assert parsed["ok"] is True
    assert parsed["data"]["is_collection"] is True
    assert parsed["data"]["content_type"] == "mixed_carousel"
    assert len(parsed["data"]["items"]) == 2
