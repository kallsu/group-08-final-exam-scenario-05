"""Private-broker EV charger actuator with reported applied state."""

import json
import logging
import os
from urllib.request import Request, urlopen
from urllib.error import URLError

from configurations.constants import TOPIC_ROOT
from configurations.device_registry import parse_device_command
from devices.device import Device
from mqtt_connection import MqttConnection
from registration_client import RegistrationClient

logger = logging.getLogger(__name__)


class EVCharger(Device):
    """Apply validated private commands through the shared Environment service."""

    def __init__(self, *, registration=None):
        super().__init__("CHARGER-01")
        self._owns_registration = registration is None
        self.registration = registration if registration is not None else RegistrationClient(acknowledge=False)
        self.environment_url = os.getenv("ENVIRONMENT_URL", "http://localhost:8081").rstrip("/")
        self.mqtt = MqttConnection(
            "CHARGER-01",
            self._on_connect,
            self._on_message,
            host=os.getenv("PRIVATE_MQTT_HOST", os.getenv("MQTT_HOST", "localhost")),
            port=int(os.getenv("PRIVATE_MQTT_PORT", os.getenv("MQTT_PORT", "1883"))),
        )

    @property
    def command_topic(self):
        return f"{TOPIC_ROOT}/{self.id}/command"

    @property
    def status_topic(self):
        return f"{TOPIC_ROOT}/{self.id}/status"

    def start(self):
        if self._owns_registration:
            self.registration.start()
        self.mqtt.start()

    def stop(self):
        self.mqtt.stop()
        if self._owns_registration:
            self.registration.stop()

    def _on_connect(self, client):
        client.subscribe(self.command_topic, qos=1)

    def _apply(self, command, value, payload):
        body = {"command": command, "value": value}
        for field in ("trigger_metric", "trigger_value"):
            if field in payload:
                body[field] = payload[field]
        request = Request(
            f"{self.environment_url}/ev/commands",
            method="POST",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=2) as response:
            result = json.load(response)
        if not isinstance(result, dict) or result.get("result") != "ev_command_applied":
            raise ValueError("Environment did not confirm the EV command")
        return result

    def _on_message(self, client, message):
        if (message.topic != self.command_topic or getattr(message, "retain", False)
                or not self.registration.admits(self.id)):
            return
        try:
            payload = json.loads(message.payload)
            if not isinstance(payload, dict):
                raise ValueError("Expected command object")
            allowed = {"command", "value", "command_id"}
            optional = {"trigger_metric", "trigger_value", "source_event_id"}
            if (not allowed <= payload.keys() or payload.keys() - allowed - optional
                    or (("trigger_metric" in payload) != ("trigger_value" in payload))):
                raise ValueError("Invalid EV command fields")
            command, value = parse_device_command(
                self.id,
                {key: payload[key] for key in ("command", "value", "command_id")},
            )
            result = self._apply(command, value, payload)
        except (ValueError, TypeError, UnicodeDecodeError, URLError, OSError) as exc:
            logger.warning("EV command was not applied (%s)", type(exc).__name__)
            return
        report = {
            "type": "ev_state",
            "device_id": self.id,
            "command_id": payload["command_id"],
            "source_event_id": payload.get("source_event_id"),
            "command": command,
            "reported_state": result["reported_state"],
            "states": result["states"],
            "effect": result["effect"],
        }
        self.mqtt.client.publish(self.status_topic, json.dumps(report), qos=1, retain=False)

    def tick(self):
        return None
