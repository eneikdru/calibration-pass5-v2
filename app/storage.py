"""SQLite persistence layer for sensor measurements using Python stdlib only."""

from __future__ import annotations

import contextlib
import math
import os
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = "/tmp/measurements.db"

_CREATE_MEASUREMENTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor TEXT NOT NULL CHECK (length(trim(sensor)) > 0),
    value REAL NOT NULL CHECK (typeof(value) IN ('integer', 'real'))
)
"""


@dataclass(frozen=True, slots=True)
class Measurement:
    """Immutable domain representation of a persisted sensor measurement."""

    id: int
    sensor: str
    value: float

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "id": self.id,
            "sensor": self.sensor,
            "value": self.value,
        }


def get_db_path(db_path: str | os.PathLike[str] | None = None) -> str:
    """Resolve the SQLite database path from argument, DB_PATH env, or default."""
    if db_path is not None:
        resolved = os.fspath(db_path).strip()
        if resolved:
            return resolved
    env_path = os.environ.get("DB_PATH", "").strip()
    if env_path:
        return env_path
    return DEFAULT_DB_PATH


def validate_measurement_input(sensor: Any, value: Any) -> tuple[str, float]:
    """Validate and normalize raw sensor and value fields before persistence."""
    if not isinstance(sensor, str) or not sensor.strip():
        raise ValueError("sensor must be a non-empty string")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a finite number")
    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise ValueError("value must be a finite number")
    return sensor.strip(), numeric_value


@contextlib.contextmanager
def _connect(db_path: str | os.PathLike[str] | None = None) -> Iterator[sqlite3.Connection]:
    """Open a transactional SQLite connection with WAL durability and schema ensured."""
    resolved_path = get_db_path(db_path)
    if resolved_path != ":memory:":
        Path(resolved_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved_path)
    try:
        if resolved_path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute(_CREATE_MEASUREMENTS_TABLE_SQL)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """Initialize the SQLite database and measurements schema, returning its path."""
    resolved_path = get_db_path(db_path)
    with _connect(resolved_path):
        pass
    return resolved_path


def insert_measurement(
    sensor: str,
    value: float | int,
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Validate and durably insert a sensor measurement, returning the saved record."""
    clean_sensor, clean_value = validate_measurement_input(sensor, value)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
            (clean_sensor, clean_value),
        )
        row_id = cursor.lastrowid
        if row_id is None:
            raise RuntimeError("SQLite failed to assign an integer id for measurement")
        record = Measurement(id=int(row_id), sensor=clean_sensor, value=clean_value)
    return record.to_dict()


def list_measurements(
    db_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    """Return all persisted measurements ordered by ascending integer id."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, sensor, value FROM measurements ORDER BY id ASC"
        ).fetchall()
    return [
        Measurement(id=int(row[0]), sensor=str(row[1]), value=float(row[2])).to_dict()
        for row in rows
    ]
