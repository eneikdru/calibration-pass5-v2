from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3

from app.schemas import (
    MeasurementCreate,
    MeasurementListResponse,
    MeasurementResponse,
    ProductMetricsResponse,
    UsageEventType,
)

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "/tmp/metrics.db"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MeasurementRepository:
    """SQLite-backed storage for measurements and product usage metrics."""

    def __init__(
        self,
        db_path: str = DEFAULT_DB_PATH,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._db_path = db_path
        self._clock = clock or _utc_now
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS measurements (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        metric_value REAL NOT NULL,
                        unit TEXT NOT NULL DEFAULT '',
                        note TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS metrics (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL CHECK (event_type IN ('created', 'retrieved', 'deleted')),
                        measurement_id INTEGER,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_metrics_event_type ON metrics (event_type)"
                )
        except sqlite3.Error:
            logger.exception("Failed to initialize SQLite schema at %s", self._db_path)
            raise

    def create_measurement(self, payload: MeasurementCreate) -> MeasurementResponse:
        now_iso = self._clock().isoformat()
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO measurements (title, metric_value, unit, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        payload.title,
                        payload.metric_value,
                        payload.unit,
                        payload.note,
                        now_iso,
                    ),
                )
                measurement_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    INSERT INTO metrics (event_type, measurement_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (UsageEventType.CREATED.value, measurement_id, now_iso),
                )
        except sqlite3.Error:
            logger.exception("Failed to create measurement title=%r", payload.title)
            raise

        return MeasurementResponse(
            id=measurement_id,
            title=payload.title,
            metric_value=payload.metric_value,
            unit=payload.unit,
            note=payload.note,
            created_at=now_iso,
        )

    def list_measurements(self) -> MeasurementListResponse:
        now_iso = self._clock().isoformat()
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, title, metric_value, unit, note, created_at
                    FROM measurements
                    ORDER BY created_at DESC, id DESC
                    """
                ).fetchall()
                agg = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(AVG(metric_value), 0.0) AS avg_val
                    FROM measurements
                    """
                ).fetchone()
                conn.execute(
                    """
                    INSERT INTO metrics (event_type, measurement_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (UsageEventType.RETRIEVED.value, None, now_iso),
                )
        except sqlite3.Error:
            logger.exception("Failed to list measurements")
            raise

        items = [
            MeasurementResponse(
                id=int(row["id"]),
                title=str(row["title"]),
                metric_value=float(row["metric_value"]),
                unit=str(row["unit"]),
                note=str(row["note"]),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]
        return MeasurementListResponse(
            items=items,
            count=int(agg["cnt"]),
            avg_value=float(agg["avg_val"]),
        )

    def delete_measurement(self, measurement_id: int) -> bool:
        now_iso = self._clock().isoformat()
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    "DELETE FROM measurements WHERE id = ?",
                    (measurement_id,),
                )
                if cursor.rowcount == 0:
                    return False
                conn.execute(
                    """
                    INSERT INTO metrics (event_type, measurement_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (UsageEventType.DELETED.value, measurement_id, now_iso),
                )
                return True
        except sqlite3.Error:
            logger.exception("Failed to delete measurement id=%s", measurement_id)
            raise

    def get_metrics(self) -> ProductMetricsResponse:
        try:
            with self._connect() as conn:
                event_rows = conn.execute(
                    """
                    SELECT event_type, COUNT(*) AS cnt
                    FROM metrics
                    GROUP BY event_type
                    """
                ).fetchall()
                agg = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt, COALESCE(AVG(metric_value), 0.0) AS avg_val
                    FROM measurements
                    """
                ).fetchone()
        except sqlite3.Error:
            logger.exception("Failed to query product metrics")
            raise

        counts: dict[str, int] = {str(row["event_type"]): int(row["cnt"]) for row in event_rows}
        return ProductMetricsResponse(
            created_count=counts.get(UsageEventType.CREATED.value, 0),
            retrieved_count=counts.get(UsageEventType.RETRIEVED.value, 0),
            deleted_count=counts.get(UsageEventType.DELETED.value, 0),
            measurements_count=int(agg["cnt"]),
            avg_metric_value=float(agg["avg_val"]),
        )
