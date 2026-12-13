import json
import logging

from psycopg.types.json import Jsonb


class Database:
    """Persist telemetry and append-only trace records using a shared pool."""

    def __init__(self, pool):
        self.pool = pool
        self.logger = logging.getLogger("ingestion")

    def record_stage(self, row):
        """Log every stage and attempt to persist it without hiding outages."""
        level = logging.WARNING if row["outcome"] in ("rejected", "duplicate") else logging.ERROR if row["outcome"] == "failed" else logging.INFO
        self.logger.log(level, json.dumps({k: str(v) if v is not None else None for k, v in row.items() if k not in ("details",)}))
        try:
            with self.pool.connection() as conn:
                conn.execute("""INSERT INTO ingestion_trace_events
                    (trace_id,event_id,stage,outcome,occurred_at,device_id,worker_name,duration_ms,error_type,error_message,details)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (row["trace_id"], str(row["event_id"]) if row["event_id"] is not None else None,
                     row["stage"], row["outcome"], row["occurred_at"], row["device_id"],
                     row["worker_name"], row["duration_ms"], row["error_type"], row["error_message"],
                     Jsonb(row["details"])))
        except Exception as exc:
            self.logger.error("Trace persistence unavailable at stage %s (%s)", row["stage"], type(exc).__name__)

    def insert(self, event):
        """Commit one reading and return false for an existing event ID."""
        columns = "event_id,device_id,metric,observed_at,numeric_value,boolean_value,text_value,unit,raw_event"
        values = [str(event.event_id), event.device_id, event.metric, event.observed_at,
                  event.numeric_value, event.boolean_value, event.text_value, event.unit, Jsonb(event.raw_event)]
        if event.received_at is not None:
            columns += ",received_at"
            values.append(event.received_at)
        placeholders = ",".join(["%s"] * len(values))
        # The connection context commits before this method reports success.
        with self.pool.connection() as conn:
            result = conn.execute(f"INSERT INTO telemetry_events ({columns}) VALUES ({placeholders}) ON CONFLICT (event_id) DO NOTHING", values)
            inserted = result.rowcount == 1
            reservation = event.raw_event
            reservation_fields = {"first_car", "second_car", "charger_id", "slot_utc"}
            if (inserted and event.metric == "scenario_status"
                    and reservation_fields <= reservation.keys()):
                charger_id = reservation["charger_id"]
                slot_time = reservation["slot_utc"]
                first_car, second_car = reservation["first_car"], reservation["second_car"]
                conn.execute(
                    """
                    INSERT INTO reservations (charger_id, car_id, slot_time, status)
                    VALUES (%s, %s, %s, 'confirmed')
                    ON CONFLICT (charger_id, slot_time) WHERE status = 'confirmed' DO NOTHING
                    """,
                    (charger_id, first_car, slot_time),
                )
                winner = conn.execute(
                    "SELECT car_id FROM reservations WHERE charger_id = %s AND slot_time = %s AND status = 'confirmed'",
                    (charger_id, slot_time),
                ).fetchone()[0]
                for car_id in (first_car, second_car):
                    if car_id != winner:
                        conn.execute(
                            "INSERT INTO reservations (charger_id, car_id, slot_time, status) VALUES (%s, %s, %s, 'rejected')",
                            (charger_id, car_id, slot_time),
                        )
                status = (
                    "first confirmed reservation wins; second rejected"
                    if winner == first_car else
                    "existing reservation wins; requested cars rejected"
                )
                conn.execute(
                    "UPDATE telemetry_events SET text_value = %s WHERE event_id = %s",
                    (status, str(event.event_id)),
                )
        return inserted

    def save_raw_event(self, raw: dict) -> None:
        """Persist accepted raw JSON before processed SQL transformation."""
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO raw_events (event_id, device_id, raw_payload)
                VALUES (%s, %s, %s)
                ON CONFLICT (event_id) DO NOTHING
                """,
                (str(raw["event_id"]), raw["device_id"], Jsonb(raw)),
            )
