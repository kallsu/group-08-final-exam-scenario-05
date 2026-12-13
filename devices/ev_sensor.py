"""Reusable sensor model for the synthetic EV fleet."""

from configurations.device_registry import DEVICE_REGISTRY
from devices.sensor import Sensor


class EVSensor(Sensor):
    INTERVAL_SECONDS = 10
    DEVICE_IDS = {
        "CAR-01": "battery_charge",
        "CAR-01-PWR": "charging_power",
        "CAR-01-TEMP": "charger_temperature",
        "CAR-01-CONN": "connector_status",
        "CAR-02": "battery_charge",
    }

    def __init__(self, device_id):
        spec = DEVICE_REGISTRY.get(device_id)
        if (spec is None or spec.kind != "sensor"
                or self.DEVICE_IDS.get(device_id) != spec.metric):
            raise ValueError("Unknown EV sensor device_id")
        self.metric = self.DEVICE_IDS[device_id]
        self.interval_seconds = self.INTERVAL_SECONDS
        super().__init__(device_id)
