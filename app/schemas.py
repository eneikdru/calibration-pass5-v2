from __future__ import annotations

from enum import Enum
import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class UsageEventType(str, Enum):
    """Canonical usage event types recorded in the SQLite metrics table."""

    CREATED = "created"
    RETRIEVED = "retrieved"
    DELETED = "deleted"


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class MeasurementCreate(BaseModel):
    title: str = Field(..., min_length=1, description="Non-empty measurement title")
    metric_value: float = Field(..., description="Finite numeric measurement value")
    unit: str = Field(default="", description="Optional measurement unit")
    note: str = Field(default="", description="Optional engineering note")

    @field_validator("title")
    @classmethod
    def validate_title_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("title must not be empty or whitespace")
        return stripped

    @field_validator("metric_value", mode="before")
    @classmethod
    def reject_boolean_metric_value(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("metric_value must be a numeric value, not a boolean")
        return value

    @field_validator("metric_value", mode="after")
    @classmethod
    def validate_metric_value_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("metric_value must be a finite number")
        return value


class MeasurementResponse(BaseModel):
    id: int
    title: str
    metric_value: float
    unit: str
    note: str
    created_at: str


class MeasurementListResponse(BaseModel):
    items: list[MeasurementResponse]
    count: int
    avg_value: float


class ProductMetricsResponse(BaseModel):
    created_count: int
    retrieved_count: int
    deleted_count: int
    measurements_count: int
    avg_metric_value: float
