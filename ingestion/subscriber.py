import json
import logging
import os
from queue import Full
from datetime import datetime
from uuid import UUID

import paho.mqtt.client as mqtt

from message_trace import MessageTrace

S05_RUN_ID = os.getenv("S05_RUN_ID", os.getenv("PUBLIC_MQTT_RUN_ID", "group08-run1"))
S05_TELEMETRY_PREFIX = f"128-354/s05/{S05_RUN_ID}/telemetry/"
S05_TELEMETRY_FILTER = f"{S05_TELEMETRY_PREFIX}+"

SCENARIO_STATUS_VALUES = {
    "battery_rule": "charging switch off",
    "power_rule": "controller limits to 7 kW",
    "temperature_rule": "fan on",
    "reservation_status": "first confirmed reservation wins; second rejected",
    "session_status": "connector locked when active and unlocked after completion",
}


def normalize_s05_payload(raw, topic_device):
    """Translate documented fixture variants to the canonical telemetry shape."""
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object")
    if raw.get("device_id") not in (None, topic_device):
        raise ValueError("Topic device_id does not match payload")

    normalized = dict(raw)
    normalized.setdefault("device_id", topic_device)
    normalized.setdefault("type", "telemetry")

    metric = raw.get("sensor_field")
    if metric is None:
        metric = raw.get("metric")
    reservation_fields = {"first_car", "second_car", "charger_id", "slot_utc"}
    if reservation_fields.intersection(raw.keys()) and (
            metric is not None or not reservation_fields <= raw.keys()):
        raise ValueError("Reservation fields are valid only in the reservation fixture")
    if metric is None:
        for field, candidate, result in (
            ("battery_pct", "battery_charge", "battery_rule"),
            ("power_kw", "charging_power", "power_rule"),
            ("temperature_deg_c", "charger_temperature", "temperature_rule"),
        ):
            if field in raw:
                metric = "scenario_status"
                normalized["rule_metric"] = candidate
                normalized["rule_value"] = raw[field]
                normalized["value"] = SCENARIO_STATUS_VALUES[result]
                normalized["unit"] = "status"
                break

    if metric is None and reservation_fields <= raw.keys():
        if (raw.get("charger_id") != "CHARGER-01"
                or raw.get("first_car") not in ("CAR-01", "CAR-02")
                or raw.get("second_car") not in ("CAR-01", "CAR-02")
                or raw.get("first_car") == raw.get("second_car")):
            raise ValueError("Invalid reservation fixture")
        try:
            slot_time = raw["slot_utc"]
            parsed_slot = datetime.fromisoformat(slot_time.replace("Z", "+00:00"))
            if parsed_slot.tzinfo is None:
                raise ValueError("slot_utc must include a timezone")
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("Invalid reservation slot") from exc
        metric = "scenario_status"
        normalized["value"] = SCENARIO_STATUS_VALUES["reservation_status"]
        normalized["unit"] = "status"
    elif metric is None and raw.get("session") == "active_then_complete":
        metric = "scenario_status"
        normalized["value"] = SCENARIO_STATUS_VALUES["session_status"]
        normalized["unit"] = "status"

    normalized["metric"] = metric
    if "unit" not in normalized and metric is not None:
        normalized["unit"] = {
            "battery_charge": "%",
            "charging_power": "kW",
            "charger_temperature": "deg C",
            "connector_status": "enum",
        }.get(metric, "status" if metric == "scenario_status" else None)
    return normalized


class Subscriber:
    """Receive Gateway messages and enqueue valid telemetry with its trace."""

    def __init__(self, host, port, queue, store, transformer, index, subscribers):
        self.s05_topic = S05_TELEMETRY_FILTER
        self.s05_prefix = S05_TELEMETRY_PREFIX
        self.host, self.port, self.queue = host, port, queue
        self.store, self.transformer = store, transformer
        run_id = os.getenv("PUBLIC_MQTT_RUN_ID")
        namespace = f"iot-class/{run_id}/gw" if run_id else "my-house/gw"
        # Every participant/process has a distinct, run-scoped external client ID.
        client_id = f"s05-{S05_RUN_ID}-ingestion-{index}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.topic = f"$share/ingestion/{namespace}/out" if subscribers > 1 else f"{namespace}/out"

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            logging.error("MQTT connection failed: %s", reason_code)
            return
        client.subscribe(self.topic, qos=1)
        logging.info("Subscribed to %s", self.topic)
        client.subscribe(self.s05_topic, qos=1)
        logging.info("Subscribed to %s", self.s05_topic)

    def on_message(self, client, userdata, message):
        # S05 fixtures use the published scenario shape (sensor_field and an
        # ISO-8601 timestamp). Adapt that input to the typed ingestion envelope
        # while retaining its original event ID, device ID, timestamp and fields.
        is_s05_message = message.topic.startswith(self.s05_prefix)
        try:
            raw = json.loads(message.payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raw = None

        if isinstance(raw, dict) and is_s05_message:
            topic_device = message.topic[len(self.s05_prefix):]
            if not topic_device or "/" in topic_device:
                raw = None
            else:
                try:
                    raw = normalize_s05_payload(raw, topic_device)
                except ValueError:
                    raw = None
            if raw is None:
                pass
            elif raw.get("device_id") != topic_device:
                raw = None
        if isinstance(raw, dict) and raw.get("type") in ("status", "status_snapshot", "command_sent", "error"):
            return
        event_id, trace_id = None, None
        if isinstance(raw, dict):
            candidate_id = raw.get("event_id")
            if isinstance(candidate_id, str) and candidate_id.strip():
                try:
                    event_id = UUID(candidate_id)
                except ValueError:
                    event_id = candidate_id
            try:
                trace_id = UUID(str(raw.get("trace_id")))
            except (ValueError, TypeError):
                pass
        device_id = raw.get("device_id") if isinstance(raw, dict) and isinstance(raw.get("device_id"), str) else None
        trace = MessageTrace(event_id, trace_id, device_id, raw)
        trace.record(self.store, "mqtt_received", "succeeded")
        try:
            if is_s05_message:
                self.transformer.validate(raw, allow_text_event_id=True)
            else:
                self.transformer.validate(raw)
        except (ValueError, TypeError) as exc:
            trace.record(self.store, "message_rejected", "rejected", error=exc)
            return
        trace.record(self.store, "message_validated", "succeeded")
        try:
            # The lock prevents a worker from recording a stage before enqueue.
            with trace.lock:
                trace.mark_enqueued()
                self.queue.put_nowait((raw, trace))
                trace.record(self.store, "queue_enqueued", "succeeded")
        except Full as exc:
            trace.record(self.store, "queue_enqueue_failed", "failed", error=exc)

    def run(self):
        """Run the subscriber network loop, reconnecting after broker outages."""
        self.client.connect_async(self.host, self.port, keepalive=60)
        self.client.loop_forever(retry_first_connection=True)
