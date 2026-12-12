-- One-time migration for an existing project volume. Safe to run repeatedly.
-- New disposable databases already get TEXT event IDs from database/init.sql.
ALTER TABLE IF EXISTS ingestion_trace_events
    ALTER COLUMN event_id TYPE TEXT USING event_id::text;

ALTER TABLE IF EXISTS telemetry_events
    ALTER COLUMN event_id TYPE TEXT USING event_id::text;

ALTER TABLE IF EXISTS raw_events
    ALTER COLUMN event_id TYPE TEXT USING event_id::text;

ALTER TABLE IF EXISTS telemetry_events
    DROP CONSTRAINT IF EXISTS telemetry_events_check;
ALTER TABLE IF EXISTS telemetry_events
    DROP CONSTRAINT IF EXISTS telemetry_events_s05_value_check;

ALTER TABLE IF EXISTS telemetry_events
    ADD CONSTRAINT telemetry_events_s05_value_check CHECK (
        (
            metric IN ('temperature', 'pm25', 'battery_charge', 'charging_power', 'charger_temperature')
            AND numeric_value IS NOT NULL
            AND boolean_value IS NULL
            AND text_value IS NULL
        )
        OR
        (
            metric IN ('smoke', 'leak')
            AND numeric_value IS NULL
            AND boolean_value IS NOT NULL
            AND text_value IS NULL
        )
        OR
        (
            metric = 'connector_status'
            AND numeric_value IS NULL
            AND boolean_value IS NULL
            AND text_value IN ('connected', 'locked', 'unlocked', 'disconnected')
        )
    );
