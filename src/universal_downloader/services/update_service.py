"""Lightweight GitHub Releases update checker."""

import re
from dataclasses import dataclass

import httpx

from universal_downloader.core.constants import (
    APP_NAME,
    APP_VERSION,
    GITHUB_LATEST_RELEASE_API,
    GITHUB_RELEASES_PAGE_URL,
)

_NUM_RE = re.compile(r"\d+")


@dataclass(slots=True)
class UpdateInfo:
    """Result of checking GitHub Releases for a newer version."""

    current_version: str
    latest_version: str
    release_url: str
    release_name: str
    has_update: bool
    notes: str = ""


def parse_version(raw: str) -> tuple[int, ...]:
    """Extract numeric version tuple (e.g. 'v1.0.07' -> (1, 0, 7))."""
    parts = [int(m) for m in _NUM_RE.findall(raw)]
    return tuple(parts) if parts else (0,)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True if latest semantic/numeric version is strictly newer than current."""
    lat = list(parse_version(latest))
    cur = list(parse_version(current))
    width = max(len(lat), len(cur))
    lat.extend([0] * (width - len(lat)))
    cur.extend([0] * (width - len(cur)))
    return tuple(lat) > tuple(cur)


async def check_for_updates(
    *,
    proxy_url: str = "",
    timeout: float = 10.0,
    api_url: str = GITHUB_LATEST_RELEASE_API,
    current_version: str = APP_VERSION,
) -> UpdateInfo:
    """Fetch latest GitHub release metadata asynchronously."""
    kwargs: dict[str, object] = {
        "follow_redirects": True,
        "timeout": httpx.Timeout(timeout),
        "verify": True,
        "headers": {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{current_version}",
        },
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url

    async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
        resp = await client.get(api_url)
        resp.raise_for_status()
        payload = resp.json()

    tag = str(payload.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or current_version
    release_url = str(payload.get("html_url") or GITHUB_RELEASES_PAGE_URL)
    release_name = str(payload.get("name") or f"v{latest}")
    notes = str(payload.get("body") or "")

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest,
        release_url=release_url,
        release_name=release_name,
        has_update=is_newer_version(latest, current_version),
        notes=notes,
    )
