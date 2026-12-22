"""FastAPI application for the Engineering Measurement Board API and metrics."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Response, status

from app.db import resolve_db_path
from app.metrics import ClockFn, MetricsRepository, utc_now
from app.schemas import (
    HealthResponse,
    MeasurementCreate,
    MeasurementListResponse,
    MeasurementResponse,
    MetricsSummaryResponse,
)


def create_app(
    db_path: str | None = None,
    clock: ClockFn = utc_now,
) -> FastAPI:
    """Create and configure a FastAPI instance with injectable storage and clock."""
    resolved_path = resolve_db_path(db_path)
    repository = MetricsRepository(db_path=resolved_path, clock=clock)

    application = FastAPI(
        title="Engineering Measurement Board API",
        version="0.1.0",
    )
    application.state.repository = repository

    @application.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @application.post(
        "/api/measurements",
        response_model=MeasurementResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_measurement(payload: MeasurementCreate) -> MeasurementResponse:
        return repository.create_measurement(payload)

    @application.get("/api/measurements", response_model=MeasurementListResponse)
    def list_measurements() -> MeasurementListResponse:
        return repository.list_measurements()

    @application.delete(
        "/api/measurements/{measurement_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def delete_measurement(measurement_id: int) -> Response:
        deleted = repository.delete_measurement(measurement_id)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Measurement not found",
            )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @application.get("/metrics", response_model=MetricsSummaryResponse)
    def get_metrics() -> MetricsSummaryResponse:
        return repository.get_metrics_summary()

    return application


app = create_app()
