"""Focused unit tests for the SQLite measurement storage layer (stdlib unittest)."""

from __future__ import annotations

import math
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage import (
    DEFAULT_DB_PATH,
    get_db_path,
    init_db,
    insert_measurement,
    list_measurements,
)


class TestMeasurementStorage(unittest.TestCase):
    """Verify schema initialization, durability, ordering, and validation invariants."""

    def setUp(self) -> None:
        self._orig_db_path = os.environ.get("DB_PATH")
        self._temp_dir = tempfile.TemporaryDirectory()
        self.custom_db_path = str(Path(self._temp_dir.name) / "custom_measurements.db")

    def tearDown(self) -> None:
        if self._orig_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._orig_db_path
        self._temp_dir.cleanup()

    def test_init_db_uses_default_path_when_db_path_unset(self) -> None:
        os.environ.pop("DB_PATH", None)
        self.assertEqual(get_db_path(), DEFAULT_DB_PATH)

        resolved = init_db()
        self.assertEqual(resolved, DEFAULT_DB_PATH)
        self.assertTrue(Path(DEFAULT_DB_PATH).exists())

        conn = sqlite3.connect(DEFAULT_DB_PATH)
        try:
            columns = {
                row[1]: row[2].upper()
                for row in conn.execute("PRAGMA table_info(measurements)").fetchall()
            }
        finally:
            conn.close()

        self.assertEqual(set(columns.keys()), {"id", "sensor", "value"})
        self.assertEqual(columns["id"], "INTEGER")
        self.assertEqual(columns["sensor"], "TEXT")
        self.assertEqual(columns["value"], "REAL")

    def test_insert_and_list_measurements_with_custom_db_path(self) -> None:
        os.environ["DB_PATH"] = self.custom_db_path
        init_db()

        first = insert_measurement("temp-1", 23.5)
        second = insert_measurement("pressure-2", 101.25)

        self.assertEqual(first["id"], 1)
        self.assertEqual(first["sensor"], "temp-1")
        self.assertAlmostEqual(first["value"], 23.5, places=6)

        self.assertEqual(second["id"], 2)
        self.assertEqual(second["sensor"], "pressure-2")
        self.assertAlmostEqual(second["value"], 101.25, places=6)

        # Re-open via list_measurements to verify durable persistence and stable IDs.
        items = list_measurements()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], 1)
        self.assertEqual(items[0]["sensor"], "temp-1")
        self.assertAlmostEqual(items[0]["value"], 23.5, places=6)
        self.assertEqual(items[1]["id"], 2)
        self.assertEqual(items[1]["sensor"], "pressure-2")
        self.assertAlmostEqual(items[1]["value"], 101.25, places=6)

    def test_list_measurements_returns_empty_list_on_empty_database(self) -> None:
        os.environ["DB_PATH"] = self.custom_db_path
        items = list_measurements()
        self.assertEqual(items, [])

    def test_insert_measurement_rejects_invalid_inputs(self) -> None:
        os.environ["DB_PATH"] = self.custom_db_path
        init_db()

        with self.assertRaises(ValueError):
            insert_measurement("", 23.5)
        with self.assertRaises(ValueError):
            insert_measurement("   ", 23.5)
        with self.assertRaises(ValueError):
            insert_measurement(123, 23.5)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            insert_measurement("temp-1", True)
        with self.assertRaises(ValueError):
            insert_measurement("temp-1", "23.5")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            insert_measurement("temp-1", math.nan)
        with self.assertRaises(ValueError):
            insert_measurement("temp-1", math.inf)

        self.assertEqual(list_measurements(), [])

    def test_schema_check_constraints_reject_invalid_direct_sql(self) -> None:
        os.environ["DB_PATH"] = self.custom_db_path
        init_db()

        conn = sqlite3.connect(self.custom_db_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                    ("   ", 10.0),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                    ("temp-1", "not-a-number"),
                )
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
