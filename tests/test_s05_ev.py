"""S05 fixture adapters, EV simulation, command authorization and rule gating."""

import json
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
import os
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingestion"))
sys.path.insert(0, str(ROOT / "backend-api"))

from app.routes.s05_command_routes import S05CommandRoutes
from configurations.s05_rules import evaluate_ev_rule
from configurations.s05_command_auth import verify_s05_command
from configurations.constants import S05_RUN_ID, s05_command_topic
from devices.ev_charger import EVCharger
from devices.ev_sensor import EVSensor
from environment.environment import Environment
from environment.main import make_handler
from event_transformer import EventTransformer
from ingestion_application import S05RuleDispatcher
from database import Database
from message_trace import MessageTrace
from sensors.main import create_sensors
from subscriber import normalize_s05_payload
from worker import Worker


class MemoryStore:
    def __init__(self):
        self.events = {}
        self.raw = {}
        self.stages = []

    def record_stage(self, row):
        self.stages.append(row)

    def save_raw_event(self, raw):
        self.raw.setdefault(raw["event_id"], raw)

    def insert(self, event):
        if event.event_id in self.events:
            return False
        self.events[event.event_id] = event
        return True


def scenario_fixtures():
    cases = yaml.safe_load((ROOT / "fixtures" / "scenario-cases.yml").read_text(encoding="utf-8"))
    return {fixture["id"]: fixture for fixture in cases["fixtures"]}


def _check_documented_s05_telemetry_fixture_shapes_keep_source_ids_and_results():
    fixtures = scenario_fixtures()
    transformer = EventTransformer()
    accepted = {"S05-X01", "S05-X02", "S05-X03", "S05-X04", "S05-X20",
                "S05-X23", "S05-X24", "S05-X26", "S05-X05", "S05-X06",
                "S05-X07", "S05-X08", "S05-X09"}
    rejected = {"S05-X21", "S05-X25"}

    for fixture_id in accepted:
        fixture = fixtures[fixture_id]
        source = fixture["payload"]
        normalized = normalize_s05_payload(source, source["device_id"])
        transformer.validate(normalized, allow_text_event_id=True)
        event = transformer.transform(normalized)
        assert str(event.event_id) == fixture["event_id"]
        assert event.device_id == source["device_id"]
        expected = fixture["expected"]["processed_value"]
        if isinstance(expected, (int, float)):
            assert float(event.numeric_value) == expected
        else:
            assert event.text_value == expected
        if fixture_id in ("S05-X05", "S05-X06", "S05-X07"):
            assert normalized["rule_metric"] in {
                "battery_charge", "charging_power", "charger_temperature"
            }

    for fixture_id in rejected:
        fixture = fixtures[fixture_id]
        normalized = normalize_s05_payload(fixture["payload"], fixture["payload"]["device_id"])
        try:
            transformer.validate(normalized, allow_text_event_id=True)
        except ValueError:
            continue
        raise AssertionError(f"{fixture_id} should be rejected")


def _check_ev_rules_run_only_after_a_unique_committed_insert():
    fixtures = scenario_fixtures()
    source = fixtures["S05-X05"]["payload"]
    raw = normalize_s05_payload(source, source["device_id"])
    transformer = EventTransformer()
    transformer.validate(raw, allow_text_event_id=True)
    event = transformer.transform(raw)
    store = MemoryStore()
    dispatch = Mock()
    worker = Worker(None, store, transformer, dispatch)

    for _ in range(2):
        trace = MessageTrace(event.event_id, None, event.device_id, raw)
        trace.mark_enqueued()
        worker.process(raw, trace)

    assert len(store.events) == 1
    dispatch.assert_called_once()
    command, dispatched_event, metric, value = dispatch.call_args.args
    assert command == {"device_id": "CHARGER-01", "command": "stop_charging", "value": True}
    assert dispatched_event.event_id == "s05-rule-05"
    assert (metric, float(value)) == ("battery_charge", 80.0)

    failing_store = MemoryStore()
    failing_store.insert = Mock(side_effect=OSError("test database write failure"))
    failed_dispatch = Mock()
    failed_trace = MessageTrace(event.event_id, None, event.device_id, raw)
    failed_trace.mark_enqueued()
    Worker(None, failing_store, transformer, failed_dispatch).process(raw, failed_trace)
    failed_dispatch.assert_not_called()


