"""Gateway bridge between device topics and the application topics."""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections import deque
from threading import Lock

import paho.mqtt.client as mqtt

from configurations.constants import (
    APPLICATION_IN, APPLICATION_OUT, S05_NAMESPACE, S05_RUN_ID, TOPIC_ROOT,
    s05_state_topic, s05_telemetry_topic,
)
from configurations.device_registry import (
    ACTUATOR_IDS, SENSOR_METRICS, parse_application_command, parse_actuator_status,
    sensor_matches, validate_command, validate_uuid,
)
from configurations.s05_command_auth import verify_s05_command
from mqtt_connection import MqttConnection
from registration_client import RegistrationClient

logger = logging.getLogger(__name__)


class Gateway:
    """Check device messages and relay them between devices and Application."""

    def __init__(self, id: str, registration=None) -> None:
        self.id = id
        self.registration = registration if registration is not None else RegistrationClient()
        self.statuses: dict[str, bool] = {}
        self._s05_command_ids: set[str] = set()
        self._s05_command_order = deque()
        self._s05_command_lock = Lock()
        self.private_mqtt = MqttConnection(
            f"{id}-private", self._on_private_connect, self._on_private_message,
            host=os.getenv("PRIVATE_MQTT_HOST", "localhost"),
            port=int(os.getenv("PRIVATE_MQTT_PORT", "1883")),
        )
        self.public_mqtt = MqttConnection(
            f"s05-{S05_RUN_ID}-gateway", self._on_public_connect, self._on_public_message,
            host=os.getenv("PUBLIC_MQTT_HOST", "public-broker"),
            port=int(os.getenv("PUBLIC_MQTT_PORT", "1883")),
        )

    def start(self) -> None:
        self.registration.start()
        self.public_mqtt.start()
        self.private_mqtt.start()

    def stop(self) -> None:
        self.registration.stop()
        self.private_mqtt.stop()
        self.public_mqtt.stop()

    def _on_private_connect(self, client: mqtt.Client) -> None:
        # + is MQTT's wildcard for exactly one topic level (here, a device ID).
        # These subscriptions receive every configured metric route; the
        # registry check below still rejects unknown IDs or wrong metrics.
        for metric in SENSOR_METRICS:
            client.subscribe(f"{TOPIC_ROOT}/+/{metric}", qos=1)

        client.subscribe(f"{TOPIC_ROOT}/+/status", qos=1)

    def _on_public_connect(self, client: mqtt.Client) -> None:
        client.subscribe(APPLICATION_IN, qos=1)
        client.subscribe(f"{S05_NAMESPACE}/command/+", qos=1)

    def _send(self, data: dict) -> None:
        # All application-facing events share the /out topic as JSON text.
        # Paho's in-flight QoS 1 retry keeps this serialised envelope and ID.
        result = self.public_mqtt.client.publish(APPLICATION_OUT, json.dumps(data), qos=1)
        if data.get("type") == "telemetry":
            if result.rc == mqtt.MQTT_ERR_SUCCESS:
                logger.info("Queued telemetry publication event_id=%s device_id=%s", data["event_id"], data["device_id"])
            else:
                logger.error("Telemetry publication failed event_id=%s rc=%s", data["event_id"], result.rc)

    def _on_public_message(self, client: mqtt.Client, message: mqtt.MQTTMessage) -> None:
        # Public clients can request commands, but cannot supply sensor readings.
        if message.topic == APPLICATION_IN and not getattr(message, "retain", False):
            self._handle_command(message.payload)
            return
        prefix = f"{S05_NAMESPACE}/command/"
        if (message.topic.startswith(prefix) and "/" not in message.topic[len(prefix):]
                and not getattr(message, "retain", False)):
            self._handle_s05_command(message.topic[len(prefix):], message.payload)

    def _on_private_message(self, client: mqtt.Client, message: mqtt.MQTTMessage) -> None:
        # A device route has four parts: my-house / gw / device ID / metric.
        parts = message.topic.split("/")
        if len(parts) != 4 or parts[:2] != ["my-house", "gw"]:
            return
        device_id, metric = parts[2:]
        if not self.registration.admits(device_id):
            return

        try:
            payload = json.loads(message.payload)

        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("Invalid JSON on %s", message.topic)
            return

        if metric in SENSOR_METRICS:
            # Forward only readings that match a configured sensor and metric.
            if not self._valid_sensor_message(device_id, metric, payload):
                logger.warning("Invalid sensor data on %s: %r", message.topic, payload)
                return

            event = {
                "type": "telemetry",
                "event_id": str(uuid.uuid4()),
                "device_id": device_id,
                "metric": metric,
                "value": payload["value"],
                "timestamp": payload["timestamp"]}

            if metric == "temperature":
                event["unit"] = payload["unit"]
            else:
                event["unit"] = {
                    "battery_charge": "%",
                    "charging_power": "kW",
                    "charger_temperature": "deg C",
                    "connector_status": "enum",
                }.get(metric)

            if metric in {"battery_charge", "charging_power", "charger_temperature", "connector_status"}:
                # S05 telemetry uses its own public topic family. Ingestion
                # subscribes to this exact run-scoped namespace.
                result = self.public_mqtt.client.publish(
                    s05_telemetry_topic(device_id), json.dumps(event), qos=1
                )
                if result.rc != mqtt.MQTT_ERR_SUCCESS:
                    logger.error("S05 telemetry publication failed event_id=%s rc=%s", event["event_id"], result.rc)
            else:
                self._send(event)

        elif metric == "status" and device_id in ACTUATOR_IDS:
            if getattr(message, "retain", False):
                return
            if device_id == "CHARGER-01":
                self._handle_ev_report(payload)
                return
            try:
                status = parse_actuator_status(payload)
            except ValueError:
                return
            # Status is the actuator's reported value, not proof that a prior
            # command was delivered just because the Gateway published it.
            self.statuses[device_id] = status["value"]
            self._send({"type": "status", "device_id": device_id, **status})
            # retain=True asks the broker to store the latest snapshot so a
            # newly connected Application can receive it after subscribing.
            self.public_mqtt.client.publish(
                APPLICATION_OUT,
                json.dumps({"type": "status_snapshot", "values": self.statuses}),
                qos=1,
                retain=True,
            )

    def _handle_s05_command(self, topic_device: str, payload: bytes) -> None:
        """Accept only server-signed S05 commands; MQTT role claims are ignored."""
        try:
            data = json.loads(payload)
            required = {
                "event_id", "command_id", "run_id", "device_id", "command", "value", "signature"
            }
            optional = {"trigger_metric", "trigger_value", "source_event_id"}
            if (not isinstance(data, dict) or not required <= data.keys()
                    or data.keys() - required - optional
                    or data["device_id"] != topic_device
                    or topic_device != "CHARGER-01"
                    or type(data["event_id"]) is not str
                    or not 1 <= len(data["event_id"]) <= 200
                    or not verify_s05_command(data, run_id=S05_RUN_ID)):
                raise ValueError("Unauthorized or malformed S05 command")
            validate_uuid(data["command_id"])
            validate_command(data["device_id"], data["command"], data["value"])
            if ("trigger_metric" in data) != ("trigger_value" in data):
                raise ValueError("Invalid rule trigger")
            if "trigger_metric" in data:
                metric, value = data["trigger_metric"], data["trigger_value"]
                if metric in ("battery_charge", "charging_power", "charger_temperature"):
                    if (type(value) not in (int, float)
                            or not self._valid_sensor_message(
                                {"battery_charge": "CAR-01", "charging_power": "CAR-01-PWR",
                                 "charger_temperature": "CAR-01-TEMP"}[metric],
                                metric,
                                {"sensor_id": {"battery_charge": "CAR-01", "charging_power": "CAR-01-PWR",
                                               "charger_temperature": "CAR-01-TEMP"}[metric],
                                 "value": value, "timestamp": 0},
                            )):
                        raise ValueError("Invalid rule trigger")
                elif metric == "connector_status":
                    if value not in ("connected", "locked", "unlocked", "disconnected"):
                        raise ValueError("Invalid rule trigger")
                elif metric == "scenario_status":
                    if value != "connector locked when active and unlocked after completion":
                        raise ValueError("Invalid rule trigger")
                else:
                    raise ValueError("Invalid rule trigger")
            source_event_id = data.get("source_event_id")
            if source_event_id is not None and (
                    type(source_event_id) is not str or not source_event_id or len(source_event_id) > 200):
                raise ValueError("Invalid source event ID")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            logger.warning("Rejected S05 command (%s)", type(exc).__name__)
            return

        if not self.registration.admits(topic_device):
            logger.warning("Rejected S05 command because charger registration is unavailable")
            return

        command_id = data["command_id"]
        with self._s05_command_lock:
            if command_id in self._s05_command_ids:
                logger.warning("Rejected duplicate S05 command command_id=%s", command_id)
                return
            if len(self._s05_command_order) == 4096:
                self._s05_command_ids.remove(self._s05_command_order.popleft())
            self._s05_command_order.append(command_id)
            self._s05_command_ids.add(command_id)

        device_command = {
            "command": data["command"],
            "value": data["value"],
            "command_id": data["command_id"],
        }
        for field in ("trigger_metric", "trigger_value", "source_event_id"):
            if field in data:
                device_command[field] = data[field]
        device_command.setdefault("source_event_id", data["event_id"])
        result = self.private_mqtt.client.publish(
            f"{TOPIC_ROOT}/{topic_device}/command",
            json.dumps(device_command),
            qos=1,
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            with self._s05_command_lock:
                self._s05_command_ids.discard(command_id)
                try:
                    self._s05_command_order.remove(command_id)
                except ValueError:
                    pass
            logger.error("S05 command publication failed command_id=%s", data["command_id"])

    def _handle_ev_report(self, payload: object) -> None:
        required = {
            "type", "device_id", "command_id", "source_event_id", "command",
            "reported_state", "states", "effect",
        }
        if (not isinstance(payload, dict) or set(payload) != required
                or payload.get("type") != "ev_state"
                or payload.get("device_id") != "CHARGER-01"
                or type(payload.get("command_id")) is not str
                or type(payload.get("reported_state")) is not str
                or type(payload.get("states")) is not dict
                or type(payload.get("effect")) is not dict):
            logger.warning("Rejected invalid EV state report")
            return
        try:
            validate_uuid(payload["command_id"])
        except ValueError:
            logger.warning("Rejected invalid EV state correlation")
            return
        state = {
            "event_id": payload["source_event_id"] or payload["command_id"],
            "command_id": payload["command_id"],
            "source_event_id": payload["source_event_id"],
            "run_id": S05_RUN_ID,
            "device_id": payload["device_id"],
            "command": payload["command"],
            "reported_state": payload["reported_state"],
            "states": payload["states"],
            "effect": payload["effect"],
        }
        result = self.public_mqtt.client.publish(
            s05_state_topic("CHARGER-01"), json.dumps(state), qos=1, retain=False
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.error("S05 state publication failed command_id=%s", payload["command_id"])

    @staticmethod
    def _valid_sensor_message(device_id: str, metric: str, payload: object) -> bool:
        """Check the topic, sensor ID, required fields, and value range."""

        # @staticmethod means this check needs no Gateway instance (self).
        if not sensor_matches(device_id, metric):
            return False

        if not isinstance(payload, dict) or payload.get("sensor_id") != device_id:
            return False

        expected_keys = {"sensor_id", "value", "timestamp"}

        if metric == "temperature":
            expected_keys.add("unit")
            if payload.get("unit") != "C":
                return False

        # Exact keys and types reject extra fields and JSON booleans where an
        # integer timestamp or PM2.5 reading is expected.
        if set(payload) != expected_keys or type(payload["timestamp"]) is not int or payload["timestamp"] < 0:
            return False

        # Read the value before any metric-specific validation. The previous
        # version referenced `value` first for EV metrics, raising UnboundLocalError.
        value = payload["value"]

        if metric == "battery_charge":
            return type(value) in (int, float) and 0 <= value <= 100

        if metric == "charging_power":
            return type(value) in (int, float) and 0 <= value <= 50

        if metric == "charger_temperature":
            return type(value) in (int, float) and -10 <= value <= 100

        if metric == "connector_status":
            return value in ("connected", "locked", "unlocked", "disconnected")

        if metric in ("smoke", "leak"):
            return type(value) is bool

        if metric == "temperature":
            return type(value) in (int, float) and 18 <= value <= 50

        return type(value) is int and 0 <= value <= 100

    def _handle_command(self, payload: bytes) -> None:
        """Validate an app command and send it to the chosen actuator."""

        # A direct MQTT publisher can bypass the HTTP Application, so the
        # Gateway performs its own registry validation here.
        try:
            data = json.loads(payload)
            device_id, command_name, value = parse_application_command(data)

        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            self._send({"type": "error", "message": str(exc)})
            return

        correlation = {"command_id": data["command_id"]} if "command_id" in data else {}
        if not self.registration.admits(device_id):
            self._send({"type": "error", "device_id": device_id,
                        "message": "Device registration is unavailable", **correlation})
            return

        topic = f"{TOPIC_ROOT}/{device_id}/command"

        # The actuator ID is in the topic, so only command and value are in
        # the payload sent to that actuator.
        result = self.private_mqtt.client.publish(
            topic, json.dumps({"command": command_name, "value": value, **correlation}), qos=1
        )

        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            self._send({"type": "error", "message": f"Could not publish command to {device_id}", **correlation})
            return

        # This event confirms publication by the Gateway, not actuator action.
        # A later status event reports the actuator's actual state.
        self._send({"type": "command_sent", "device_id": device_id,
                    "command": command_name, "value": value, **correlation})
        logger.info("Sent command %s %s=%s", device_id, command_name, value)
