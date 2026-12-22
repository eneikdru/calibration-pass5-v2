"""Strict domain and API schemas for measurements and product usage metrics."""

from __future__ import annotations

import math
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class MetricEventType(str, Enum):
    """Closed set of tracked product usage event types."""

    CREATED = "created"
    RETRIEVED = "retrieved"
    DELETED = "deleted"


class HealthResponse(BaseModel):
    """Health check response contract."""

    status: Literal["ok"] = "ok"


class MeasurementCreate(BaseModel):
    """Input payload for creating a measurement card."""

    title: str = Field(..., min_length=1, description="Non-empty measurement title")
    metric_value: float = Field(..., description="Finite numeric measurement value")
    unit: str = Field(default="", description="Optional unit of measurement")
    note: str = Field(default="", description="Optional engineering note")

    @field_validator("title")
    @classmethod
    def validate_title_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("title must not be empty or whitespace")
        return stripped

    @field_validator("metric_value", mode="before")
    @classmethod
    def reject_boolean_metric_value(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("metric_value must be a numeric value, not boolean")
        return value

    @field_validator("metric_value")
    @classmethod
    def validate_finite_metric_value(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("metric_value must be a finite number")
        return value


class MeasurementResponse(BaseModel):
    """Persisted measurement representation."""

    id: int
    title: str
    metric_value: float
    unit: str
    note: str
    created_at: str


class MeasurementListResponse(BaseModel):
    """List of measurements with aggregate count and average value."""

    items: list[MeasurementResponse]
    count: int
    avg_value: float | None


class MetricsSummaryResponse(BaseModel):
    """Aggregate product usage counters and active measurement average."""

    created_count: int
    retrieved_count: int
    deleted_count: int
    active_measurements_count: int
    avg_metric_value: float