def _check_reservation_fixture_persists_first_confirmed_and_second_rejected_once():
    fixture = scenario_fixtures()["S05-X08"]["payload"]
    raw = normalize_s05_payload(fixture, fixture["device_id"])
    transformer = EventTransformer()
    transformer.validate(raw, allow_text_event_id=True)
    event = transformer.transform(raw)

    class FakeConnection:
        def __init__(self):
            self.winner = None
            self.reservations = []
            self.update = None
            self.inserted = True

        def execute(self, query, params):
            if "INSERT INTO telemetry_events" in query:
                return SimpleNamespace(rowcount=int(self.inserted))
            if "INSERT INTO reservations" in query:
                charger, car, slot = params
                if "'confirmed'" in query:
                    if self.winner is None:
                        self.winner = car
                        self.reservations.append((car, "confirmed"))
                        return SimpleNamespace(rowcount=1)
                    return SimpleNamespace(rowcount=0)
                self.reservations.append((car, "rejected"))
                return SimpleNamespace(rowcount=1)
            if query.startswith("SELECT car_id"):
                return SimpleNamespace(fetchone=lambda: (self.winner,))
            if query.startswith("UPDATE telemetry_events"):
                self.update = params[0]
                return SimpleNamespace(rowcount=1)
            raise AssertionError(query)

    connection = FakeConnection()

    class Pool:
        @contextmanager
        def connection(self):
            yield connection

    store = Database(Pool())
    assert store.insert(event) is True
    assert connection.reservations == [("CAR-01", "confirmed"), ("CAR-02", "rejected")]
    assert connection.update == "first confirmed reservation wins; second rejected"

    connection.inserted = False
    assert store.insert(event) is False
    assert connection.reservations == [("CAR-01", "confirmed"), ("CAR-02", "rejected")]


def _check_simulator_instantiates_ev_sensors_and_applies_required_effects():
    with patch("devices.sensor.MqttConnection"):
        sensors = create_sensors()
    ev_sensors = {sensor.id: sensor for sensor in sensors if isinstance(sensor, EVSensor)}
    assert set(ev_sensors) == set(EVSensor.DEVICE_IDS)
    assert len(sensors) == 27

    environment = Environment(clock=lambda: 0)
    stopped = environment.apply_ev_command("stop_charging", True, trigger_metric="battery_charge",
                                             trigger_value=80)
    assert stopped["reported_state"] == "off"
    assert stopped["effect"]["battery_charge"] == 80
    assert stopped["states"]["charging"] is False

    limited = environment.apply_ev_command("limit_power", 7, trigger_metric="charging_power",
                                            trigger_value=8)
    assert limited["reported_state"] == "limited"
    assert limited["effect"]["charging_power"] == 7

    cooled = environment.apply_ev_command("start_fan", True, trigger_metric="charger_temperature",
                                           trigger_value=45)
    assert cooled["reported_state"] == "on"
    assert cooled["effect"]["charger_temperature"] == 42

    locked = environment.apply_ev_command(
        "lock_connector", True, trigger_metric="scenario_status",
        trigger_value="connector locked when active and unlocked after completion",
    )
    assert locked["reported_state"] == "locked"
    assert locked["effect"]["connector_removable"] is False
    assert environment.disconnect_connector() is False
    unlocked = environment.apply_ev_command(
        "lock_connector", False, trigger_metric="scenario_status",
        trigger_value="connector locked when active and unlocked after completion",
    )
    assert unlocked["reported_state"] == "unlocked"
    assert unlocked["effect"]["connector_removable"] is True
    assert environment.disconnect_connector() is True


