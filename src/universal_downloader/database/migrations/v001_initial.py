"""Initial database schema migration (v001)."""

UP_SQL = """
CREATE TABLE IF NOT EXISTS download_tasks (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    extractor TEXT NOT NULL,
    content_type TEXT NOT NULL,
    title TEXT NOT NULL,
    platform TEXT NOT NULL,
    thumbnail_url TEXT,
    selected_format TEXT,
    selected_quality TEXT,
    options_json TEXT NOT NULL,
    destination_dir TEXT NOT NULL,
    destination_path TEXT,
    temp_dir TEXT NOT NULL,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,
    total_bytes INTEGER,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    progress_percent REAL NOT NULL DEFAULT 0.0,
    speed_bps REAL NOT NULL DEFAULT 0.0,
    eta_seconds INTEGER,
    active_connections INTEGER NOT NULL DEFAULT 0,
    supports_resume INTEGER NOT NULL DEFAULT 0,
    etag TEXT,
    last_modified TEXT,
    resolved_media_url TEXT,
    media_url_expires_at TEXT,
    playlist_id TEXT,
    playlist_index INTEGER,
    queue_order INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    status_note TEXT,
    error_code TEXT,
    error_message TEXT,
    error_details TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_download_tasks_status
    ON download_tasks(status);

CREATE INDEX IF NOT EXISTS idx_download_tasks_queue_order
    ON download_tasks(queue_order);

CREATE TABLE IF NOT EXISTS download_chunks (
    task_id TEXT NOT NULL REFERENCES download_tasks(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    start_byte INTEGER NOT NULL,
    end_byte INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    part_path TEXT NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (task_id, chunk_index)
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

