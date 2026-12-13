"""Pure EV automation rules shared by ingestion and the API."""


def evaluate_ev_rule(metric: str, value: float | str) -> dict | list[dict] | None:
    """Return one or more simulated charger actions for a committed reading."""
    if metric == "battery_charge" and float(value) >= 80.0:
        return {"device_id": "CHARGER-01", "command": "stop_charging", "value": True}
    if metric == "charging_power" and float(value) > 7.0:
        return {"device_id": "CHARGER-01", "command": "limit_power", "value": 7}
    if metric == "charger_temperature" and float(value) > 40.0:
        return {"device_id": "CHARGER-01", "command": "start_fan", "value": True}
    if metric == "scenario_status" and value == "charging switch off":
        return {"device_id": "CHARGER-01", "command": "stop_charging", "value": True}
    if metric == "scenario_status" and value == "controller limits to 7 kW":
        return {"device_id": "CHARGER-01", "command": "limit_power", "value": 7}
    if metric == "scenario_status" and value == "fan on":
        return {"device_id": "CHARGER-01", "command": "start_fan", "value": True}
    if metric == "connector_status":
        if value == "connected":
            return {"device_id": "CHARGER-01", "command": "lock_connector", "value": True}
        if value in ("unlocked", "disconnected"):
            return {"device_id": "CHARGER-01", "command": "lock_connector", "value": False}
    if metric == "scenario_status" and value == "connector locked when active and unlocked after completion":
        return [
            {"device_id": "CHARGER-01", "command": "lock_connector", "value": True},
            {"device_id": "CHARGER-01", "command": "lock_connector", "value": False},
        ]
    return None
