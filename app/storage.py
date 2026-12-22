"""Standard-library SQLite persistence layer for sensor measurements."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sqlite3

DEFAULT_DB_PATH = "/tmp/measurements.db"

_CREATE_MEASUREMENTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor TEXT NOT NULL CHECK (length(trim(sensor)) > 0),
    value REAL NOT NULL
)
"""


class MeasurementValidationError(ValueError):
    """Raised when sensor measurement input violates domain constraints."""


@dataclass(frozen=True, slots=True)
class Measurement:
    """Immutable persisted sensor measurement record."""

    id: int
    sensor: str
    value: float

    def to_dict(self) -> dict[str, int | str | float]:
        """Return a JSON-serializable representation of the measurement."""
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


def validate_measurement_input(sensor: object, value: object) -> tuple[str, float]:
    """Validate and normalize measurement fields before persistence."""
    if not isinstance(sensor, str) or not sensor.strip():
        raise MeasurementValidationError("Field 'sensor' must be a non-empty string.")

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MeasurementValidationError("Field 'value' must be a finite number.")

    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise MeasurementValidationError("Field 'value' must be a finite number.")

    return sensor.strip(), numeric_value


def _connect(resolved_path: str) -> sqlite3.Connection:
    """Open a SQLite connection configured for durability and concurrency."""
    if resolved_path != ":memory:":
        parent = Path(resolved_path).parent
        if str(parent):
            parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(resolved_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """Initialize the SQLite database and measurements table, returning the resolved path."""
    resolved_path = get_db_path(db_path)
    with closing(_connect(resolved_path)) as conn:
        with conn:
            conn.execute(_CREATE_MEASUREMENTS_TABLE_SQL)
    return resolved_path


def insert_measurement(
    sensor: str,
    value: float,
    db_path: str | os.PathLike[str] | None = None,
) -> dict[str, int | str | float]:
    """Validate and durably persist a sensor measurement, returning its dict representation."""
    clean_sensor, clean_value = validate_measurement_input(sensor, value)
    resolved_path = get_db_path(db_path)

    with closing(_connect(resolved_path)) as conn:
        with conn:
            conn.execute(_CREATE_MEASUREMENTS_TABLE_SQL)
            cursor = conn.execute(
                "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                (clean_sensor, clean_value),
            )
            row_id = cursor.lastrowid

    if row_id is None:
        raise RuntimeError("SQLite did not return a row ID for inserted measurement.")

    return Measurement(id=int(row_id), sensor=clean_sensor, value=clean_value).to_dict()


def list_measurements(
    db_path: str | os.PathLike[str] | None = None,
) -> list[dict[str, int | str | float]]:
    """Return all persisted measurements ordered by ascending integer id."""
    resolved_path = get_db_path(db_path)

    with closing(_connect(resolved_path)) as conn:
        with conn:
            conn.execute(_CREATE_MEASUREMENTS_TABLE_SQL)
        rows = conn.execute(
            "SELECT id, sensor, value FROM measurements ORDER BY id ASC"
        ).fetchall()

    return [
        Measurement(id=int(row[0]), sensor=str(row[1]), value=float(row[2])).to_dict()
        for row in rows
    ]
