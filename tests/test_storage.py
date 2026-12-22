"""Unit tests for the standard-library SQLite measurement storage layer."""

from __future__ import annotations

from contextlib import closing
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.storage import (
    DEFAULT_DB_PATH,
    MeasurementValidationError,
    get_db_path,
    init_db,
    insert_measurement,
    list_measurements,
)


class MeasurementStorageTest(unittest.TestCase):
    """Verify schema initialization, durability, querying, and validation invariants."""

    def setUp(self) -> None:
        self._original_db_path = os.environ.get("DB_PATH")
        self._temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        if self._original_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._original_db_path
        self._temp_dir.cleanup()

    def test_default_db_path_initializes_measurements_schema(self) -> None:
        os.environ.pop("DB_PATH", None)
        default_file = Path(DEFAULT_DB_PATH)
        preexisted = default_file.exists()

        try:
            self.assertEqual(get_db_path(), "/tmp/measurements.db")
            resolved = init_db()
            self.assertEqual(resolved, "/tmp/measurements.db")
            self.assertTrue(default_file.exists())

            with closing(sqlite3.connect(resolved)) as conn:
                columns = [
                    row[1]
                    for row in conn.execute("PRAGMA table_info(measurements)").fetchall()
                ]
            self.assertEqual(columns, ["id", "sensor", "value"])
        finally:
            if not preexisted:
                for suffix in ("", "-wal", "-shm"):
                    candidate = Path(f"{DEFAULT_DB_PATH}{suffix}")
                    if candidate.exists():
                        candidate.unlink()

    def test_empty_database_returns_empty_list(self) -> None:
        custom_path = str(Path(self._temp_dir.name) / "empty.db")
        os.environ["DB_PATH"] = custom_path

        items = list_measurements()
        self.assertEqual(items, [])

    def test_insert_and_list_measurements_with_custom_db_path(self) -> None:
        custom_path = str(Path(self._temp_dir.name) / "nested" / "custom.db")
        os.environ["DB_PATH"] = custom_path

        first = insert_measurement("temp-1", 23.5)
        second = insert_measurement("pressure-2", 101)

        self.assertEqual(first["id"], 1)
        self.assertEqual(first["sensor"], "temp-1")
        self.assertAlmostEqual(float(first["value"]), 23.5, places=6)

        self.assertEqual(second["id"], 2)
        self.assertEqual(second["sensor"], "pressure-2")
        self.assertAlmostEqual(float(second["value"]), 101.0, places=6)

        items = list_measurements()
        self.assertEqual(len(items), 2)
        self.assertEqual([item["id"] for item in items], [1, 2])
        self.assertEqual([item["sensor"] for item in items], ["temp-1", "pressure-2"])
        self.assertAlmostEqual(float(items[0]["value"]), 23.5, places=6)
        self.assertAlmostEqual(float(items[1]["value"]), 101.0, places=6)

    def test_wal_journal_mode_and_stable_autoincrement_ids(self) -> None:
        custom_path = str(Path(self._temp_dir.name) / "durable.db")
        os.environ["DB_PATH"] = custom_path

        init_db()
        with closing(sqlite3.connect(custom_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")

        first = insert_measurement("temp-1", 10.0)
        with closing(sqlite3.connect(custom_path)) as conn:
            with conn:
                conn.execute("DELETE FROM measurements WHERE id = ?", (first["id"],))
        second = insert_measurement("temp-1", 11.0)
        self.assertGreater(int(second["id"]), int(first["id"]))

    def test_invalid_inputs_are_rejected_without_persisting_rows(self) -> None:
        custom_path = str(Path(self._temp_dir.name) / "validation.db")
        os.environ["DB_PATH"] = custom_path

        invalid_cases: list[tuple[object, object]] = [
            ("", 23.5),
            ("   ", 23.5),
            (123, 23.5),
            ("temp-1", True),
            ("temp-1", False),
            ("temp-1", "23.5"),
            ("temp-1", math.nan),
            ("temp-1", math.inf),
            ("temp-1", -math.inf),
        ]

        for sensor, value in invalid_cases:
            with self.subTest(sensor=sensor, value=value):
                with self.assertRaises(MeasurementValidationError):
                    insert_measurement(sensor, value)  # type: ignore[arg-type]

        self.assertEqual(list_measurements(), [])


if __name__ == "__main__":
    unittest.main()
