"""SQLite repository for measurements and atomic product usage metric collection."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone

from app.db import get_connection, init_db
from app.schemas import (
    MeasurementCreate,
    MeasurementListResponse,
    MeasurementResponse,
    MetricEventType,
    MetricsSummaryResponse,
)

logger = logging.getLogger(__name__)

ClockFn = Callable[[], datetime]


def utc_now() -> datetime:
    """Default UTC clock provider."""
    return datetime.now(timezone.utc)


class MetricsRepository:
    """Manages measurement CRUD and records usage events in the SQLite metrics table."""

    def __init__(self, db_path: str, clock: ClockFn = utc_now) -> None:
        self.db_path = db_path
        self._clock = clock
        init_db(self.db_path)

    def _now_iso(self) -> str:
        return self._clock().isoformat()

    def _record_event(
        self,
        conn: sqlite3.Connection,
        event_type: MetricEventType,
        measurement_id: int | None = None,
        metric_value: float | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO metrics (event_type, measurement_id, metric_value, recorded_at)
            VALUES (?, ?, ?, ?)
            """,
            (event_type.value, measurement_id, metric_value, self._now_iso()),
        )

    def create_measurement(self, payload: MeasurementCreate) -> MeasurementResponse:
        """Create a measurement and atomically record a 'created' usage event."""
        created_at = self._now_iso()
        with get_connection(self.db_path) as conn:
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
                    created_at,
                ),
            )
            measurement_id = int(cursor.lastrowid)
            self._record_event(
                conn,
                event_type=MetricEventType.CREATED,
                measurement_id=measurement_id,
                metric_value=payload.metric_value,
            )

        return MeasurementResponse(
            id=measurement_id,
            title=payload.title,
            metric_value=payload.metric_value,
            unit=payload.unit,
            note=payload.note,
            created_at=created_at,
        )

    def list_measurements(self) -> MeasurementListResponse:
        """Return all measurements newest-first with aggregates and record a 'retrieved' event."""
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, title, metric_value, unit, note, created_at
                FROM measurements
                ORDER BY created_at DESC, id DESC
                """
            ).fetchall()
            agg_row = conn.execute(
                "SELECT COUNT(*) AS cnt, AVG(metric_value) AS avg_val FROM measurements"
            ).fetchone()
            self._record_event(conn, event_type=MetricEventType.RETRIEVED)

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
        count = int(agg_row["cnt"]) if agg_row is not None else 0
        raw_avg = agg_row["avg_val"] if agg_row is not None else None
        avg_value = float(raw_avg) if raw_avg is not None else None

        return MeasurementListResponse(items=items, count=count, avg_value=avg_value)

    def delete_measurement(self, measurement_id: int) -> bool:
        """Delete a measurement by id and record a 'deleted' event only if it existed."""
        with get_connection(self.db_path) as conn:
            existing = conn.execute(
                "SELECT metric_value FROM measurements WHERE id = ?",
                (measurement_id,),
            ).fetchone()
            if existing is None:
                return False

            cursor = conn.execute(
                "DELETE FROM measurements WHERE id = ?",
                (measurement_id,),
            )
            if cursor.rowcount != 1:
                return False

            self._record_event(
                conn,
                event_type=MetricEventType.DELETED,
                measurement_id=measurement_id,
                metric_value=float(existing["metric_value"]),
            )
            return True

    def get_metrics_summary(self) -> MetricsSummaryResponse:
        """Return aggregate usage event counts and average metric_value without side effects."""
        with get_connection(self.db_path) as conn:
            event_rows = conn.execute(
                """
                SELECT event_type, COUNT(*) AS cnt
                FROM metrics
                GROUP BY event_type
                """
            ).fetchall()
            measurement_row = conn.execute(
                "SELECT COUNT(*) AS cnt, AVG(metric_value) AS avg_val FROM measurements"
            ).fetchone()

        counts: dict[str, int] = {
            MetricEventType.CREATED.value: 0,
            MetricEventType.RETRIEVED.value: 0,
            MetricEventType.DELETED.value: 0,
        }
        for row in event_rows:
            event_type = str(row["event_type"])
            if event_type in counts:
                counts[event_type] = int(row["cnt"])

        active_count = int(measurement_row["cnt"]) if measurement_row is not None else 0
        raw_avg = measurement_row["avg_val"] if measurement_row is not None else None
        avg_metric_value = float(raw_avg) if raw_avg is not None else 0.0

        return MetricsSummaryResponse(
            created_count=counts[MetricEventType.CREATED.value],
            retrieved_count=counts[MetricEventType.RETRIEVED.value],
            deleted_count=counts[MetricEventType.DELETED.value],
            active_measurements_count=active_count,
            avg_metric_value=avg_metric_value,
        )
