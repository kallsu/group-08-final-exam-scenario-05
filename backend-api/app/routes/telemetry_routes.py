from datetime import datetime
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Query
from app.models.utc_datetime import UtcDateTime
from fastapi import APIRouter, HTTPException, Query

# Update metric Literal in history() and latest():
METRIC_TYPE = Literal[
    "temperature", "pm25", "smoke", "leak",
    "battery_charge", "charging_power", "charger_temperature", "connector_status"
]

class TelemetryRoutes:
    """Expose read-only telemetry use cases through HTTP routes."""

    def __init__(self, service):
        self.service = service
        self.router = APIRouter(prefix="/api/v1")
        # Register bound methods so each router uses its own service instance.
        self.router.add_api_route("/health", self.health, methods=["GET"])
        self.router.add_api_route("/telemetry", self.history, methods=["GET"])
        self.router.add_api_route("/telemetry/latest", self.latest, methods=["GET"])
        self.router.add_api_route("/traces", self.traces, methods=["GET"])

    def health(self):
        """Check the API and its database."""
        try:
            return self.service.health()
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Telemetry database is temporarily unavailable",
            )
        
    def history(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        device_id: str | None = None,
        metric: METRIC_TYPE | None = None,
        limit: int = Query(500, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ):
        """Read a time-ordered page of telemetry."""
        try:
            return self.service.history(
                UtcDateTime.parse(start),
                UtcDateTime.parse(end),
                device_id,
                metric,
                limit,
                offset,
            )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Telemetry database is temporarily unavailable",
            )

    def latest(
        self,
        device_id: str | None = None,
        metric: METRIC_TYPE | None = None,
    ):
        """Read the latest observation for each device and metric."""
        try:
            return self.service.latest(device_id, metric)
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Telemetry database is temporarily unavailable",
            )

    def traces(
        self,
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=100),
        trace_id: UUID | None = None,
        event_id: UUID | None = None,
        device_id: str | None = None,
        stage: (
            Literal[
                "mqtt_received",
                "message_validated",
                "message_rejected",
                "queue_enqueued",
                "queue_enqueue_failed",
                "transform_started",
                "transform_succeeded",
                "transform_failed",
                "database_write_started",
                "database_inserted",
                "database_duplicate",
                "database_write_failed",
            ]
            | None
        ) = None,
        outcome: (
            Literal["started", "succeeded", "rejected", "duplicate", "failed"] | None
        ) = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ):
        """Read filtered ingestion stages, newest first."""
        try:
            return self.service.traces(
                dict(
                    trace_id=trace_id,
                    event_id=event_id,
                    device_id=device_id,
                    stage=stage,
                    outcome=outcome,
                    start=UtcDateTime.parse(start),
                    end=UtcDateTime.parse(end),
                ),
            page,
            page_size,
        )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Telemetry database is temporarily unavailable",
            )