def _check_ev_charger_reports_environment_applied_state_with_command_correlation():
    registration = Mock()
    registration.admits.return_value = True
    connection = Mock()
    with patch("devices.ev_charger.MqttConnection", return_value=connection):
        charger = EVCharger(registration=registration)
    command_id = str(uuid4())
    command = {
        "command": "limit_power",
        "value": 7,
        "command_id": command_id,
        "trigger_metric": "charging_power",
        "trigger_value": 8,
        "source_event_id": "s05-rule-06",
    }
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps({
        "result": "ev_command_applied",
        "reported_state": "limited",
        "states": {"power_controller": "limited"},
        "effect": {"charging_power": 7},
    }).encode()
    with patch("devices.ev_charger.urlopen", return_value=response) as urlopen:
        charger._on_message(
            connection.client,
            SimpleNamespace(
                topic=charger.command_topic,
                payload=json.dumps(command).encode(),
                retain=False,
            ),
        )
    request = urlopen.call_args.args[0]
    assert request.full_url == "http://localhost:8081/ev/commands"
    assert json.loads(connection.client.publish.call_args.args[1]) == {
        "type": "ev_state",
        "device_id": "CHARGER-01",
        "command_id": command_id,
        "source_event_id": "s05-rule-06",
        "command": "limit_power",
        "reported_state": "limited",
        "states": {"power_controller": "limited"},
        "effect": {"charging_power": 7},
    }


def _check_ev_charger_http_command_updates_live_sensor_values():
    environment = Environment(clock=lambda: 0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(environment))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    registration = Mock()
    registration.admits.return_value = True
    connection = Mock()
    try:
        with patch("devices.ev_charger.MqttConnection", return_value=connection):
            charger = EVCharger(registration=registration)
        charger.environment_url = f"http://127.0.0.1:{server.server_port}"
        command = {
            "command": "start_fan", "value": True, "command_id": str(uuid4()),
            "trigger_metric": "charger_temperature", "trigger_value": 45,
            "source_event_id": "s05-rule-07",
        }
        charger._on_message(
            connection.client,
            SimpleNamespace(
                topic=charger.command_topic,
                payload=json.dumps(command).encode(),
                retain=False,
            ),
        )
        report = json.loads(connection.client.publish.call_args.args[1])
        assert report["reported_state"] == "on"
        assert report["effect"]["charger_temperature"] == 42
        assert environment.get_telemetry_value("CAR-01-TEMP") == 42
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _check_rule_thresholds_and_connector_session_actions():
    assert evaluate_ev_rule("battery_charge", 80)["command"] == "stop_charging"
    assert evaluate_ev_rule("charging_power", 7) is None
    assert evaluate_ev_rule("charging_power", 8)["value"] == 7
    assert evaluate_ev_rule("charger_temperature", 40) is None
    assert evaluate_ev_rule("charger_temperature", 45)["command"] == "start_fan"
    transitions = evaluate_ev_rule(
        "scenario_status", "connector locked when active and unlocked after completion"
    )
    assert [command["value"] for command in transitions] == [True, False]


def _check_rule_dispatcher_publishes_signed_correlated_command():
    source = scenario_fixtures()["S05-X05"]["payload"]
    raw = normalize_s05_payload(source, source["device_id"])
    transformer = EventTransformer()
    transformer.validate(raw, allow_text_event_id=True)
    event = transformer.transform(raw)
    client = Mock()
    client.publish.return_value = SimpleNamespace(
        rc=0, wait_for_publish=Mock(), is_published=Mock(return_value=True)
    )
    command = evaluate_ev_rule("battery_charge", 80)
    with patch.dict(os.environ, {"S05_COMMAND_SECRET": "test-command-key"}):
        S05RuleDispatcher(client)(command, event, "battery_charge", 80)
        topic, body = client.publish.call_args.args
        payload = json.loads(body)
        assert verify_s05_command(payload, run_id=S05_RUN_ID)
    assert topic == s05_command_topic("CHARGER-01")
    assert payload["source_event_id"] == "s05-rule-05"
    assert payload["trigger_metric"] == "battery_charge"
    assert payload["trigger_value"] == 80
    assert payload["command"] == "stop_charging"
    client.publish.assert_called_once()


