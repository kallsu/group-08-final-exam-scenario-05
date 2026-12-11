"""MQTT topics for the smart-home and S05 EV demonstration."""

import os

TOPIC_ROOT = "my-house/gw"
PUBLIC_RUN_ID = os.getenv("PUBLIC_MQTT_RUN_ID")
PUBLIC_TOPIC_ROOT = f"iot-class/{PUBLIC_RUN_ID}/gw" if PUBLIC_RUN_ID else TOPIC_ROOT
APPLICATION_IN = f"{PUBLIC_TOPIC_ROOT}/in"
APPLICATION_OUT = f"{PUBLIC_TOPIC_ROOT}/out"

# Scenario S05 external MQTT namespace
S05_RUN_ID = os.getenv("S05_RUN_ID", "group08-run1")
S05_NAMESPACE = f"128-354/s05/{S05_RUN_ID}"


def s05_telemetry_topic(device_id: str) -> str:
    return f"{S05_NAMESPACE}/telemetry/{device_id}"


def s05_command_topic(device_id: str) -> str:
    return f"{S05_NAMESPACE}/command/{device_id}"


def s05_state_topic(device_id: str) -> str:
    return f"{S05_NAMESPACE}/state/{device_id}"