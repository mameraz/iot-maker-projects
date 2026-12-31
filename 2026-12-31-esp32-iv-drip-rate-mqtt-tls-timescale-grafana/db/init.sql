-- TimescaleDB schema for the ESP32 educational IV drip-rate monitor
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS drip_telemetry (
    time           TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id      TEXT             NOT NULL,
    drops_per_min  DOUBLE PRECISION,
    ml_per_h       DOUBLE PRECISION,
    total_drops    BIGINT,
    volume_ml      DOUBLE PRECISION,
    state          TEXT,
    alarm          BOOLEAN,
    acked          BOOLEAN,
    drops_per_ml   DOUBLE PRECISION,
    rssi           INTEGER
);
SELECT create_hypertable('drip_telemetry', 'time', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS drip_events (
    time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id  TEXT        NOT NULL,
    event      TEXT        NOT NULL,
    detail     JSONB
);
SELECT create_hypertable('drip_events', 'time', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS drip_telemetry_device_idx ON drip_telemetry (device_id, time DESC);
CREATE INDEX IF NOT EXISTS drip_events_device_idx ON drip_events (device_id, time DESC);

CREATE MATERIALIZED VIEW IF NOT EXISTS drip_1min
WITH (timescaledb.continuous) AS
SELECT time_bucket('1 minute', time) AS bucket,
       device_id,
       avg(drops_per_min) AS drops_per_min_avg,
       avg(ml_per_h)      AS ml_per_h_avg,
       max(total_drops)   AS total_drops,
       bool_or(alarm)     AS alarm
FROM drip_telemetry
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('drip_1min',
    start_offset => INTERVAL '2 hours',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute',
    if_not_exists => TRUE);

SELECT add_retention_policy('drip_telemetry', INTERVAL '30 days', if_not_exists => TRUE);
