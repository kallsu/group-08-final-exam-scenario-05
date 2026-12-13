import logging
from threading import current_thread
from time import monotonic

from configurations.s05_rules import evaluate_ev_rule


class Worker:
    """Transform queued telemetry and record its committed database outcome."""

    def __init__(self, queue, store, transformer, rule_dispatcher=None):
        self.queue, self.store, self.transformer = queue, store, transformer
        self.rule_dispatcher = rule_dispatcher

    def _dispatch_rule(self, event):
        if self.rule_dispatcher is None:
            return
        value = (event.numeric_value if event.numeric_value is not None else
                 event.boolean_value if event.boolean_value is not None else event.text_value)
        metric = event.raw_event.get("rule_metric", event.metric)
        value = event.raw_event.get("rule_value", value)
        command = evaluate_ev_rule(metric, value)
        if command is None:
            return
        commands = command if isinstance(command, list) else [command]
        for rule_command in commands:
            try:
                self.rule_dispatcher(rule_command, event, metric, value)
            except Exception as exc:
                logging.error("EV rule command dispatch failed (%s)", type(exc).__name__)

    def process(self, raw, trace):
        """Process exactly one queued message and record every terminal outcome."""
        name = current_thread().name
        with trace.lock:
            wait = max(0, int((monotonic() - trace.enqueued_at) * 1000))
            trace.record(self.store, "transform_started", "started", worker_name=name, duration_ms=wait)
        try:
            event = self.transformer.transform(raw)
        except Exception as exc:
            trace.record(self.store, "transform_failed", "failed", worker_name=name, error=exc)
            return
        trace.record(self.store, "transform_succeeded", "succeeded", worker_name=name)
        trace.record(self.store, "database_write_started", "started", worker_name=name)
        started = monotonic()

        try:
            self.store.save_raw_event(raw)
        except Exception as exc:
            logging.error("Raw event save failed (%s)", type(exc).__name__)
            
        try:
            inserted = self.store.insert(event)
        except Exception as exc:
            # Avoid persisting database exception text, which may contain credentials.
            error = RuntimeError(f"Database write failed ({type(exc).__name__})")
            trace.record(self.store, "database_write_failed", "failed", worker_name=name,
                         duration_ms=max(0, int((monotonic() - started) * 1000)), error=error)
            return
        trace.record(self.store, "database_inserted" if inserted else "database_duplicate",
                     "succeeded" if inserted else "duplicate", worker_name=name,
                     duration_ms=max(0, int((monotonic() - started) * 1000)))
        if inserted:
            self._dispatch_rule(event)

    def run(self):
        """Consume each queue entry once, continuing after unexpected errors."""
        while True:
            raw, trace = self.queue.get()
            try:
                self.process(raw, trace)
            except Exception:
                logging.exception("Unexpected worker error")
            finally:
                self.queue.task_done()
