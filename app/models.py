"""Pydantic models — event schema aligned with challenge PDF."""

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class EventType(str, Enum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    ZONE_ENTER = "ZONE_ENTER"
    ZONE_EXIT = "ZONE_EXIT"
    ZONE_DWELL = "ZONE_DWELL"
    BILLING_QUEUE_JOIN = "BILLING_QUEUE_JOIN"
    BILLING_QUEUE_ABANDON = "BILLING_QUEUE_ABANDON"
    REENTRY = "REENTRY"


class EventMetadata(BaseModel):
    queue_depth: int | None = None
    sku_zone: str | None = None
    session_seq: int | None = None


class StoreEvent(BaseModel):
    event_id: UUID
    store_id: str
    camera_id: str
    visitor_id: str
    event_type: EventType
    timestamp: datetime
    zone_id: str | None = None
    dwell_ms: int = 0
    is_staff: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    metadata: EventMetadata = Field(default_factory=EventMetadata)

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v: Any) -> datetime:
        if isinstance(v, datetime):
            return v
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


class IngestRequest(BaseModel):
    events: list[StoreEvent] = Field(max_length=500)


class IngestResult(BaseModel):
    accepted: int
    duplicates: int
    rejected: int
    errors: list[dict[str, Any]]


class StoreMetrics(BaseModel):
    store_id: str
    unique_visitors: int
    conversion_rate: float
    avg_dwell_by_zone: dict[str, float]
    queue_depth: int
    abandonment_rate: float
    as_of: datetime


class FunnelStage(BaseModel):
    stage: str
    count: int
    drop_off_pct: float | None = None


class StoreFunnel(BaseModel):
    store_id: str
    stages: list[FunnelStage]
    session_count: int


class HeatmapZone(BaseModel):
    zone_id: str
    visit_frequency: float
    avg_dwell_ms: float


class StoreHeatmap(BaseModel):
    store_id: str
    zones: list[HeatmapZone]
    data_confidence: str  # HIGH | LOW


class AnomalySeverity(str, Enum):
    INFO = "INFO"
    WARN = "WARN"
    CRITICAL = "CRITICAL"


class Anomaly(BaseModel):
    type: str
    severity: AnomalySeverity
    message: str
    suggested_action: str
    detected_at: datetime


class StoreAnomalies(BaseModel):
    store_id: str
    anomalies: list[Anomaly]


class StoreHealthStatus(BaseModel):
    store_id: str
    last_event_at: datetime | None
    status: str  # OK | STALE_FEED | NO_DATA


class HealthResponse(BaseModel):
    status: str
    stores: list[StoreHealthStatus]
    warnings: list[str]


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None
    trace_id: str | None = None
