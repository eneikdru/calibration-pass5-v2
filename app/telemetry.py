"""SQLite GQM telemetry schema initializer and fail-safe event recorder.

Operates purely on the Python standard library against /tmp/metrics.db (or an
explicit/configured SQLite file path) with WAL durability, strict Q1-Q3 event
type constraints, injectable deterministic clocks, and fail-open error handling
so telemetry failures never disrupt primary measurement API requests.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import logging
import math
import os
from pathlib import Path
import sqlite3
from typing import Callable, Final

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH: Final[str] = "/tmp/metrics.db"
DB_PATH_ENV_VAR: Final[str] = "METRICS_DB_PATH"

ClockFn = Callable[[], datetime]


class GqmEventType(str, Enum):
    """Closed domain vocabulary of Q1-Q3 GQM outcome telemetry events."""

    CREATE_OK = "create_ok"
    CREATE_422 = "create_422"
    DELETE_OK = "delete_ok"
    API_LATENCY_MS = "api_latency_ms"


ALLOWED_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    member.value for member in GqmEventType
)


class RecorderState(str, Enum):
    """Explicit deterministic lifecycle states of a TelemetryRecorder."""

    UNINITIALIZED = "uninitialized"
    READY = "ready"
    DEGRADED = "degraded"


RECORDER_TRANSITIONS: Final[dict[RecorderState, frozenset[RecorderState]]] = {
    RecorderState.UNINITIALIZED: frozenset({RecorderState.READY, RecorderState.DEGRADED}),
    RecorderState.READY: frozenset({RecorderState.READY, RecorderState.DEGRADED}),
    RecorderState.DEGRADED: frozenset({RecorderState.READY, RecorderState.DEGRADED}),
}


SCHEMA_SQL: Final[str] = """
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    metric_value REAL NOT NULL,
    unit TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS gqm_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK(
        event_type IN ('create_ok', 'create_422', 'delete_ok', 'api_latency_ms')
    ),
    latency_ms REAL CHECK(latency_ms IS NULL OR latency_ms >= 0.0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_measurements_created_at
    ON measurements (created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_gqm_events_type_created_at
    ON gqm_events (event_type, created_at DESC);
"""


@dataclass(frozen=True)
class GqmEvent:
    """Immutable domain record representing a persisted row in gqm_events."""

    id: int
    event_type: GqmEventType
    latency_ms: float | None
    created_at: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_timestamp(ts: datetime) -> str:
    if ts.tzinfo is None:
        utc_ts = ts.replace(tzinfo=timezone.utc)
    else:
        utc_ts = ts.astimezone(timezone.utc)
    return utc_ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve target SQLite file path from explicit argument, env, or default."""
    if db_path is not None:
        return Path(db_path)
    return Path(os.environ.get(DB_PATH_ENV_VAR, DEFAULT_DB_PATH))


def _configure_connection(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")


def _normalize_event_type(event_type: GqmEventType | str) -> GqmEventType:
    if isinstance(event_type, GqmEventType):
        return event_type
    if isinstance(event_type, str) and event_type in ALLOWED_EVENT_TYPES:
        return GqmEventType(event_type)
    raise ValueError(f"Unsupported GQM event_type: {event_type!r}")


def _normalize_latency_ms(
    event_type: GqmEventType,
    latency_ms: float | int | None,
) -> float | None:
    if latency_ms is None:
        if event_type is GqmEventType.API_LATENCY_MS:
            raise ValueError("api_latency_ms requires a numeric latency_ms value")
        return None
    if isinstance(latency_ms, bool) or not isinstance(latency_ms, (int, float)):
        raise ValueError(f"latency_ms must be numeric or None, got {latency_ms!r}")
    numeric = float(latency_ms)
    if math.isnan(numeric) or math.isinf(numeric) or numeric < 0.0:
        raise ValueError(f"latency_ms must be finite and >= 0.0, got {latency_ms!r}")
    return numeric


def init_telemetry_schema(db_path: str | Path | None = None) -> Path:
    """Initialize measurements and gqm_events tables in SQLite with WAL enabled."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(str(target), timeout=5.0)) as conn:
        _configure_connection(conn)
        with conn:
            conn.executescript(SCHEMA_SQL)
    return target


init_db = init_telemetry_schema


def record_gqm_event(
    event_type: GqmEventType | str,
    latency_ms: float | int | None = None,
    *,
    db_path: str | Path | None = None,
    clock: ClockFn | None = None,
) -> bool:
    """Record a validated Q1-Q3 GQM telemetry event.

    Returns True when stored, or False on any validation or SQLite write error.
    Never raises exceptions into caller request handlers.
    """
    try:
        normalized_type = _normalize_event_type(event_type)
        normalized_latency = _normalize_latency_ms(normalized_type, latency_ms)
        created_at = _format_timestamp((clock or _utc_now)())
        target = resolve_db_path(db_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(str(target), timeout=5.0)) as conn:
            _configure_connection(conn)
            with conn:
                conn.executescript(SCHEMA_SQL)
                conn.execute(
                    "INSERT INTO gqm_events (event_type, latency_ms, created_at) "
                    "VALUES (?, ?, ?)",
                    (normalized_type.value, normalized_latency, created_at),
                )
        return True
    except Exception as exc:
        logger.warning("GQM telemetry write suppressed (%s): %s", event_type, exc)
        return False


def record_create_ok(
    latency_ms: float | int | None = None,
    *,
    db_path: str | Path | None = None,
    clock: ClockFn | None = None,
) -> bool:
    """Hook for successful POST /api/measurements outcome."""
    return record_gqm_event(
        GqmEventType.CREATE_OK,
        latency_ms=latency_ms,
        db_path=db_path,
        clock=clock,
    )


def record_create_422(
    latency_ms: float | int | None = None,
    *,
    db_path: str | Path | None = None,
    clock: ClockFn | None = None,
) -> bool:
    """Hook for validation-failed (HTTP 422) POST /api/measurements outcome."""
    return record_gqm_event(
        GqmEventType.CREATE_422,
        latency_ms=latency_ms,
        db_path=db_path,
        clock=clock,
    )


def record_delete_ok(
    latency_ms: float | int | None = None,
    *,
    db_path: str | Path | None = None,
    clock: ClockFn | None = None,
) -> bool:
    """Hook for successful DELETE /api/measurements/{id} outcome."""
    return record_gqm_event(
        GqmEventType.DELETE_OK,
        latency_ms=latency_ms,
        db_path=db_path,
        clock=clock,
    )


def record_api_latency(
    latency_ms: float | int,
    *,
    db_path: str | Path | None = None,
    clock: ClockFn | None = None,
) -> bool:
    """Hook for recording measurement API latency in milliseconds."""
    return record_gqm_event(
        GqmEventType.API_LATENCY_MS,
        latency_ms=latency_ms,
        db_path=db_path,
        clock=clock,
    )


def list_gqm_events(*, db_path: str | Path | None = None) -> list[GqmEvent]:
    """Read persisted GQM telemetry events ordered by primary key ascending."""
    target = resolve_db_path(db_path)
    with contextlib.closing(sqlite3.connect(str(target), timeout=5.0)) as conn:
        cursor = conn.execute(
            "SELECT id, event_type, latency_ms, created_at "
            "FROM gqm_events ORDER BY id ASC"
        )
        rows = cursor.fetchall()
    return [
        GqmEvent(
            id=int(row[0]),
            event_type=GqmEventType(str(row[1])),
            latency_ms=float(row[2]) if row[2] is not None else None,
            created_at=str(row[3]),
        )
        for row in rows
    ]


class TelemetryRecorder:
    """Stateful fail-safe GQM telemetry recorder bound to a SQLite database path."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        clock: ClockFn | None = None,
    ) -> None:
        self._db_path = db_path
        self._clock = clock or _utc_now
        self._state = RecorderState.UNINITIALIZED

    @property
    def state(self) -> RecorderState:
        return self._state

    @property
    def db_path(self) -> Path:
        return resolve_db_path(self._db_path)

    def _transition_to(self, next_state: RecorderState) -> None:
        allowed = RECORDER_TRANSITIONS[self._state]
        if next_state not in allowed:
            raise RuntimeError(
                f"Invalid TelemetryRecorder state transition: {self._state} -> {next_state}"
            )
        self._state = next_state

    def init_schema(self) -> bool:
        """Initialize SQLite tables safely; transitions to READY or DEGRADED."""
        try:
            init_telemetry_schema(self.db_path)
            self._transition_to(RecorderState.READY)
            return True
        except Exception as exc:
            logger.warning("GQM schema initialization failed: %s", exc)
            self._transition_to(RecorderState.DEGRADED)
            return False

    def record(
        self,
        event_type: GqmEventType | str,
        latency_ms: float | int | None = None,
    ) -> bool:
        ok = record_gqm_event(
            event_type,
            latency_ms=latency_ms,
            db_path=self.db_path,
            clock=self._clock,
        )
        self._transition_to(RecorderState.READY if ok else RecorderState.DEGRADED)
        return ok

    def record_create_ok(self, latency_ms: float | int | None = None) -> bool:
        return self.record(GqmEventType.CREATE_OK, latency_ms=latency_ms)

    def record_create_422(self, latency_ms: float | int | None = None) -> bool:
        return self.record(GqmEventType.CREATE_422, latency_ms=latency_ms)

    def record_delete_ok(self, latency_ms: float | int | None = None) -> bool:
        return self.record(GqmEventType.DELETE_OK, latency_ms=latency_ms)

    def record_api_latency(self, latency_ms: float | int) -> bool:
        return self.record(GqmEventType.API_LATENCY_MS, latency_ms=latency_ms)

    def list_events(self) -> list[GqmEvent]:
        return list_gqm_events(db_path=self.db_path)
