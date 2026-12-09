"""Network reachability probing for automatic interruption recovery."""

import asyncio
from urllib.parse import urlparse

import httpx

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.constants import NETWORK_CHECK_INTERVAL_SECONDS
from universal_downloader.utils.logging import get_logger

logger = get_logger("services.network")


class NetworkService:
    """Checks source reachability during WAITING_FOR_NETWORK recovery."""

    def __init__(
        self,
        config: ConfigManager,
        *,
        check_interval: float = NETWORK_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self._config = config
        self._check_interval = check_interval

    async def is_url_reachable(self, url: str) -> bool:
        """Return True if the target host/URL responds over TCP/HTTP."""
        parsed = urlparse(url)
        host = parsed.hostname
        if not host:
            return False

        settings = self._config.settings
        client_kwargs: dict[str, object] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(min(8.0, settings.connection_timeout)),
            "verify": True,
        }
        if settings.proxy_url:
            client_kwargs["proxy"] = settings.proxy_url

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
                resp = await client.head(url)
                # Any HTTP response (even 403/405/429) proves connectivity is back
                return resp.status_code > 0
        except httpx.HTTPError:
            return False

    async def wait_until_reachable(
        self,
        url: str,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> bool:
        """Sleep & probe periodically until reachable, paused, or cancelled."""
        attempt = 0
        while not cancel_event.is_set() and not pause_event.is_set():
            if await self.is_url_reachable(url):
                return True
            attempt += 1
            delay = min(self._check_interval * (1.25 ** min(attempt, 6)), 30.0)
            logger.debug("Network unreachable for %s; rechecking in %.1fs", url, delay)
            try:
                await asyncio.wait_for(
                    self._wait_for_either(cancel_event, pause_event),
                    timeout=delay,
                )
                return False
            except TimeoutError:
                continue
        return False

    @staticmethod
    async def _wait_for_either(e1: asyncio.Event, e2: asyncio.Event) -> None:
        t1 = asyncio.create_task(e1.wait())
        t2 = asyncio.create_task(e2.wait())
        try:
            _done, pending = await asyncio.wait(
                {t1, t2}, return_when=asyncio.FIRST_COMPLETED
            )
            for p in pending:
                p.cancel()
        except asyncio.CancelledError:
            t1.cancel()
            t2.cancel()
            raise

