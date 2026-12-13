"""S05 EV automation rules and reservation conflict logic."""


def evaluate_ev_rule(metric: str, value: float | str) -> dict | None:
    """Return the automated charger command when an S05 threshold is crossed."""
    if metric == "battery_charge" and float(value) >= 80.0:
        return {"device_id": "CHARGER-01", "command": "stop_charging", "value": True}
    if metric == "charging_power" and float(value) > 7.0:
        return {"device_id": "CHARGER-01", "command": "limit_power", "value": 7}
    if metric == "charger_temperature" and float(value) > 40.0:
        return {"device_id": "CHARGER-01", "command": "start_fan", "value": True}
    return None


def reserve_charger(conn, charger_id: str, car_id: str, slot_time: str) -> str:
    """First confirmed reservation wins; record rejected requests."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO reservations
                (charger_id, car_id, slot_time, status)
            VALUES (%s, %s, %s, 'confirmed')
            ON CONFLICT (charger_id, slot_time)
                WHERE status = 'confirmed'
            DO NOTHING
            """,
            (charger_id, car_id, slot_time),
        )

        won = cur.rowcount == 1

        if not won:
            cur.execute(
                """
                INSERT INTO reservations
                    (charger_id, car_id, slot_time, status)
                VALUES (%s, %s, %s, 'rejected')
                """,
                (charger_id, car_id, slot_time),
            )

    conn.commit()
    return "confirmed" if won else "rejected"