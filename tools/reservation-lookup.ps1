param(
    [string]$Charger = "CHARGER-01",
    [string]$Slot = "2026-11-25T10:00:00Z"
)

docker compose -p s05-external exec -T postgres psql -U telemetry -d telemetry -v "charger=$Charger" -v "slot=$Slot" -c "SELECT charger_id, car_id, slot_time, status FROM reservations ORDER BY reservation_id;"
