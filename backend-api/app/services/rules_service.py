"""S05 EV automation rules and reservation conflict logic."""

from configurations.s05_rules import evaluate_ev_rule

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