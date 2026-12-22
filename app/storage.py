"""Standard-library SQLite persistence layer for sensor measurements."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sqlite3
from typing import Any

DEFAULT_DB_PATH = "/tmp/measurements.db"

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor TEXT NOT NULL CHECK (length(trim(sensor)) > 0),
    value REAL NOT NULL CHECK (typeof(value) IN ('integer', 'real'))
)
"""


@dataclass(frozen=True, slots=True)
class Measurement:
    """Immutable domain record representing a persisted sensor measurement."""

    id: int
    sensor: str
    value: float

    def to_dict(self) -> dict[str, int | str | float]:
        return {
            "id": self.id,
            "sensor": self.sensor,
            "value": self.value,
        }


def get_db_path(db_path: str | os.PathLike[str] | None = None) -> str:
    """Resolve the SQLite database path from argument, DB_PATH env var, or default."""
    if db_path is not None:
        explicit = os.fspath(db_path).strip()
        if explicit:
            return explicit

    env_path = os.environ.get("DB_PATH", "").strip()
    if env_path:
        return env_path

    return DEFAULT_DB_PATH


def validate_measurement_input(sensor: Any, value: Any) -> tuple[str, float]:
    """Validate and normalize sensor name and numeric measurement value."""
    if not isinstance(sensor, str) or not sensor.strip():
        raise ValueError("sensor must be a non-empty string")

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a finite number")

    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise ValueError("value must be a finite number")

    return sensor.strip(), numeric_value


def _connect(db_path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    resolved = get_db_path(db_path)
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(resolved)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_CREATE_TABLE_SQL)


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """Initialize the SQLite database and measurements table. Returns resolved path."""
    resolved = get_db_path(db_path)
    with closing(_connect(resolved)) as conn:
        with conn:
            _ensure_schema(conn)
    return resolved


def insert_measurement(
    sensor: str,
    value: int | float,
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, int | str | float]:
    """Validate and persist a single sensor measurement, returning the stored record."""
    normalized_sensor, normalized_value = validate_measurement_input(sensor, value)
    with closing(_connect(db_path)) as conn:
        with conn:
            _ensure_schema(conn)
            cursor = conn.execute(
                "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                (normalized_sensor, normalized_value),
            )
            row_id = cursor.lastrowid
            if row_id is None:
                raise RuntimeError("Failed to retrieve inserted measurement id")

    record = Measurement(id=int(row_id), sensor=normalized_sensor, value=normalized_value)
    return record.to_dict()


def list_measurements(
    db_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, int | str | float]]:
    """Return all persisted measurements ordered by ascending id."""
    with closing(_connect(db_path)) as conn:
        with conn:
            _ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, sensor, value FROM measurements ORDER BY id ASC"
        ).fetchall()

    return [
        Measurement(
            id=int(row["id"]),
            sensor=str(row["sensor"]),
            value=float(row["value"]),
        ).to_dict()
        for row in rows
    ]


__all__ = [
    "DEFAULT_DB_PATH",
    "Measurement",
    "get_db_path",
    "init_db",
    "insert_measurement",
    "list_measurements",
    "validate_measurement_input",
]
