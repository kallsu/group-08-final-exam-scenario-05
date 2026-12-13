import logging
import json
import os
from queue import Queue
from threading import Thread
from time import monotonic
from uuid import uuid4

import paho.mqtt.client as mqtt
from psycopg_pool import ConnectionPool

from configurations.constants import S05_RUN_ID, s05_command_topic
from configurations.s05_command_auth import sign_s05_command
from database import Database
from event_transformer import EventTransformer
from subscriber import Subscriber
from worker import Worker


class S05RuleDispatcher:
    """Publish signed automation commands using an active ingestion client."""

    def __init__(self, client):
        self.client = client

    def __call__(self, command, event, trigger_metric, trigger_value):
        command_id = str(uuid4())
        if hasattr(trigger_value, "is_finite"):
            trigger_value = float(trigger_value)
        payload = sign_s05_command({
            "event_id": command_id,
            "command_id": command_id,
            "run_id": S05_RUN_ID,
            "device_id": command["device_id"],
            "command": command["command"],
            "value": command["value"],
            "source_event_id": str(event.event_id),
            "trigger_metric": trigger_metric,
            "trigger_value": trigger_value,
        })
        result = self.client.publish(
            s05_command_topic(command["device_id"]), json.dumps(payload), qos=1
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT rejected S05 rule command (rc={result.rc})")
        result.wait_for_publish(timeout=2)
        if not result.is_published():
            raise RuntimeError("S05 rule command was not acknowledged")


class IngestionApplication:
    """Configure one shared queue and connection pool for subscriber workers."""

    def positive_int(self, name, default):
        """Read a positive integer setting, warning when a default is used."""
        value = os.getenv(name)
        try:
            result = int(value)
            if result > 0:
                return result
        except (TypeError, ValueError):
            pass
        logging.warning("%s missing or invalid; using %s", name, default)
        return default

    def run(self):
        """Start the configured threads and wait for their network loops."""
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise RuntimeError("DATABASE_URL is required")
        host = os.getenv("MQTT_HOST", "public-broker")
        if not os.getenv("MQTT_HOST"):
            logging.warning("MQTT_HOST missing; using public-broker")
        port = self.positive_int("MQTT_PORT", 1883)
        subscribers = self.positive_int("SUBSCRIBER_THREADS", 1)
        workers = self.positive_int("TRANSFORMER_THREADS", 1)
        queue = Queue()
        # A single pool is shared by all subscriber and transformer threads.
        with ConnectionPool(database_url, min_size=1, max_size=max(4, subscribers + workers), timeout=5) as pool:
            store, transformer = Database(pool), EventTransformer()
            subscriber_instances = [
                Subscriber(host, port, queue, store, transformer, index + 1, subscribers)
                for index in range(subscribers)
            ]
            dispatcher = S05RuleDispatcher(subscriber_instances[0].client)
            for index in range(workers):
                Thread(
                    target=Worker(queue, store, transformer, dispatcher).run,
                    name=f"transformer-{index + 1}",
                    daemon=True,
                ).start()
            threads = []
            clients = [subscriber.client for subscriber in subscriber_instances]
            try:
                for index, subscriber in enumerate(subscriber_instances):
                    # Disconnect normally releases loop_forever. Daemon mode is
                    # a fallback if an unavailable broker delays its shutdown.
                    thread = Thread(target=subscriber.run, name=f"subscriber-{index + 1}", daemon=True)
                    thread.start()
                    threads.append(thread)
                for thread in threads:
                    thread.join()
            finally:
                # Stop MQTT callbacks before the shared pool context closes.
                for client in clients:
                    try:
                        client.disconnect()
                    except Exception as exc:
                        logging.warning("Subscriber disconnect failed: %s", type(exc).__name__)
                deadline = monotonic() + 2
                for thread in threads:
                    thread.join(timeout=max(0, deadline - monotonic()))
