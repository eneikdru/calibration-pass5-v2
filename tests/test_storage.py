"""Unit tests for the SQLite measurement storage layer."""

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
    get_db_path,
    init_db,
    insert_measurement,
    list_measurements,
)


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_db_path = os.environ.get("DB_PATH")

    def tearDown(self) -> None:
        if self._orig_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._orig_db_path

    def test_init_db_uses_default_path_when_env_unset(self) -> None:
        os.environ.pop("DB_PATH", None)
        default_file = Path(DEFAULT_DB_PATH)
        existed_before = default_file.exists()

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
            if not existed_before:
                for suffix in ("", "-wal", "-shm"):
                    candidate = Path(f"{DEFAULT_DB_PATH}{suffix}")
                    if candidate.exists():
                        candidate.unlink()

    def test_insert_and_list_measurements_with_custom_db_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            custom_db = str(Path(tmpdir) / "nested" / "custom.db")
            os.environ["DB_PATH"] = custom_db

            first = insert_measurement("temp-1", 23.5)
            second = insert_measurement("hum-2", 60)

            self.assertEqual(first["id"], 1)
            self.assertEqual(first["sensor"], "temp-1")
            self.assertAlmostEqual(float(first["value"]), 23.5, places=6)

            self.assertEqual(second["id"], 2)
            self.assertEqual(second["sensor"], "hum-2")
            self.assertAlmostEqual(float(second["value"]), 60.0, places=6)

            items = list_measurements()
            self.assertEqual(len(items), 2)
            self.assertEqual([item["id"] for item in items], [1, 2])
            self.assertEqual([item["sensor"] for item in items], ["temp-1", "hum-2"])
            self.assertAlmostEqual(float(items[0]["value"]), 23.5, places=6)
            self.assertAlmostEqual(float(items[1]["value"]), 60.0, places=6)

    def test_list_measurements_on_empty_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            os.environ["DB_PATH"] = str(Path(tmpdir) / "empty.db")
            self.assertEqual(list_measurements(), [])

    def test_validation_rejects_invalid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            os.environ["DB_PATH"] = str(Path(tmpdir) / "invalid.db")
            init_db()

            invalid_cases = [
                ("", 10.0),
                ("   ", 10.0),
                (123, 10.0),
                ("temp-1", True),
                ("temp-1", False),
                ("temp-1", "23.5"),
                ("temp-1", math.nan),
                ("temp-1", math.inf),
                ("temp-1", -math.inf),
            ]
            for sensor, value in invalid_cases:
                with self.assertRaises(ValueError):
                    insert_measurement(sensor, value)  # type: ignore[arg-type]

            self.assertEqual(list_measurements(), [])

    def test_sqlite_check_constraints_reject_corrupt_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = str(Path(tmpdir) / "constraints.db")
            init_db(db_file)

            with closing(sqlite3.connect(db_file)) as conn:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                        ("   ", 12.3),
                    )
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO measurements (sensor, value) VALUES (?, ?)",
                        ("temp-1", "not-a-number"),
                    )


if __name__ == "__main__":
    unittest.main()
