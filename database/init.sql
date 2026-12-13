CREATE TABLE ingestion_trace_events (
    trace_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trace_id       UUID NOT NULL,
    event_id       TEXT,
    stage          TEXT NOT NULL
                   CHECK (stage IN (
                       'mqtt_received',
                       'message_validated',
                       'message_rejected',
                       'queue_enqueued',
                       'queue_enqueue_failed',
                       'transform_started',
                       'transform_succeeded',
                       'transform_failed',
                       'database_write_started',
                       'database_inserted',
                       'database_duplicate',
                       'database_write_failed'
                   )),
    outcome        TEXT NOT NULL
                   CHECK (outcome IN (
                       'started',
                       'succeeded',
                       'rejected',
                       'duplicate',
                       'failed'
                   )),
    occurred_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    device_id      TEXT,
    worker_name    TEXT,
    duration_ms    BIGINT CHECK (duration_ms IS NULL OR duration_ms >= 0),
    error_type     TEXT,
    error_message  TEXT,
    details        JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX ix_ingestion_trace_event_time
    ON ingestion_trace_events (event_id, occurred_at);

CREATE INDEX ix_ingestion_trace_id_time
    ON ingestion_trace_events (trace_id, occurred_at);


CREATE TABLE telemetry_events (
    event_id      TEXT PRIMARY KEY,
    device_id     TEXT NOT NULL,
    metric        TEXT NOT NULL
                  CHECK (metric IN (
                      'temperature', 'pm25', 'smoke', 'leak',
                      'battery_charge', 'charging_power',
                      'charger_temperature', 'connector_status', 'scenario_status'
                  )),
    observed_at   TIMESTAMPTZ NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    numeric_value NUMERIC,
    boolean_value BOOLEAN,
    text_value    TEXT,
    unit          TEXT,
    raw_event     JSONB NOT NULL,

    CHECK (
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
        OR
        (
            metric = 'scenario_status'
            AND numeric_value IS NULL
            AND boolean_value IS NULL
            AND text_value IN (
                'charging switch off',
                'controller limits to 7 kW',
                'fan on',
                'first confirmed reservation wins; second rejected',
                'existing reservation wins; requested cars rejected',
                'connector locked when active and unlocked after completion'
            )
        )
    )
);

CREATE INDEX ix_telemetry_device_metric_time
    ON telemetry_events (device_id, metric, observed_at DESC);

CREATE TABLE IF NOT EXISTS device_registrations (
    device_id TEXT PRIMARY KEY,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw_events (
    event_id    TEXT PRIMARY KEY,
    device_id   TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_payload JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id SERIAL PRIMARY KEY,
    charger_id     TEXT NOT NULL,
    car_id         TEXT NOT NULL,
    slot_time      TIMESTAMPTZ NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('confirmed', 'rejected')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()

);
CREATE UNIQUE INDEX IF NOT EXISTS reservations_confirmed_slot_idx ON reservations (charger_id, slot_time) WHERE status = 'confirmed';

