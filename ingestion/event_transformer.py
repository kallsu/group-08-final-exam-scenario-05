import math
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from telemetry_event import TelemetryEvent

NUMERIC_METRICS = ("temperature", "pm25", "battery_charge", "charging_power", "charger_temperature")
BOOLEAN_METRICS = ("smoke", "leak")
ENUM_METRICS = ("connector_status",)
CONNECTOR_STATES = ("connected", "locked", "unlocked", "disconnected")
SCENARIO_STATUS_VALUES = (
    "charging switch off",
    "controller limits to 7 kW",
    "fan on",
    "first confirmed reservation wins; second rejected",
    "existing reservation wins; requested cars rejected",
    "connector locked when active and unlocked after completion",
)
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
            elif metric == "scenario_status":
                if value not in SCENARIO_STATUS_VALUES:
                    raise ValueError("scenario_status is not supported")
            else:
                raise ValueError("Unknown metric")
            if "rule_metric" in raw or "rule_value" in raw:
                rule_metric, rule_value = raw.get("rule_metric"), raw.get("rule_value")
                if rule_metric not in ("battery_charge", "charging_power", "charger_temperature"):
                    raise ValueError("Invalid fixture rule metric")
                if type(rule_value) not in (int, float) or not math.isfinite(rule_value):
                    raise ValueError("Fixture rule value must be a finite number")
                lower, upper = NUMERIC_RANGES[rule_metric]
                if not lower <= rule_value <= upper:
                    raise ValueError("Fixture rule value is outside the accepted range")
                expected_status = {
                    "battery_charge": "charging switch off",
                    "charging_power": "controller limits to 7 kW",
                    "charger_temperature": "fan on",
                }[rule_metric]
                if metric != "scenario_status" or value != expected_status:
                    raise ValueError("Fixture rule result does not match its input")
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
            text_value=value if metric in ENUM_METRICS or metric == "scenario_status" else None,
            unit=raw.get("unit"),
            raw_event=raw,
        )