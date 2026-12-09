"""Exponential backoff with jitter and retry classification."""

import random

from universal_downloader.core.constants import DEFAULT_RETRY_BASE_DELAY, DEFAULT_RETRY_MAX_DELAY
from universal_downloader.core.exceptions import (
    ExpiredMediaURLError,
    NetworkDisconnectedError,
    RateLimitedError,
)


class RetryManager:
    """Computes bounded exponential backoff with jitter and retry eligibility."""

    def __init__(
        self,
        *,
        base_delay: float = DEFAULT_RETRY_BASE_DELAY,
        max_delay: float = DEFAULT_RETRY_MAX_DELAY,
    ) -> None:
        self._base_delay = base_delay
        self._max_delay = max_delay

    def compute_delay(self, attempt: int, exc: Exception | None = None) -> float:
        """Compute retry delay in seconds with jitter, honoring Retry-After if present."""
        if isinstance(exc, RateLimitedError) and exc.retry_after is not None:
            return min(max(0.5, exc.retry_after), self._max_delay)

        exp = self._base_delay * (2 ** max(0, attempt))
        jitter = random.uniform(0.0, self._base_delay * 0.5)
        return min(exp + jitter, self._max_delay)

    @staticmethod
    def is_network_outage(exc: Exception) -> bool:
        return isinstance(exc, NetworkDisconnectedError)

    @staticmethod
    def is_transient_retryable(exc: Exception) -> bool:
        return isinstance(
            exc, (NetworkDisconnectedError, RateLimitedError, ExpiredMediaURLError)
        )

