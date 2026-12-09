"""Versioned SQLite schema migrations."""

import sqlite3
from datetime import UTC, datetime

from universal_downloader.database.migrations.v001_initial import UP_SQL as V001_UP

MIGRATIONS: list[tuple[int, str]] = [
    (1, V001_UP),
]


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply all unapplied schema migrations in order."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );
        """
    )
    rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
    applied = {int(row[0]) for row in rows}

    for version, sql in MIGRATIONS:
        if version in applied:
            continue
        conn.executescript(sql)
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?);",
                (version, datetime.now(UTC).isoformat()),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

