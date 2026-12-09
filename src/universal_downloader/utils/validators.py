"""Strict URL, redirect, and header validation utilities."""

import ipaddress
import re
from urllib.parse import urlparse, urlunparse

from universal_downloader.core.exceptions import InvalidURLError

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_MAX_URL_LENGTH = 4096
_DOMAIN_PATTERN = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
)


def is_valid_http_url(raw_url: str, *, allow_localhost: bool = True) -> bool:
    """Return True if raw_url is a well-formed HTTP/HTTPS URL."""
    if not raw_url or not isinstance(raw_url, str):
        return False
    candidate = raw_url.strip()
    if not candidate or len(candidate) > _MAX_URL_LENGTH:
        return False
    if any(ch.isspace() for ch in candidate):
        return False

    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False

    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return False
    if not parsed.netloc or not parsed.hostname:
        return False

    host = parsed.hostname.strip("[]")
    if host.lower() == "localhost":
        return allow_localhost

    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass

    return bool(_DOMAIN_PATTERN.match(host))


def validate_and_normalize_url(raw_url: str, *, allow_localhost: bool = True) -> str:
    """Validate and normalize an HTTP/HTTPS URL, raising InvalidURLError if invalid."""
    if not isinstance(raw_url, str):
        raise InvalidURLError("Please provide a valid URL string.")

    cleaned = raw_url.strip()
    if not cleaned:
        raise InvalidURLError("Please enter a URL to analyze.")

    # Support bare domain links cautiously only if not ambiguous; require scheme if missing?
    # Better to require explicit scheme or reject plain search text cleanly.
    if not is_valid_http_url(cleaned, allow_localhost=allow_localhost):
        raise InvalidURLError(
            "The link does not appear to be a valid HTTP or HTTPS URL.",
            details=f"Rejected URL input of length {len(cleaned)}",
        )

    parsed = urlparse(cleaned)
    normalized = urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            parsed.path or "/",
            parsed.params,
            parsed.query,
            "",  # drop fragment for canonical media/file requests
        )
    )
    return normalized


def validate_redirect_url(target_url: str) -> bool:
    """Validate HTTP redirect targets to prevent scheme downgrade/SSRF schemes like file://."""
    return is_valid_http_url(target_url, allow_localhost=True)


def extract_domain(url: str) -> str:
    """Extract lowercase hostname without leading www."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host

