import math
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from telemetry_event import TelemetryEvent

NUMERIC_METRICS = ("temperature", "pm25", "battery_charge", "charging_power", "charger_temperature")
BOOLEAN_METRICS = ("smoke", "leak")
ENUM_METRICS = ("connector_status",)
CONNECTOR_STATES = ("connected", "locked", "unlocked", "disconnected")
NUMERIC_RANGES = {
    "temperature": (18, 50),
    "pm25": (0, 100),
    "battery_charge": (0, 100),
    "charging_power": (0, 50),
    "charger_temperature": (-10, 100),
}


class EventTransformer:
    """Validate Gateway envelopes and convert them into telemetry entities."""

    def validate(self, raw, *, allow_text_event_id=False):
        """Reject malformed identities, timestamps, metrics, and value types.

        Lesson 11 baseline events keep UUID IDs. Only the published S05 MQTT
        namespace may use its fixed human-readable fixture IDs.
        """
        if not isinstance(raw, dict) or raw.get("type") != "telemetry":
            raise ValueError("Expected a telemetry envelope")
        try:
            event_id = raw["event_id"]
            if type(event_id) is not str or not event_id.strip() or len(event_id) > 200:
                raise ValueError("event_id must be a non-empty string of at most 200 characters")
            if not allow_text_event_id:
                UUID(event_id)
            # UUIDs remain required for the Lesson 11 baseline. S05 fixture IDs
            # such as s05-trace-01 are preserved verbatim only on S05 topics.
            if "trace_id" in raw:
                UUID(str(raw["trace_id"]))
            device, metric, value, timestamp = (raw[k] for k in ("device_id", "metric", "value", "timestamp"))
            if not isinstance(device, str) or not device.strip():
                raise ValueError("device_id must be a non-empty string")
            self.parse_timestamp(timestamp)
            if metric in NUMERIC_METRICS:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError("numeric metric requires a finite number")
                lower, upper = NUMERIC_RANGES[metric]
                if not lower <= value <= upper:
                    raise ValueError(f"{metric} value is outside the accepted range")
            elif metric in BOOLEAN_METRICS:
                if type(value) is not bool:
                    raise ValueError("Boolean metric requires a Boolean value")
            elif metric in ENUM_METRICS:
                if value not in CONNECTOR_STATES:
                    raise ValueError("connector_status must be a supported connector state")
            else:
                raise ValueError("Unknown metric")
            if raw.get("unit") is not None and not isinstance(raw["unit"], str):
                raise ValueError("unit must be a string or null")
        except (KeyError, TypeError, OverflowError, OSError) as exc:
            raise ValueError("Invalid telemetry envelope") from exc

    @staticmethod
    def parse_timestamp(value):
        """Accept Unix seconds or an ISO-8601 timestamp with an explicit zone."""
        if type(value) is int and value >= 0:
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timestamp must include a timezone")
            return parsed.astimezone(timezone.utc)
        raise ValueError("timestamp must be Unix seconds or timezone-aware ISO-8601")

    def transform(self, raw):
        """Convert a validated envelope without changing its original data."""
        metric, value = raw["metric"], raw["value"]
        try:
            event_id = UUID(raw["event_id"])
        except ValueError:
            event_id = raw["event_id"]
        return TelemetryEvent(
            event_id=event_id,
            device_id=raw["device_id"],
            metric=metric,
            observed_at=self.parse_timestamp(raw["timestamp"]),
            numeric_value=Decimal(str(value)) if metric in NUMERIC_METRICS else None,
            boolean_value=value if metric in BOOLEAN_METRICS else None,
            text_value=value if metric in ENUM_METRICS else None,
            unit=raw.get("unit"),
            raw_event=raw,
        )