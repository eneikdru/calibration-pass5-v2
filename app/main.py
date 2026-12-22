from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import logging
import os

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.schemas import (
    HealthResponse,
    MeasurementCreate,
    MeasurementListResponse,
    MeasurementResponse,
    ProductMetricsResponse,
)
from app.storage import DEFAULT_DB_PATH, MeasurementRepository

logger = logging.getLogger(__name__)


def create_app(
    db_path: str | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    resolved_db_path = db_path or os.getenv("METRICS_DB_PATH", DEFAULT_DB_PATH)
    repository = MeasurementRepository(db_path=resolved_db_path, clock=clock)

    application = FastAPI(
        title="Engineering Measurement Board API",
        version="0.1.0",
    )
    application.state.repository = repository

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        logger.warning(
            "Validation error on %s %s: %s",
            request.method,
            request.url.path,
            exc.errors(),
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": jsonable_encoder(exc.errors())},
        )

    @application.get("/health", response_model=HealthResponse)
    def health_check() -> HealthResponse:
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
            logger.info("Measurement id=%s not found for deletion", measurement_id)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Measurement not found",
            )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @application.get("/metrics", response_model=ProductMetricsResponse)
    def get_metrics() -> ProductMetricsResponse:
        return repository.get_metrics()

    return application


app = create_app()
