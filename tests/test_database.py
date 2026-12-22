"""Focused unit and falsification tests for SQLite measurement data layer."""

from __future__ import annotations

import re
import sqlite3
from itertools import count
from pathlib import Path

import pytest

from app.database import (
    DEFAULT_DB_PATH,
    MIGRATION_FILE,
    delete_measurement,
    get_connection,
    get_measurement,
    init_db,
    insert_measurement,
    list_measurements,
    resolve_db_path,
)

CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def make_deterministic_clock() -> callable:
    counter = count(1)

    def _clock() -> str:
        step = next(counter)
        return f"2026-12-22T18:00:{step:02d}.000000Z"

    return _clock


def test_default_db_path_points_to_tmp_metrics_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("METRICS_DB_PATH", raising=False)
    assert DEFAULT_DB_PATH == "/tmp/metrics.db"
    assert resolve_db_path() == Path("/tmp/metrics.db")
    assert MIGRATION_FILE.is_file()


def test_init_db_creates_schema_columns_and_seeds_russian_samples(tmp_path: Path) -> None:
    db_file = tmp_path / "metrics.db"
    clock = make_deterministic_clock()

    created_path = init_db(db_file, seed=True, clock=clock)
    assert created_path == db_file
    assert db_file.exists()

    with get_connection(db_file) as conn:
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(measurements)").fetchall()
        }
    assert cols == {"id", "title", "metric_value", "unit", "note", "created_at"}

    summary = list_measurements(db_path=db_file)
    assert summary.count >= 3
    assert len(summary.items) == summary.count
    for item in summary.items:
        assert CYRILLIC_RE.search(item.title), f"Expected Russian title, got: {item.title}"
        assert item.id > 0
        assert item.created_at.startswith("2026-12-22T18:00:")

    # Idempotency check: re-initializing an already-populated DB does not duplicate seed rows
    init_db(db_file, seed=True, clock=clock)
    after_second_init = list_measurements(db_path=db_file)
    assert after_second_init.count == summary.count


def test_insert_list_ordering_aggregates_and_delete(tmp_path: Path) -> None:
    db_file = tmp_path / "metrics.db"
    clock = make_deterministic_clock()
    init_db(db_file, seed=False, clock=clock)

    empty_summary = list_measurements(db_path=db_file)
    assert empty_summary.count == 0
    assert empty_summary.avg_value is None
    assert empty_summary.items == []

    first = insert_measurement(
        title="Напряжение шины питания",
        metric_value=24.0,
        unit="В",
        note="Контрольный замер 1",
        db_path=db_file,
        clock=clock,
    )
    second = insert_measurement(
        title="Ток потребления привода",
        metric_value=12.0,
        unit="А",
        note="Контрольный замер 2",
        db_path=db_file,
        clock=clock,
    )

    assert first.id == 1
    assert second.id == 2
    assert second.created_at > first.created_at

    fetched = get_measurement(first.id, db_path=db_file)
    assert fetched is not None
    assert fetched.title == "Напряжение шины питания"
    assert fetched.metric_value == pytest.approx(24.0)

    summary = list_measurements(db_path=db_file)
    assert summary.count == 2
    assert summary.avg_value == pytest.approx(18.0)
    assert [item.id for item in summary.items] == [second.id, first.id]

    assert delete_measurement(first.id, db_path=db_file) is True
    assert delete_measurement(first.id, db_path=db_file) is False
    assert get_measurement(first.id, db_path=db_file) is None

    remaining = list_measurements(db_path=db_file)
    assert remaining.count == 1
    assert remaining.avg_value == pytest.approx(12.0)


@pytest.mark.parametrize(
    "bad_title,bad_value",
    [
        ("", 10.0),
        ("   ", 10.0),
        ("Замер", True),
        ("Замер", "not-a-number"),
        ("Замер", float("nan")),
        ("Замер", float("inf")),
    ],
)
def test_validation_rejects_invalid_inputs(
    tmp_path: Path, bad_title: str, bad_value: object
) -> None:
    db_file = tmp_path / "metrics.db"
    init_db(db_file, seed=False)

    with pytest.raises(ValueError):
        insert_measurement(
            title=bad_title,
            metric_value=bad_value,  # type: ignore[arg-type]
            db_path=db_file,
        )


def test_sqlite_check_constraint_enforces_non_empty_title_at_storage_level(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "metrics.db"
    init_db(db_file, seed=False)

    with get_connection(db_file) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO measurements (title, metric_value) VALUES (?, ?)",
                ("   ", 42.0),
            )
