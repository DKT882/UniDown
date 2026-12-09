"""Shared pytest fixtures."""

from pathlib import Path

import pytest

from universal_downloader.database.connection import DatabaseManager
from universal_downloader.database.repositories import DownloadRepository, SettingsRepository


@pytest.fixture
def tmp_db(tmp_path: Path) -> DatabaseManager:
    db = DatabaseManager(tmp_path / "test_downloader.db")
    yield db
    db.close()


@pytest.fixture
def download_repo(tmp_db: DatabaseManager) -> DownloadRepository:
    return DownloadRepository(tmp_db)


@pytest.fixture
def settings_repo(tmp_db: DatabaseManager) -> SettingsRepository:
    return SettingsRepository(tmp_db)

