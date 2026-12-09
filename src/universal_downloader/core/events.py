"""Thread-safe typed event bus decoupling engine events from the GUI."""

import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from universal_downloader.core.constants import DownloadStatus
from universal_downloader.utils.logging import get_logger

logger = get_logger("events")


@dataclass(slots=True, frozen=True)
class TaskAddedEvent:
    task_id: str


@dataclass(slots=True, frozen=True)
class TaskUpdatedEvent:
    task_id: str
    status: DownloadStatus
    downloaded_bytes: int
    total_bytes: int | None
    progress_percent: float
    speed_bps: float
    eta_seconds: int | None
    active_connections: int
    status_note: str | None = None
    error_message: str | None = None
    error_details: str | None = None


@dataclass(slots=True, frozen=True)
class TaskRemovedEvent:
    task_id: str


@dataclass(slots=True, frozen=True)
class QueueOrderChangedEvent:
    task_ids: list[str] = field(default_factory=list)


@dataclass(slots=True, frozen=True)
class NotificationEvent:
    title: str
    message: str
    level: str = "info"  # info | warning | error | success


@dataclass(slots=True, frozen=True)
class SettingsChangedEvent:
    changed_keys: tuple[str, ...] = ()


EventHandler = Callable[[Any], None]


class EventBus:
    """Simple synchronous publish/subscribe bus safe to emit from any thread."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[type[Any], list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_type: type[Any], handler: EventHandler) -> Callable[[], None]:
        """Register a callback for an event type and return an unsubscribe callable."""
        with self._lock:
            self._subscribers[event_type].append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._subscribers.get(event_type)
                if handlers and handler in handlers:
                    handlers.remove(handler)

        return unsubscribe

    def publish(self, event: Any) -> None:
        """Dispatch an event to all subscribers without crashing the emitter."""
        with self._lock:
            handlers = list(self._subscribers.get(type(event), ()))
        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:
                logger.exception("Event handler error for %s: %s", type(event).__name__, exc)

