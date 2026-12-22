"""SQLite persistence, schema initialization, and seed data for measurements."""

from __future__ import annotations

import math
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

DEFAULT_DB_PATH = "/tmp/metrics.db"
MIGRATION_FILE = (
    Path(__file__).resolve().parent.parent
    / "db"
    / "migration"
    / "V20261222175740722__create_measurements_table.sql"
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    metric_value REAL NOT NULL CHECK (typeof(metric_value) IN ('integer', 'real')),
    unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_measurements_created_at
    ON measurements (created_at DESC, id DESC);
"""

INITIAL_RUSSIAN_MEASUREMENTS: tuple[tuple[str, float, str, str], ...] = (
    (
        "Температура теплоносителя контура А",
        74.5,
        "°C",
        "Штатный режим работы под номинальной нагрузкой",
    ),
    (
        "Давление в магистрали охлаждения",
        4.2,
        "бар",
        "Замер после плановой опрессовки контура",
    ),
    (
        "Виброскорость подшипника насоса №2",
        2.1,
        "мм/с",
        "В пределах эксплуатационного допуска ГОСТ",
    ),
)

ClockFn = Callable[[], str]


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve target SQLite file path, defaulting to /tmp/metrics.db."""
    raw = db_path if db_path is not None else os.environ.get("METRICS_DB_PATH", DEFAULT_DB_PATH)
    return Path(raw)


@dataclass(frozen=True)
class MeasurementRecord:
    """Immutable domain representation of a stored measurement row."""

    id: int
    title: str
    metric_value: float
    unit: str
    note: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MeasurementSummary:
    """Collection of measurements ordered newest-first with count and average aggregates."""

    items: list[MeasurementRecord]
    count: int
    avg_value: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "count": self.count,
            "avg_value": self.avg_value,
        }


@contextmanager
def get_connection(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a WAL-enabled SQLite connection with row factory and transactional safety."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
    finally:
        conn.close()


def _load_migration_sql() -> str:
    if MIGRATION_FILE.is_file():
        return MIGRATION_FILE.read_text(encoding="utf-8")
    return SCHEMA_SQL


def _validate_measurement_fields(
    title: Any,
    metric_value: Any,
    unit: Any = "",
    note: Any = "",
) -> tuple[str, float, str, str]:
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be a non-empty string")
    if isinstance(metric_value, bool) or not isinstance(metric_value, (int, float)):
        raise ValueError("metric_value must be a finite number")
    numeric_value = float(metric_value)
    if not math.isfinite(numeric_value):
        raise ValueError("metric_value must be finite")
    clean_unit = "" if unit is None else str(unit).strip()
    clean_note = "" if note is None else str(note).strip()
    return title.strip(), numeric_value, clean_unit, clean_note


def _row_to_record(row: sqlite3.Row) -> MeasurementRecord:
    return MeasurementRecord(
        id=int(row["id"]),
        title=str(row["title"]),
        metric_value=float(row["metric_value"]),
        unit=str(row["unit"]),
        note=str(row["note"]),
        created_at=str(row["created_at"]),
    )


def init_db(
    db_path: str | Path | None = None,
    *,
    seed: bool = True,
    clock: ClockFn = utc_now_iso,
) -> Path:
    """Initialize SQLite database schema at /tmp/metrics.db (or db_path) and seed if empty."""
    target = resolve_db_path(db_path)
    ddl = _load_migration_sql()
    with get_connection(target) as conn:
        with conn:
            conn.executescript(ddl)
        if seed:
            seed_initial_measurements(conn, clock=clock)
    return target


def seed_initial_measurements(
    conn: sqlite3.Connection,
    *,
    clock: ClockFn = utc_now_iso,
) -> int:
    """Seed at least three Russian sample measurements atomically if table is empty."""
    with conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM measurements").fetchone()
        existing_count = int(row["cnt"]) if row is not None else 0
        if existing_count > 0:
            return 0
        inserted = 0
        for title, metric_value, unit, note in INITIAL_RUSSIAN_MEASUREMENTS:
            conn.execute(
                """
                INSERT INTO measurements (title, metric_value, unit, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (title, metric_value, unit, note, clock()),
            )
            inserted += 1
        return inserted


def insert_measurement(
    title: str,
    metric_value: float | int,
    unit: str = "",
    note: str = "",
    *,
    db_path: str | Path | None = None,
    clock: ClockFn = utc_now_iso,
) -> MeasurementRecord:
    """Validate and insert a single measurement, returning the persisted record."""
    clean_title, clean_value, clean_unit, clean_note = _validate_measurement_fields(
        title, metric_value, unit, note
    )
    timestamp = clock()
    with get_connection(db_path) as conn:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO measurements (title, metric_value, unit, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_title, clean_value, clean_unit, clean_note, timestamp),
            )
            new_id = int(cursor.lastrowid)
            row = conn.execute(
                """
                SELECT id, title, metric_value, unit, note, created_at
                FROM measurements
                WHERE id = ?
                """,
                (new_id,),
            ).fetchone()
    if row is None:
        raise RuntimeError("Inserted measurement could not be retrieved")
    return _row_to_record(row)


def get_measurement(
    measurement_id: int,
    *,
    db_path: str | Path | None = None,
) -> MeasurementRecord | None:
    """Fetch a single measurement by primary key."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, title, metric_value, unit, note, created_at
            FROM measurements
            WHERE id = ?
            """,
            (int(measurement_id),),
        ).fetchone()
    return _row_to_record(row) if row is not None else None


def list_measurements(
    *,
    db_path: str | Path | None = None,
) -> MeasurementSummary:
    """Return all measurements ordered newest-first together with count and avg_value."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, title, metric_value, unit, note, created_at
            FROM measurements
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
        agg = conn.execute(
            """
            SELECT COUNT(*) AS cnt, AVG(metric_value) AS avg_val
            FROM measurements
            """
        ).fetchone()

    items = [_row_to_record(r) for r in rows]
    count = int(agg["cnt"]) if agg is not None else 0
    avg_val = float(agg["avg_val"]) if (agg is not None and agg["avg_val"] is not None) else None
    return MeasurementSummary(items=items, count=count, avg_value=avg_val)


def delete_measurement(
    measurement_id: int,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a measurement by ID; return True if a row was deleted, False otherwise."""
    with get_connection(db_path) as conn:
        with conn:
            cursor = conn.execute(
                "DELETE FROM measurements WHERE id = ?",
                (int(measurement_id),),
            )
            return cursor.rowcount > 0
