"""Repositories for atomic download tasks, chunks, and application settings."""

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from universal_downloader.core.constants import ContentType, DownloadStatus
from universal_downloader.database.connection import DatabaseManager
from universal_downloader.models.download import ChunkRecord, DownloadOptions, DownloadTask


class SettingsRepository:
    """Key-value persistence for AppSettings."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def load_all(self) -> dict[str, Any]:
        with self._db.read() as conn:
            rows = conn.execute("SELECT key, value_json FROM app_settings;").fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            result[row["key"]] = json.loads(row["value_json"])
        return result

    def save_all(self, data: dict[str, Any]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._db.transaction() as conn:
            for key, value in data.items():
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at;
                    """,
                    (key, json.dumps(value), now),
                )


class DownloadRepository:
    """Persistence for DownloadTask and ChunkRecord entities."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def add_task(self, task: DownloadTask) -> None:
        with self._db.transaction() as conn:
            self._upsert_task(conn, task)

    def update_task(self, task: DownloadTask) -> None:
        task.updated_at = datetime.now(UTC).isoformat()
        with self._db.transaction() as conn:
            self._upsert_task(conn, task)

    def get_task(self, task_id: str) -> DownloadTask | None:
        with self._db.read() as conn:
            row = conn.execute(
                "SELECT * FROM download_tasks WHERE id = ?;", (task_id,)
            ).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(self) -> list[DownloadTask]:
        with self._db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM download_tasks ORDER BY queue_order ASC, created_at DESC;"
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def next_queue_order(self) -> int:
        with self._db.read() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(queue_order), 0) + 1 AS next_order FROM download_tasks;"
            ).fetchone()
        return int(row["next_order"]) if row else 1

    def update_queue_orders(self, ordered_ids: list[str]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._db.transaction() as conn:
            for index, task_id in enumerate(ordered_ids, start=1):
                conn.execute(
                    "UPDATE download_tasks SET queue_order = ?, updated_at = ? WHERE id = ?;",
                    (index, now, task_id),
                )

    def delete_task(self, task_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM download_tasks WHERE id = ?;", (task_id,))

    def save_chunks(self, task_id: str, chunks: list[ChunkRecord]) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM download_chunks WHERE task_id = ?;", (task_id,))
            conn.executemany(
                """
                INSERT INTO download_chunks (
                    task_id, chunk_index, start_byte, end_byte,
                    downloaded_bytes, part_path, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    (
                        c.task_id,
                        c.chunk_index,
                        c.start_byte,
                        c.end_byte,
                        c.downloaded_bytes,
                        c.part_path,
                        c.status,
                    )
                    for c in chunks
                ],
            )

    def update_chunk_progress(
        self, task_id: str, chunk_index: int, downloaded_bytes: int, status: str
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE download_chunks
                SET downloaded_bytes = ?, status = ?
                WHERE task_id = ? AND chunk_index = ?;
                """,
                (downloaded_bytes, status, task_id, chunk_index),
            )

    def get_chunks(self, task_id: str) -> list[ChunkRecord]:
        with self._db.read() as conn:
            rows = conn.execute(
                """
                SELECT * FROM download_chunks
                WHERE task_id = ?
                ORDER BY chunk_index ASC;
                """,
                (task_id,),
            ).fetchall()
        return [
            ChunkRecord(
                task_id=row["task_id"],
                chunk_index=row["chunk_index"],
                start_byte=row["start_byte"],
                end_byte=row["end_byte"],
                downloaded_bytes=row["downloaded_bytes"],
                part_path=row["part_path"],
                status=row["status"],
            )
            for row in rows
        ]

    def delete_chunks(self, task_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM download_chunks WHERE task_id = ?;", (task_id,))

    @staticmethod
    def _upsert_task(conn: sqlite3.Connection, task: DownloadTask) -> None:
        conn.execute(
            """
            INSERT INTO download_tasks (
                id, url, extractor, content_type, title, platform, thumbnail_url,
                selected_format, selected_quality, options_json, destination_dir,
                destination_path, temp_dir, filename, status, total_bytes,
                downloaded_bytes, progress_percent, speed_bps, eta_seconds,
                active_connections, supports_resume, etag, last_modified,
                resolved_media_url, media_url_expires_at, playlist_id, playlist_index,
                queue_order, retry_count, status_note, error_code, error_message,
                error_details, created_at, updated_at, completed_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            ON CONFLICT(id) DO UPDATE SET
                url = excluded.url,
                extractor = excluded.extractor,
                content_type = excluded.content_type,
                title = excluded.title,
                platform = excluded.platform,
                thumbnail_url = excluded.thumbnail_url,
                selected_format = excluded.selected_format,
                selected_quality = excluded.selected_quality,
                options_json = excluded.options_json,
                destination_dir = excluded.destination_dir,
                destination_path = excluded.destination_path,
                temp_dir = excluded.temp_dir,
                filename = excluded.filename,
                status = excluded.status,
                total_bytes = excluded.total_bytes,
                downloaded_bytes = excluded.downloaded_bytes,
                progress_percent = excluded.progress_percent,
                speed_bps = excluded.speed_bps,
                eta_seconds = excluded.eta_seconds,
                active_connections = excluded.active_connections,
                supports_resume = excluded.supports_resume,
                etag = excluded.etag,
                last_modified = excluded.last_modified,
                resolved_media_url = excluded.resolved_media_url,
                media_url_expires_at = excluded.media_url_expires_at,
                playlist_id = excluded.playlist_id,
                playlist_index = excluded.playlist_index,
                queue_order = excluded.queue_order,
                retry_count = excluded.retry_count,
                status_note = excluded.status_note,
                error_code = excluded.error_code,
                error_message = excluded.error_message,
                error_details = excluded.error_details,
                updated_at = excluded.updated_at,
                completed_at = excluded.completed_at;
            """,
            (
                task.id,
                task.url,
                task.extractor,
                task.content_type.value,
                task.title,
                task.platform,
                task.thumbnail_url,
                task.selected_format,
                task.selected_quality,
                task.options.model_dump_json(),
                task.destination_dir,
                task.destination_path,
                task.temp_dir,
                task.filename,
                task.status.value,
                task.total_bytes,
                task.downloaded_bytes,
                task.progress_percent,
                task.speed_bps,
                task.eta_seconds,
                task.active_connections,
                int(task.supports_resume),
                task.etag,
                task.last_modified,
                task.resolved_media_url,
                task.media_url_expires_at,
                task.playlist_id,
                task.playlist_index,
                task.queue_order,
                task.retry_count,
                task.status_note,
                task.error_code,
                task.error_message,
                task.error_details,
                task.created_at,
                task.updated_at,
                task.completed_at,
            ),
        )

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> DownloadTask:
        options = DownloadOptions.model_validate_json(row["options_json"])
        return DownloadTask(
            id=row["id"],
            url=row["url"],
            extractor=row["extractor"],
            content_type=ContentType(row["content_type"]),
            title=row["title"],
            platform=row["platform"],
            thumbnail_url=row["thumbnail_url"],
            selected_format=row["selected_format"],
            selected_quality=row["selected_quality"],
            options=options,
            destination_dir=row["destination_dir"],
            destination_path=row["destination_path"],
            temp_dir=row["temp_dir"],
            filename=row["filename"],
            status=DownloadStatus(row["status"]),
            total_bytes=row["total_bytes"],
            downloaded_bytes=row["downloaded_bytes"],
            progress_percent=row["progress_percent"],
            speed_bps=row["speed_bps"],
            eta_seconds=row["eta_seconds"],
            active_connections=row["active_connections"],
            supports_resume=bool(row["supports_resume"]),
            etag=row["etag"],
            last_modified=row["last_modified"],
            resolved_media_url=row["resolved_media_url"],
            media_url_expires_at=row["media_url_expires_at"],
            playlist_id=row["playlist_id"],
            playlist_index=row["playlist_index"],
            queue_order=row["queue_order"],
            retry_count=row["retry_count"],
            status_note=row["status_note"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            error_details=row["error_details"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
        )

