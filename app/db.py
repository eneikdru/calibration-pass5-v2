"""SQLite connection and schema management for measurements and usage metrics."""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "/tmp/metrics.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    metric_value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK (event_type IN ('created', 'retrieved', 'deleted')),
    measurement_id INTEGER,
    metric_value REAL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_metrics_event_type ON metrics (event_type);
"""


def resolve_db_path(db_path: str | None = None) -> str:
    """Resolve the SQLite database path from argument, environment, or default."""
    return db_path or os.environ.get("METRICS_DB_PATH", DEFAULT_DB_PATH)


@contextmanager
def get_connection(db_path: str) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row access and atomic transaction semantics."""
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    except sqlite3.Error:
        logger.exception("SQLite operation failed", extra={"db_path": db_path})
        raise
    finally:
        conn.close()


def init_db(db_path: str) -> None:
    """Initialize measurements and metrics tables if they do not exist."""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
