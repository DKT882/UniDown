"""Shared helpers for cleaning and extracting public Instagram posts and carousels."""

import html as html_lib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

_IG_POST_RE = re.compile(
    r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([^/?#]+)",
    re.IGNORECASE,
)
_SJS_RE = re.compile(r"<script\b[^>]*\bdata-sjs[^>]*>(\{.+?\})</script>", re.DOTALL)
_DROPPED_IG_QUERY_KEYS = frozenset({"knvt", "igsh", "igshid", "fbclid"})


@dataclass(slots=True)
class InstagramMediaItem:
    """Normalized single photo or video discovered in an Instagram post."""

    url: str
    media_type: str  # "image" | "video"
    ext: str
    thumbnail_url: str | None = None
    title: str = ""


@dataclass(slots=True)
class InstagramExtractedPost:
    """Normalized Instagram single post or carousel extraction result."""

    title: str
    uploader: str | None
    thumbnail_url: str | None
    items: list[InstagramMediaItem]


def is_instagram_url(url: str) -> bool:
    """Return True if URL targets an Instagram host."""
    host = urlparse(url).netloc.lower()
    return host == "instagram.com" or host.endswith(".instagram.com") or host == "instagr.am"


def extract_instagram_slug(url: str) -> str | None:
    """Extract post/reel shortcode from an Instagram URL."""
    m = _IG_POST_RE.search(url)
    return m.group(1) if m else None


def clean_instagram_url(url: str) -> str:
    """Strip tracking query params (knvt, igsh, utm_*) while preserving img_index."""
    if not is_instagram_url(url):
        return url
    parsed = urlparse(url)
    path = re.sub(r"/reels/([^/]+)", r"/reel/\1", parsed.path, flags=re.IGNORECASE)
    kept_q = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _DROPPED_IG_QUERY_KEYS and not k.lower().startswith("utm_")
    ]
    return urlunparse(parsed._replace(path=path, query=urlencode(kept_q)))


def _infer_ext(media_url: str, media_type: str) -> str:
    ext = Path(unquote(urlparse(media_url).path)).suffix.lstrip(".").lower()
    if media_type == "video":
        return ext if ext in {"mp4", "mov", "webm"} else "mp4"
    return ext if ext in {"jpg", "jpeg", "png", "webp", "gif"} else "jpg"


def _best_candidate_url(node: dict[str, Any], key: str) -> str | None:
    cands = node.get(key)
    if not isinstance(cands, list) or not cands:
        return None
    best_url: str | None = None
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


def _extract_item_from_node(
    node: dict[str, Any], uploader: str | None, idx: int
) -> InstagramMediaItem | None:
    if not isinstance(node, dict):
        return None
    # Video item
    vid_url = node.get("video_url") or _best_candidate_url(node, "video_versions")
    img_versions = (
        node.get("image_versions2") if isinstance(node.get("image_versions2"), dict) else {}
    )
    img_url = (
        node.get("display_url")
        or _best_candidate_url(img_versions, "candidates")
        or _best_candidate_url(node, "display_resources")
    )
    is_vid = bool(vid_url) or node.get("is_video") is True or node.get("media_type") == 2
    if is_vid and isinstance(vid_url, str) and vid_url.startswith("http"):
        thumb = img_url if isinstance(img_url, str) and img_url.startswith("http") else None
        return InstagramMediaItem(
            url=vid_url,
            media_type="video",
            ext=_infer_ext(vid_url, "video"),
            thumbnail_url=thumb,
            title=f"Video {idx} - {uploader}" if uploader else f"Video {idx}",
        )
    if isinstance(img_url, str) and img_url.startswith("http"):
        return InstagramMediaItem(
            url=img_url,
            media_type="image",
            ext=_infer_ext(img_url, "image"),
            thumbnail_url=img_url,
            title=f"Photo {idx} - {uploader}" if uploader else f"Photo {idx}",
        )
    return None


def _find_media_dict(obj: Any) -> dict[str, Any] | None:
    """Recursively locate xig_polaris_media / if_not_gated_logged_out / shortcode_media."""
    if isinstance(obj, dict):
        if "if_not_gated_logged_out" in obj and isinstance(obj["if_not_gated_logged_out"], dict):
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
        if (
            isinstance(obj.get("items"), list)
            and obj["items"]
            and isinstance(obj["items"][0], dict)
        ):
            first = obj["items"][0]
            if any(k in first for k in ("carousel_media", "image_versions2", "video_versions")):
                return first
        for v in obj.values():
            found = _find_media_dict(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for elem in obj:
            found = _find_media_dict(elem)
            if found is not None:
                return found
    return None


def extract_media_from_instagram_payload(
    payload: Any, source_url: str = ""
) -> InstagramExtractedPost | None:
    """Normalize raw Instagram GraphQL or embedded JSON payload into items."""
    media = _find_media_dict(payload)
    if not media:
        return None

    user_node = media.get("user") or media.get("owner") or {}
    uploader = None
    if isinstance(user_node, dict):
        uploader = user_node.get("username") or user_node.get("full_name")
        if uploader is not None:
            uploader = str(uploader)

    raw_children: list[dict[str, Any]] = []
    if isinstance(media.get("carousel_media"), list):
        raw_children = [c for c in media["carousel_media"] if isinstance(c, dict)]
    elif isinstance(media.get("edge_sidecar_to_children"), dict):
        edges = media["edge_sidecar_to_children"].get("edges") or []
        raw_children = [
            e["node"] for e in edges if isinstance(e, dict) and isinstance(e.get("node"), dict)
        ]

    items: list[InstagramMediaItem] = []
    if raw_children:
        for idx, child in enumerate(raw_children, start=1):
            parsed = _extract_item_from_node(child, uploader, idx)
            if parsed is not None:
                items.append(parsed)
    else:
        single = _extract_item_from_node(media, uploader, 1)
        if single is not None:
            items.append(single)

    if not items:
        return None

    caption_node = media.get("caption")
    caption_text = caption_node.get("text") if isinstance(caption_node, dict) else None
    if not caption_text and isinstance(media.get("edge_media_to_caption"), dict):
        edges = media["edge_media_to_caption"].get("edges") or []
        if edges and isinstance(edges[0], dict) and isinstance(edges[0].get("node"), dict):
            caption_text = edges[0]["node"].get("text")

    default_title = f"Post by {uploader}" if uploader else "Instagram Post"
    title = str(caption_text).splitlines()[0][:120].strip() if caption_text else default_title
    if not title:
        title = default_title

    return InstagramExtractedPost(
        title=title,
        uploader=uploader,
        thumbnail_url=items[0].thumbnail_url,
        items=items,
    )


def extract_media_from_instagram_html(
    raw_html: str, source_url: str = ""
) -> InstagramExtractedPost | None:
    """Extract Instagram media from data-sjs SSR scripts or embed HTML."""
    for m in _SJS_RE.finditer(raw_html):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        post = extract_media_from_instagram_payload(data, source_url)
        if post is not None:
            return post

    gql_match = re.search(r'"gql_data"\s*:\s*(\{.+?\})\s*,\s*"[a-zA-Z0-9_]+"', raw_html, re.DOTALL)
    if gql_match:
        try:
            gql_obj = json.loads(gql_match.group(1))
            post = extract_media_from_instagram_payload(gql_obj, source_url)
            if post is not None:
                return post
        except Exception:
            pass

    # Look for video_url / display_url tokens inside escaped embed JSON
    unescaped = raw_html.replace(r"\/", "/").replace(r"\u0026", "&")
    vid_urls = list(dict.fromkeys(re.findall(r'"video_url"\s*:\s*"(https?://[^"]+)"', unescaped)))
    disp_urls = list(
        dict.fromkeys(
            u
            for u in re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', unescaped)
            if "profile_pic" not in u and "/s150x150/" not in u and "/s320x320/" not in u
        )
    )
    items: list[InstagramMediaItem] = []
    idx = 1
    for vu in vid_urls:
        v_clean = html_lib.unescape(vu)
        items.append(
            InstagramMediaItem(
                url=v_clean,
                media_type="video",
                ext=_infer_ext(v_clean, "video"),
                thumbnail_url=html_lib.unescape(disp_urls[0]) if disp_urls else None,
                title=f"Video {idx}",
            )
        )
        idx += 1
    for du in disp_urls:
        d_clean = html_lib.unescape(du)
        items.append(
            InstagramMediaItem(
                url=d_clean,
                media_type="image",
                ext=_infer_ext(d_clean, "image"),
                thumbnail_url=d_clean,
                title=f"Photo {idx}",
            )
        )
        idx += 1

    # Last-resort embed image tag
    if not items:
        img_m = re.search(
            r'<img[^>]+class="[^"]*EmbeddedMediaImage[^"]*"[^>]+src="([^"]+)"', raw_html
        )
        if img_m:
            img_u = html_lib.unescape(img_m.group(1))
            items.append(
                InstagramMediaItem(
                    url=img_u,
                    media_type="image",
                    ext=_infer_ext(img_u, "image"),
                    thumbnail_url=img_u,
                    title="Instagram Photo",
                )
            )

    if not items:
        return None

    return InstagramExtractedPost(
        title="Instagram Post",
        uploader=None,
        thumbnail_url=items[0].thumbnail_url,
        items=items,
    )
