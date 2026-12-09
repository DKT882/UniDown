"""SQLite connection manager with WAL mode, migrations, and atomic transaction safety."""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from universal_downloader.database.migrations import apply_migrations
from universal_downloader.utils.logging import get_logger
from universal_downloader.utils.platform_utils import get_database_path

logger = get_logger("database")


class DatabaseManager:
    """Thread-safe SQLite manager using WAL mode and explicit write locks."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = (db_path or get_database_path()).expanduser()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = self._create_connection()
        self.initialize()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self._db_path,
            timeout=15.0,
            isolation_level=None,  # explicit BEGIN / COMMIT / ROLLBACK
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def initialize(self) -> None:
        with self._lock:
            apply_migrations(self._conn)
        logger.debug("Database initialized at %s", self._db_path)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire write lock and execute an atomic BEGIN IMMEDIATE transaction."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                yield self._conn
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
            else:
                self._conn.execute("COMMIT;")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Acquire lock for consistent read queries."""
        with self._lock:
            yield self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

