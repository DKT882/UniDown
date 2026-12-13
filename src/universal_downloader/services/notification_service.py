"""Notification logging/dispatch helper respecting user settings."""

from universal_downloader.core.config import ConfigManager
from universal_downloader.core.events import EventBus, NotificationEvent
from universal_downloader.utils.logging import get_logger

logger = get_logger("services.notifications")


class NotificationService:
    """Publishes user-visible notifications when enabled in settings."""

    def __init__(self, config: ConfigManager, event_bus: EventBus) -> None:
        self._config = config
        self._event_bus = event_bus

    def notify(self, title: str, message: str, *, level: str = "info") -> None:
        if not self._config.settings.desktop_notifications:
            return
        logger.debug("Notification [%s]: %s - %s", level, title, message)
        self._event_bus.publish(NotificationEvent(title=title, message=message, level=level))

    def notify_completed(self, filename: str) -> None:
        s = self._config.settings
        if s.desktop_notifications and s.notify_on_complete:
            self.notify("Download Complete", filename, level="success")

    def notify_failed(self, title: str, reason: str) -> None:
        s = self._config.settings
        if s.desktop_notifications and s.notify_on_failed:
            self.notify("Download Failed", f"{title}: {reason}", level="error")

