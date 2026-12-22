"""Falsification tests for SQLite GQM telemetry schema and event recorder."""

from __future__ import annotations

import ast
import contextlib
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

import pytest

from app import telemetry
from app.telemetry import (
    ALLOWED_EVENT_TYPES,
    DEFAULT_DB_PATH,
    GqmEventType,
    RecorderState,
    TelemetryRecorder,
    init_telemetry_schema,
    list_gqm_events,
    record_api_latency,
    record_create_422,
    record_create_ok,
    record_delete_ok,
    record_gqm_event,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TELEMETRY_SOURCE = REPO_ROOT / "app" / "telemetry.py"
MIGRATION_FILE = (
    REPO_ROOT
    / "db"
    / "migration"
    / "V20261222201905569__create_metrics_and_gqm_events.sql"
)


class DeterministicClock:
    """Seeded monotonic clock for reproducible timestamp assertions."""

    def __init__(self, start: datetime) -> None:
        self._current = start

    def __call__(self) -> datetime:
        value = self._current
        self._current = self._current + timedelta(seconds=1)
        return value


def test_default_db_path_is_tmp_metrics_db_and_zero_external_deps() -> None:
    assert DEFAULT_DB_PATH == "/tmp/metrics.db"

    tree = ast.parse(TELEMETRY_SOURCE.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    non_stdlib = imported_roots - set(sys.stdlib_module_names)
    assert non_stdlib == set(), f"Unexpected external dependencies: {non_stdlib}"


def test_init_telemetry_schema_creates_gqm_events_alongside_measurements(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "metrics.db"
    resolved = init_telemetry_schema(db_file)
    assert resolved == db_file
    assert db_file.exists()

    with contextlib.closing(sqlite3.connect(str(db_file))) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "measurements" in tables
        assert "gqm_events" in tables

        gqm_columns = [
            row[1]
            for row in conn.execute("PRAGMA table_info(gqm_events)").fetchall()
        ]
        assert gqm_columns == ["id", "event_type", "latency_ms", "created_at"]

        measurement_columns = [
            row[1]
            for row in conn.execute("PRAGMA table_info(measurements)").fetchall()
        ]
        assert measurement_columns == [
            "id",
            "title",
            "metric_value",
            "unit",
            "note",
            "created_at",
        ]


def test_only_whitelisted_q1_q3_events_are_stored(tmp_path: Path) -> None:
    db_file = tmp_path / "metrics.db"
    clock = DeterministicClock(datetime(2026, 12, 22, 20, 0, 0, tzinfo=timezone.utc))

    assert ALLOWED_EVENT_TYPES == {
        "create_ok",
        "create_422",
        "delete_ok",
        "api_latency_ms",
    }

    assert record_create_ok(latency_ms=4.25, db_path=db_file, clock=clock) is True
    assert record_create_422(db_path=db_file, clock=clock) is True
    assert record_delete_ok(latency_ms=1.5, db_path=db_file, clock=clock) is True
    assert record_api_latency(12.75, db_path=db_file, clock=clock) is True

    # Disallowed event types and malformed latencies must be rejected without raising.
    assert record_gqm_event("delete_404", db_path=db_file, clock=clock) is False
    assert record_gqm_event("health_ok", db_path=db_file, clock=clock) is False
    assert record_gqm_event("", db_path=db_file, clock=clock) is False
    assert record_gqm_event("create_ok", latency_ms=-0.1, db_path=db_file, clock=clock) is False
    assert record_gqm_event("create_ok", latency_ms=float("nan"), db_path=db_file, clock=clock) is False
    assert record_gqm_event("create_ok", latency_ms=float("inf"), db_path=db_file, clock=clock) is False
    assert record_gqm_event("create_ok", latency_ms=True, db_path=db_file, clock=clock) is False
    assert record_gqm_event("api_latency_ms", latency_ms=None, db_path=db_file, clock=clock) is False

    events = list_gqm_events(db_path=db_file)
    assert len(events) == 4
    assert [e.event_type.value for e in events] == [
        "create_ok",
        "create_422",
        "delete_ok",
        "api_latency_ms",
    ]
    assert [e.created_at for e in events] == [
        "2026-12-22T20:00:00.000000Z",
        "2026-12-22T20:00:01.000000Z",
        "2026-12-22T20:00:02.000000Z",
        "2026-12-22T20:00:03.000000Z",
    ]

    # Explicit type-safe float assertions across JSON serialization boundary.
    serialized = json.loads(
        json.dumps([{"event_type": e.event_type.value, "latency_ms": e.latency_ms} for e in events])
    )
    assert math.isclose(float(serialized[0]["latency_ms"]), 4.25, rel_tol=1e-9, abs_tol=1e-9)
    assert serialized[1]["latency_ms"] is None
    assert math.isclose(float(serialized[2]["latency_ms"]), 1.5, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(float(serialized[3]["latency_ms"]), 12.75, rel_tol=1e-9, abs_tol=1e-9)


def test_sqlite_check_constraints_reject_invalid_direct_sql_writes(tmp_path: Path) -> None:
    db_file = tmp_path / "metrics.db"
    init_telemetry_schema(db_file)

    with contextlib.closing(sqlite3.connect(str(db_file))) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            with conn:
                conn.execute(
                    "INSERT INTO gqm_events (event_type, latency_ms, created_at) "
                    "VALUES (?, ?, ?)",
                    ("unauthorized_event", 1.0, "2026-12-22T20:00:00.000000Z"),
                )

        with pytest.raises(sqlite3.IntegrityError):
            with conn:
                conn.execute(
                    "INSERT INTO gqm_events (event_type, latency_ms, created_at) "
                    "VALUES (?, ?, ?)",
                    ("api_latency_ms", -5.0, "2026-12-22T20:00:00.000000Z"),
                )


def test_telemetry_write_failure_never_breaks_primary_measurement_operation(
    tmp_path: Path,
) -> None:
    primary_db = tmp_path / "primary_metrics.db"
    init_telemetry_schema(primary_db)

    # Point telemetry to a directory path so sqlite3.connect fails with OperationalError.
    unwritable_telemetry_target = tmp_path / "directory_not_a_db_file"
    unwritable_telemetry_target.mkdir()

    recorder = TelemetryRecorder(
        db_path=unwritable_telemetry_target,
        clock=DeterministicClock(datetime(2026, 12, 22, 20, 10, 0, tzinfo=timezone.utc)),
    )
    assert recorder.state is RecorderState.UNINITIALIZED
    assert recorder.init_schema() is False
    assert recorder.state is RecorderState.DEGRADED

    # Simulate a primary measurement insert accompanied by failing telemetry hooks.
    with contextlib.closing(sqlite3.connect(str(primary_db))) as conn:
        with conn:
            cursor = conn.execute(
                "INSERT INTO measurements (title, metric_value, unit, note, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("Voltage", 230.5, "V", "Nominal", "2026-12-22T20:10:00.000000Z"),
            )
            inserted_id = cursor.lastrowid

    assert recorder.record_create_ok(latency_ms=3.2) is False
    assert recorder.record_api_latency(latency_ms=3.2) is False
    assert recorder.state is RecorderState.DEGRADED

    # Even if sqlite3.connect raises an unexpected RuntimeError, hooks remain fail-open.
    with patch.object(telemetry.sqlite3, "connect", side_effect=RuntimeError("disk fault")):
        assert record_create_422(db_path=primary_db) is False
        assert record_delete_ok(db_path=primary_db) is False

    # Primary measurement row remains intact.
    with contextlib.closing(sqlite3.connect(str(primary_db))) as conn:
        row = conn.execute(
            "SELECT id, title, metric_value FROM measurements WHERE id = ?",
            (inserted_id,),
        ).fetchone()
    assert row is not None
    assert int(row[0]) == inserted_id
    assert row[1] == "Voltage"
    assert math.isclose(float(row[2]), 230.5, rel_tol=1e-9, abs_tol=1e-9)

    # Recorder recovers deterministically to READY once pointed to a healthy DB.
    healthy_recorder = TelemetryRecorder(
        db_path=primary_db,
        clock=DeterministicClock(datetime(2026, 12, 22, 20, 15, 0, tzinfo=timezone.utc)),
    )
    assert healthy_recorder.record_create_ok(latency_ms=2.0) is True
    assert healthy_recorder.state is RecorderState.READY
    stored = healthy_recorder.list_events()
    assert len(stored) == 1
    assert stored[0].event_type is GqmEventType.CREATE_OK


def test_flyway_migration_matches_sqlite_schema_contract() -> None:
    assert MIGRATION_FILE.exists()
    migration_sql = MIGRATION_FILE.read_text(encoding="utf-8")

    with contextlib.closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript(migration_sql)
        cols = [row[1] for row in conn.execute("PRAGMA table_info(gqm_events)").fetchall()]
        assert cols == ["id", "event_type", "latency_ms", "created_at"]

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO gqm_events (event_type, latency_ms) VALUES ('invalid', 1.0)"
            )
