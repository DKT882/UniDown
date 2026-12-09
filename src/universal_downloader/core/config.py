"""Configuration manager backed by SQLite settings repository."""

from pathlib import Path

from universal_downloader.core.events import EventBus, SettingsChangedEvent
from universal_downloader.database.repositories import SettingsRepository
from universal_downloader.models.settings import AppSettings
from universal_downloader.utils.logging import get_logger

logger = get_logger("config")


class ConfigManager:
    """Loads, validates, caches, and persists AppSettings."""

    def __init__(self, repo: SettingsRepository, event_bus: EventBus | None = None) -> None:
        self._repo = repo
        self._event_bus = event_bus
        self._settings = self._load_initial()

    def _load_initial(self) -> AppSettings:
        stored = self._repo.load_all()
        if not stored:
            defaults = AppSettings()
            self._ensure_directories(defaults)
            return defaults
        try:
            settings = AppSettings.model_validate(stored)
        except Exception as exc:
            logger.warning("Invalid persisted settings found, falling back to defaults: %s", exc)
            settings = AppSettings()
        self._ensure_directories(settings)
        return settings

    @property
    def settings(self) -> AppSettings:
        return self._settings

    def update(self, new_settings: AppSettings) -> AppSettings:
        """Validate, persist, and broadcast updated settings."""
        validated = AppSettings.model_validate(new_settings.model_dump())
        self._ensure_directories(validated)
        old_data = self._settings.model_dump()
        new_data = validated.model_dump()
        changed = tuple(k for k, v in new_data.items() if old_data.get(k) != v)
        self._repo.save_all(new_data)
        self._settings = validated
        if self._event_bus is not None and changed:
            self._event_bus.publish(SettingsChangedEvent(changed_keys=changed))
        return self._settings

    @staticmethod
    def _ensure_directories(settings: AppSettings) -> None:
        Path(settings.default_download_dir).mkdir(parents=True, exist_ok=True)
        Path(settings.temp_dir).mkdir(parents=True, exist_ok=True)

