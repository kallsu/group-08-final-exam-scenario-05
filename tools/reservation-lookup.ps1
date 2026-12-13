param(
    [string]$Charger = "CHARGER-01",
    [string]$Slot = "2026-11-25T10:00:00Z",
    [string]$Project = "s05-external"
)

@"
SELECT charger_id, car_id, slot_time, status
FROM reservations
WHERE charger_id = :'charger'
AND slot_time = :'slot'::timestamptz
ORDER BY reservation_id;
"@ | docker compose -p $Project exec -T postgres psql -U telemetry -d telemetry -v ON_ERROR_STOP=1 -v "charger=$Charger" -v "slot=$Slot"
