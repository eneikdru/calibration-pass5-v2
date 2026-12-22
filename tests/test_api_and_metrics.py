from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from app.schemas import MeasurementCreate
from app.storage import MeasurementRepository


class DeterministicClock:
    """Stepping UTC clock for reproducible timestamp assertions."""

    def __init__(self, start: datetime | None = None) -> None:
        self._current = start or datetime(2026, 12, 22, 18, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        ts = self._current
        self._current = self._current + timedelta(seconds=1)
        return ts


@pytest.fixture()
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "metrics.db")


@pytest.fixture()
def clock() -> DeterministicClock:
    return DeterministicClock()


@pytest.fixture()
def client(db_path: str, clock: DeterministicClock) -> TestClient:
    app = create_app(db_path=db_path, clock=clock)
    return TestClient(app)


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_metrics_returns_zero_counts_when_empty(client: TestClient) -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    body = response.json()
    assert body["created_count"] == 0
    assert body["retrieved_count"] == 0
    assert body["deleted_count"] == 0
    assert body["measurements_count"] == 0
    assert float(body["avg_metric_value"]) == pytest.approx(0.0)


def test_create_measurement_records_usage_event_in_sqlite_metrics_table(
    client: TestClient,
    db_path: str,
) -> None:
    response = client.post(
        "/api/measurements",
        json={
            "title": "P95 API latency",
            "metric_value": 42.5,
            "unit": "ms",
            "note": "Baseline run",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["title"] == "P95 API latency"
    assert float(created["metric_value"]) == pytest.approx(42.5)
    assert created["unit"] == "ms"
    assert created["note"] == "Baseline run"
    assert created["created_at"] == "2026-12-22T18:00:00+00:00"

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT event_type, measurement_id, created_at FROM metrics"
        ).fetchall()
    assert rows == [("created", created["id"], "2026-12-22T18:00:00+00:00")]


def test_metrics_tracks_create_retrieve_delete_and_average(client: TestClient) -> None:
    r1 = client.post(
        "/api/measurements",
        json={"title": "CPU temp", "metric_value": 60.0, "unit": "C", "note": ""},
    )
    r2 = client.post(
        "/api/measurements",
        json={"title": "GPU temp", "metric_value": 80.0, "unit": "C", "note": "load"},
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    first_id = r1.json()["id"]
    second_id = r2.json()["id"]

    list_response = client.get("/api/measurements")
    assert list_response.status_code == 200
    list_body = list_response.json()
    assert list_body["count"] == 2
    assert float(list_body["avg_value"]) == pytest.approx(70.0)
    assert [item["id"] for item in list_body["items"]] == [second_id, first_id]

    delete_response = client.delete(f"/api/measurements/{first_id}")
    assert delete_response.status_code == 204

    metrics_response = client.get("/metrics")
    assert metrics_response.status_code == 200
    metrics = metrics_response.json()
    assert metrics["created_count"] == 2
    assert metrics["retrieved_count"] == 1
    assert metrics["deleted_count"] == 1
    assert metrics["measurements_count"] == 1
    assert float(metrics["avg_metric_value"]) == pytest.approx(80.0)


def test_delete_missing_measurement_returns_404_and_does_not_record_metric(
    client: TestClient,
) -> None:
    response = client.delete("/api/measurements/99999")
    assert response.status_code == 404

    metrics = client.get("/metrics").json()
    assert metrics["deleted_count"] == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "metric_value": 10.0, "unit": "ms", "note": ""},
        {"title": "   ", "metric_value": 10.0, "unit": "ms", "note": ""},
        {"title": "Latency", "metric_value": "not-a-number", "unit": "ms", "note": ""},
        {"title": "Latency", "metric_value": True, "unit": "ms", "note": ""},
    ],
)
def test_invalid_measurement_returns_422_and_does_not_record_metric(
    client: TestClient,
    payload: dict[str, object],
) -> None:
    response = client.post("/api/measurements", json=payload)
    assert response.status_code == 422

    metrics = client.get("/metrics").json()
    assert metrics["created_count"] == 0
    assert metrics["measurements_count"] == 0


def test_repository_metric_collection_logic_unit(
    db_path: str,
    clock: DeterministicClock,
) -> None:
    repo = MeasurementRepository(db_path=db_path, clock=clock)

    initial = repo.get_metrics()
    assert initial.created_count == 0
    assert initial.retrieved_count == 0
    assert initial.deleted_count == 0
    assert initial.measurements_count == 0
    assert initial.avg_metric_value == pytest.approx(0.0)

    m1 = repo.create_measurement(
        MeasurementCreate(title="Voltage", metric_value=12.4, unit="V", note="rail 1")
    )
    m2 = repo.create_measurement(
        MeasurementCreate(title="Voltage", metric_value=12.6, unit="V", note="rail 2")
    )
    listed = repo.list_measurements()
    assert listed.count == 2
    assert listed.avg_value == pytest.approx(12.5)
    assert repo.delete_measurement(m1.id) is True
    assert repo.delete_measurement(m1.id) is False

    final = repo.get_metrics()
    assert final.created_count == 2
    assert final.retrieved_count == 1
    assert final.deleted_count == 1
    assert final.measurements_count == 1
    assert final.avg_metric_value == pytest.approx(m2.metric_value)
