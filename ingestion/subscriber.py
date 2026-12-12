import json
import logging
import os
from queue import Full
from uuid import UUID

import paho.mqtt.client as mqtt

from message_trace import MessageTrace

S05_RUN_ID = os.getenv("S05_RUN_ID", os.getenv("PUBLIC_MQTT_RUN_ID", "group08-run1"))
S05_TELEMETRY_PREFIX = f"128-354/s05/{S05_RUN_ID}/telemetry/"
S05_TELEMETRY_FILTER = f"{S05_TELEMETRY_PREFIX}+"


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
            elif raw.get("device_id") not in (None, topic_device):
                raw = None
            else:
                raw = dict(raw)
                raw.setdefault("device_id", topic_device)
                raw.setdefault("type", "telemetry")
                raw.setdefault("metric", raw.get("sensor_field"))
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