def _check_s05_command_http_requires_server_verified_operator_not_role_claim():
    transport = Mock()
    transport.publish_s05_command.return_value = True
    app = FastAPI()
    app.include_router(S05CommandRoutes(transport).router)
    client = TestClient(app)
    with patch.dict(os.environ, {"S05_OPERATOR_TOKEN": "trusted-test-credential"}):
        _check_s05_operator_auth(client, transport)


def _check_s05_operator_auth(client, transport):
    unauthenticated = client.post(
        "/api/v1/s05/commands/CHARGER-01",
        json={"command": "stop_charging", "value": True, "role": "operator"},
    )
    assert unauthenticated.status_code == 401
    assert transport.publish_s05_command.call_count == 0

    spoofed = client.post(
        "/api/v1/s05/commands/CHARGER-01",
        headers={"Authorization": "Bearer trusted-test-credential"},
        json={"command": "stop_charging", "value": True, "role": "operator"},
    )
    assert spoofed.status_code == 400
    assert transport.publish_s05_command.call_count == 0

    unauthorized = client.post(
        "/api/v1/s05/commands/CHARGER-01",
        headers={"Authorization": "Bearer other-credential"},
        json={"command": "stop_charging", "value": True},
    )
    assert unauthorized.status_code == 401
    assert transport.publish_s05_command.call_count == 0

    accepted = client.post(
        "/api/v1/s05/commands/CHARGER-01",
        headers={"Authorization": "Bearer trusted-test-credential"},
        json={"command": "stop_charging", "value": True},
    )
    assert accepted.status_code == 202
    command = transport.publish_s05_command.call_args.args[0]
    assert command["device_id"] == "CHARGER-01"
    assert command["event_id"] == command["command_id"] == accepted.json()["command_id"]
    assert "role" not in command

    fixture = scenario_fixtures()["S05-X22"]["payload"]
    accepted_fixture = client.post(
        "/api/v1/s05/commands/CHARGER-01",
        headers={"Authorization": "Bearer trusted-test-credential"},
        json=fixture,
    )
    assert accepted_fixture.status_code == 202
    fixture_command = transport.publish_s05_command.call_args.args[0]
    assert fixture_command["source_event_id"] == "s05-command-01"
    assert fixture_command["event_id"] == "s05-command-01"
    assert fixture_command["command"] == "stop_charging"
    assert fixture_command["value"] is True
    assert "role" not in fixture_command


class S05EVTests(unittest.TestCase):
    def test_documented_s05_telemetry_fixture_shapes_keep_source_ids_and_results(self):
        _check_documented_s05_telemetry_fixture_shapes_keep_source_ids_and_results()

    def test_ev_rules_run_only_after_a_unique_committed_insert(self):
        _check_ev_rules_run_only_after_a_unique_committed_insert()

    def test_reservation_fixture_persists_first_confirmed_and_second_rejected_once(self):
        _check_reservation_fixture_persists_first_confirmed_and_second_rejected_once()

    def test_simulator_instantiates_ev_sensors_and_applies_required_effects(self):
        _check_simulator_instantiates_ev_sensors_and_applies_required_effects()

    def test_ev_charger_reports_environment_applied_state_with_command_correlation(self):
        _check_ev_charger_reports_environment_applied_state_with_command_correlation()

    def test_ev_charger_http_command_updates_live_sensor_values(self):
        _check_ev_charger_http_command_updates_live_sensor_values()

    def test_rule_thresholds_and_connector_session_actions(self):
        _check_rule_thresholds_and_connector_session_actions()

    def test_rule_dispatcher_publishes_signed_correlated_command(self):
        _check_rule_dispatcher_publishes_signed_correlated_command()

    def test_s05_command_http_requires_server_verified_operator_not_role_claim(self):
        _check_s05_command_http_requires_server_verified_operator_not_role_claim()
