"""Broker routing and ingestion contracts without running MQTT or PostgreSQL."""

import json
import os
from pathlib import Path
from queue import Queue
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ingestion"))

from gateway.gateway import Gateway
from configurations.constants import S05_NAMESPACE, S05_RUN_ID, s05_command_topic
from configurations.s05_command_auth import sign_s05_command
from event_transformer import EventTransformer
from subscriber import Subscriber
from worker import Worker


def message(topic, payload):
    return SimpleNamespace(topic=topic, payload=json.dumps(payload).encode())


class MemoryStore:
    """Implement the storage boundary, including event-ID deduplication."""

    def __init__(self):
        self.events = {}
        self.raw_events = {}
        self.stages = []

    def record_stage(self, row):
        self.stages.append(row)

    def save_raw_event(self, raw):
        self.raw_events.setdefault(raw["event_id"], raw)

    def insert(self, event):
        if event.event_id in self.events:
            return False
        self.events[event.event_id] = event
        return True


class BrokerPipelineTests(unittest.TestCase):
    def setUp(self):
        self.connections = []

        def connection(*args, **kwargs):
            mqtt = Mock()
            mqtt.client.publish.return_value = SimpleNamespace(rc=0)
            self.connections.append((args, kwargs, mqtt))
            return mqtt

        self.factory = patch("gateway.gateway.MqttConnection", side_effect=connection)
        self.factory.start()
        self.addCleanup(self.factory.stop)
        with patch.dict(os.environ, {}, clear=True):
            registration = Mock()
            registration.admits.side_effect = lambda device_id: device_id in {
                "t1", "sm1", "ac1", "CAR-01", "CHARGER-01"
            }
            self.gateway = Gateway("gw", registration=registration)
        self.private = self.gateway.private_mqtt.client
        self.public = self.gateway.public_mqtt.client
        self.reading = {"sensor_id": "t1", "value": 25, "unit": "C", "timestamp": 1793635200}

    def send_reading(self, payload=None, topic="my-house/gw/t1/temperature"):
        self.gateway._on_private_message(self.private, message(topic, self.reading if payload is None else payload))

    def envelope(self):
        return json.loads(self.public.publish.call_args.args[1])

    def test_distinct_connections_and_subscriptions(self):
        self.assertEqual([row[0][0] for row in self.connections], ["gw-private", "s05-group08-run1-gateway"])
        self.assertEqual([row[1]["host"] for row in self.connections], ["localhost", "public-broker"])
        self.gateway._on_private_connect(self.private)
        self.gateway._on_public_connect(self.public)
        private_topics = {call.args[0] for call in self.private.subscribe.call_args_list}
        self.assertEqual(private_topics, {f"my-house/gw/+/{metric}" for metric in (
    "temperature", "pm25", "smoke", "leak",
    "battery_charge", "charging_power", "charger_temperature", "connector_status",
    "status",
)})
        self.assertEqual(
            self.public.subscribe.call_args_list,
            [unittest.mock.call("my-house/gw/in", qos=1),
             unittest.mock.call(f"{S05_NAMESPACE}/command/+", qos=1)],
        )
        self.gateway.start()
        self.gateway.stop()
        for _, _, mqtt in self.connections:
            mqtt.start.assert_called_once()
            mqtt.stop.assert_called_once()

    def test_valid_reading_publishes_once_on_public_broker(self):
        self.send_reading()
        self.private.publish.assert_not_called()
        self.public.publish.assert_called_once()
        self.assertEqual(self.public.publish.call_args.args[0], "my-house/gw/out")
        self.assertEqual(self.public.publish.call_args.kwargs, {"qos": 1})
        envelope = self.envelope()
        UUID(envelope["event_id"])
        self.assertEqual({key: value for key, value in envelope.items() if key != "event_id"},
                         {"type": "telemetry", "device_id": "t1", "metric": "temperature",
                          "value": 25, "unit": "C", "timestamp": self.reading["timestamp"]})

    def test_new_message_has_new_id_but_republishing_envelope_keeps_id(self):
        self.send_reading()
        first = self.envelope()
        self.send_reading()
        self.assertNotEqual(first["event_id"], self.envelope()["event_id"])
        self.gateway._send(first)
        self.assertEqual(first, self.envelope())

    def test_invalid_sensor_messages_do_not_cross_broker_boundary(self):
        for payload in (None, [], {**self.reading, "value": True},
                        {**self.reading, "sensor_id": "t2"}, {**self.reading, "extra": 1}):
            with self.subTest(payload=payload):
                self.gateway._on_private_message(self.private, message("my-house/gw/t1/temperature", payload))
        self.send_reading(topic="my-house/gw/unknown/temperature")
        self.gateway._on_private_message(self.private, SimpleNamespace(topic="my-house/gw/t1/temperature", payload=b"invalid-json"))
        self.public.publish.assert_not_called()

    def test_commands_only_enter_via_public_client_and_publish_privately(self):
        command = message("my-house/gw/in", {"device_id": "ac1", "command": "set_power", "value": True})
        self.gateway._on_private_message(self.private, command)
        self.private.publish.assert_not_called()
        self.gateway._on_public_message(self.public, command)
        self.private.publish.assert_called_once_with("my-house/gw/ac1/command", json.dumps({"command": "set_power", "value": True}), qos=1)
        self.assertEqual(self.envelope()["type"], "command_sent")
        self.public.publish.reset_mock()
        self.gateway._on_public_message(self.public, message("my-house/gw/t1/temperature", self.reading))
        self.public.publish.assert_not_called()

    def test_invalid_command_is_reported_publicly_without_private_publication(self):
        self.gateway._on_public_message(self.public, message("my-house/gw/in", {"device_id": "unknown", "command": "set_power", "value": True}))
        self.private.publish.assert_not_called()
        self.assertEqual(self.envelope()["type"], "error")

    def test_status_and_retained_snapshot_publish_publicly(self):
        self.gateway._on_private_message(self.private, message("my-house/gw/ac1/status", False))
        self.private.publish.assert_not_called()
        calls = self.public.publish.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(json.loads(calls[0].args[1]), {"type": "status", "device_id": "ac1", "value": False})
        self.assertEqual(json.loads(calls[1].args[1]), {"type": "status_snapshot", "values": {"ac1": False}})
        self.assertEqual(calls[1].kwargs, {"qos": 1, "retain": True})

    def test_public_envelope_flows_through_ingestion_and_duplicate_storage_boundary(self):
        self.send_reading()
        envelope = self.envelope()
        queue, store, transformer = Queue(), MemoryStore(), EventTransformer()
        subscriber = Subscriber("public-broker", 1883, queue, store, transformer, 1, 1)
        worker = Worker(queue, store, transformer)
        for _ in range(2):
            subscriber.on_message(None, None, message("my-house/gw/out", envelope))
            raw, trace = queue.get_nowait()
            worker.process(raw, trace)
            queue.task_done()
        self.assertEqual(len(store.raw_events), 1)
        self.assertEqual(len(store.events), 1)
        event = store.events[UUID(envelope["event_id"])]
        self.assertEqual(event.raw_event, envelope)
        self.assertEqual(str(event.numeric_value), "25")
        self.assertEqual([row["stage"] for row in store.stages if row["stage"].startswith("database_")],
                         ["database_write_started", "database_inserted", "database_write_started", "database_duplicate"])
        stages_before_control = len(store.stages)
        for kind in ("status", "status_snapshot", "command_sent", "error"):
            subscriber.on_message(None, None, message("my-house/gw/out", {"type": kind}))
        self.assertTrue(queue.empty())
        self.assertEqual(len(store.stages), stages_before_control)

    def test_s05_ev_sensor_validation_reads_value_before_metric_checks(self):
        cases = (("CAR-01", "battery_charge", 80),
                 ("CAR-01-PWR", "charging_power", 8),
                 ("CAR-01-TEMP", "charger_temperature", 45),
                 ("CAR-01-CONN", "connector_status", "connected"))
        for device_id, metric, value in cases:
            with self.subTest(device_id=device_id, metric=metric):
                payload = {"sensor_id": device_id, "value": value, "timestamp": self.reading["timestamp"]}
                self.assertTrue(Gateway._valid_sensor_message(device_id, metric, payload))

    def test_s05_published_fixture_shape_flows_to_typed_storage_with_string_id(self):
        queue, store, transformer = Queue(), MemoryStore(), EventTransformer()
        subscriber = Subscriber("test.mosquitto.org", 1883, queue, store, transformer, 1, 1)
        source = {
            "event_id": "s05-trace-01", "run_id": "synthetic-run-01",
            "device_id": "CAR-01", "timestamp": "2026-11-25T12:01:00Z",
            "value": 80, "unit": "%", "sensor_field": "battery_charge",
        }
        subscriber.on_message(None, None, message(
            "128-354/s05/group08-run1/telemetry/CAR-01", source
        ))
        self.assertEqual(queue.qsize(), 1)
        raw, trace = queue.get_nowait()
        self.assertEqual(raw["event_id"], "s05-trace-01")
        self.assertEqual(raw["metric"], "battery_charge")
        self.assertEqual(raw["type"], "telemetry")
        worker = Worker(queue, store, transformer)
        worker.process(raw, trace)
        queue.task_done()
        self.assertIn("s05-trace-01", store.raw_events)
        self.assertEqual(store.raw_events["s05-trace-01"], raw)
        event = store.events["s05-trace-01"]
        self.assertEqual(str(event.numeric_value), "80")
        self.assertEqual(event.unit, "%")
        self.assertEqual(event.observed_at.isoformat(), "2026-11-25T12:01:00+00:00")

    def test_s05_public_role_claim_is_not_authorization_and_signed_command_reports_state(self):
        topic = s05_command_topic("CHARGER-01")
        role_only = {
            "event_id": "s05-command-01", "run_id": "synthetic-run-01",
            "device_id": "CHARGER-01", "command": "stop_charging",
            "value": True, "role": "operator",
        }
        self.gateway._on_public_message(self.public, message(topic, role_only))
        self.private.publish.assert_not_called()

        with patch.dict(os.environ, {"S05_COMMAND_SECRET": "test-command-key"}):
            command_id = "00000000-0000-4000-8000-000000000022"
            signed = sign_s05_command({
                "event_id": command_id, "command_id": command_id,
                "run_id": S05_RUN_ID, "device_id": "CHARGER-01",
                "command": "stop_charging", "value": True,
            })
            tampered = {**signed, "value": False}
            self.gateway._on_public_message(self.public, message(topic, tampered))
            self.gateway._on_public_message(self.public, message(topic, signed))
            self.gateway._on_public_message(self.public, message(topic, signed))
        self.private.publish.assert_called_once_with(
            "my-house/gw/CHARGER-01/command",
            json.dumps({"command": "stop_charging", "value": True, "command_id": command_id,
                        "source_event_id": command_id}),
            qos=1,
        )

        self.public.publish.reset_mock()
        report = {
            "type": "ev_state", "device_id": "CHARGER-01",
            "command_id": command_id, "source_event_id": "s05-trace-01",
            "command": "stop_charging", "reported_state": "off",
            "states": {"charging": False, "charging_switch": "off"},
            "effect": {"battery_charge": 80, "connector_removable": True},
        }
        self.gateway._on_private_message(
            self.private, message("my-house/gw/CHARGER-01/status", report)
        )
        self.assertEqual(self.public.publish.call_args.args[0],
                         f"{S05_NAMESPACE}/state/CHARGER-01")
        state = json.loads(self.public.publish.call_args.args[1])
        self.assertEqual(state["event_id"], "s05-trace-01")
        self.assertEqual(state["command_id"], command_id)
        self.assertEqual(state["source_event_id"], "s05-trace-01")
        self.assertEqual(state["reported_state"], "off")
        self.assertEqual(state["effect"]["battery_charge"], 80)

    def test_non_uuid_ids_are_still_rejected_on_lesson11_baseline_topic(self):
        queue, store, transformer = Queue(), MemoryStore(), EventTransformer()
        subscriber = Subscriber("public-broker", 1883, queue, store, transformer, 1, 1)
        fixture = {"type": "telemetry", "event_id": "not-a-uuid", "device_id": "t1",
                   "metric": "temperature", "value": 25, "timestamp": 1793635200, "unit": "C"}
        subscriber.on_message(None, None, message("my-house/gw/out", fixture))
        self.assertTrue(queue.empty())
        self.assertEqual(store.stages[-1]["stage"], "message_rejected")

    def test_false_telemetry_is_stored_and_malformed_envelope_is_rejected(self):
        self.send_reading({"sensor_id": "sm1", "value": False, "timestamp": self.reading["timestamp"]},
                          topic="my-house/gw/sm1/smoke")
        envelope = self.envelope()
        queue, store, transformer = Queue(), MemoryStore(), EventTransformer()
        subscriber = Subscriber("public-broker", 1883, queue, store, transformer, 1, 1)
        subscriber.on_message(None, None, message("my-house/gw/out", envelope))
        raw, trace = queue.get_nowait()
        Worker(queue, store, transformer).process(raw, trace)
        event = store.events[UUID(envelope["event_id"])]
        self.assertIs(event.boolean_value, False)
        self.assertIsNone(event.numeric_value)
        subscriber.on_message(None, None, message("my-house/gw/out", {**envelope, "event_id": "invalid"}))
        self.assertTrue(queue.empty())
        self.assertEqual(store.stages[-1]["stage"], "message_rejected")
        self.assertEqual(len(store.events), 1)


if __name__ == "__main__":
    unittest.main()
