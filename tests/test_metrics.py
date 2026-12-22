"""Unit and API integration tests for product metrics instrumentation."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.metrics import MetricsRepository
from app.schemas import MeasurementCreate

FIXED_TIME = datetime(2026, 12, 22, 18, 0, 0, tzinfo=timezone.utc)


def fixed_clock() -> datetime:
    return FIXED_TIME


@pytest.fixture()
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "metrics_test.db")


@pytest.fixture()
def client(db_path: str) -> TestClient:
    app = create_app(db_path=db_path, clock=fixed_clock)
    return TestClient(app)


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_metrics_returns_zero_counts_when_no_measurements(client: TestClient) -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    data = response.json()
    assert data["created_count"] == 0
    assert data["retrieved_count"] == 0
    assert data["deleted_count"] == 0
    assert data["active_measurements_count"] == 0
    assert float(data["avg_metric_value"]) == pytest.approx(0.0)


def test_post_measurement_records_created_event_in_sqlite_metrics_table(
    client: TestClient,
    db_path: str,
) -> None:
    response = client.post(
        "/api/measurements",
        json={
            "title": "CPU latency",
            "metric_value": 12.5,
            "unit": "ms",
            "note": "p95 baseline",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["title"] == "CPU latency"
    assert float(created["metric_value"]) == pytest.approx(12.5)
    assert created["created_at"] == FIXED_TIME.isoformat()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT event_type, measurement_id, metric_value, recorded_at FROM metrics"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0]["event_type"] == "created"
    assert int(rows[0]["measurement_id"]) == int(created["id"])
    assert float(rows[0]["metric_value"]) == pytest.approx(12.5)
    assert rows[0]["recorded_at"] == FIXED_TIME.isoformat()


def test_metrics_tracks_created_retrieved_deleted_and_average(
    client: TestClient,
) -> None:
    first = client.post(
        "/api/measurements",
        json={"title": "Throughput A", "metric_value": 10.0, "unit": "rps", "note": ""},
    )
    second = client.post(
        "/api/measurements",
        json={"title": "Throughput B", "metric_value": 30.0, "unit": "rps", "note": ""},
    )
    assert first.status_code == 201
    assert second.status_code == 201

    listed = client.get("/api/measurements")
    assert listed.status_code == 200
    list_data = listed.json()
    assert list_data["count"] == 2
    assert float(list_data["avg_value"]) == pytest.approx(20.0)
    assert [item["id"] for item in list_data["items"]] == [
        second.json()["id"],
        first.json()["id"],
    ]

    deleted = client.delete(f"/api/measurements/{first.json()['id']}")
    assert deleted.status_code == 204

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    metrics_data = metrics.json()
    assert metrics_data["created_count"] == 2
    assert metrics_data["retrieved_count"] == 1
    assert metrics_data["deleted_count"] == 1
    assert metrics_data["active_measurements_count"] == 1
    assert float(metrics_data["avg_metric_value"]) == pytest.approx(30.0)


def test_delete_missing_measurement_returns_404_without_recording_metric(
    client: TestClient,
) -> None:
    response = client.delete("/api/measurements/99999")
    assert response.status_code == 404

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["deleted_count"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "metric_value": 10.0},
        {"title": "   ", "metric_value": 10.0},
        {"title": "Valid", "metric_value": "not-a-number"},
        {"title": "Valid", "metric_value": True},
        {"metric_value": 10.0},
    ],
)
def test_invalid_measurement_returns_422_and_does_not_record_metric(
    client: TestClient,
    payload: dict[str, object],
) -> None:
    response = client.post("/api/measurements", json=payload)
    assert response.status_code == 422

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.json()["created_count"] == 0


def test_repository_unit_metric_collection(db_path: str) -> None:
    repo = MetricsRepository(db_path=db_path, clock=fixed_clock)

    initial = repo.get_metrics_summary()
    assert initial.created_count == 0
    assert initial.retrieved_count == 0
    assert initial.deleted_count == 0
    assert initial.active_measurements_count == 0
    assert initial.avg_metric_value == pytest.approx(0.0)

    m1 = repo.create_measurement(
        MeasurementCreate(title="Memory", metric_value=256.0, unit="MB", note="rss")
    )
    m2 = repo.create_measurement(
        MeasurementCreate(title="Memory", metric_value=512.0, unit="MB", note="peak")
    )
    listed = repo.list_measurements()
    assert listed.count == 2
    assert listed.avg_value == pytest.approx(384.0)
    assert repo.delete_measurement(m1.id) is True
    assert repo.delete_measurement(m1.id) is False

    summary = repo.get_metrics_summary()
    assert summary.created_count == 2
    assert summary.retrieved_count == 1
    assert summary.deleted_count == 1
    assert summary.active_measurements_count == 1
    assert summary.avg_metric_value == pytest.approx(m2.metric_value)
