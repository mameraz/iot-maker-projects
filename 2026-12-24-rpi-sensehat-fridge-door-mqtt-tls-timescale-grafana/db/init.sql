-- TimescaleDB schema for the Raspberry Pi Sense HAT v2 fridge monitor
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS fridge_telemetry (
    time             TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id        TEXT             NOT NULL,
    temp_c           DOUBLE PRECISION,
    temp_avg_c       DOUBLE PRECISION,
    humidity_pct     DOUBLE PRECISION,
    pressure_hpa     DOUBLE PRECISION,
    dew_point_c      DOUBLE PRECISION,
    light_clear      DOUBLE PRECISION,
    vibration_g      DOUBLE PRECISION,
    door_open        BOOLEAN,
    door_open_s      DOUBLE PRECISION,
    door_open_count  INTEGER,
    compressor_on    BOOLEAN,
    alarm_active     BOOLEAN,
    acknowledged     BOOLEAN,
    alarms           TEXT
);
SELECT create_hypertable('fridge_telemetry', 'time', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS fridge_events (
    time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id  TEXT        NOT NULL,
    event      TEXT        NOT NULL,
    detail     JSONB
);
SELECT create_hypertable('fridge_events', 'time', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS fridge_events_device_idx ON fridge_events (device_id, time DESC);

-- 5-minute rollups for longer ranges
CREATE MATERIALIZED VIEW IF NOT EXISTS fridge_5min
WITH (timescaledb.continuous) AS
SELECT time_bucket('5 minutes', time) AS bucket,
       device_id,
       avg(temp_avg_c)                                   AS temp_avg_c,
       max(temp_c)                                       AS temp_max_c,
       min(temp_c)                                       AS temp_min_c,
       avg(humidity_pct)                                 AS humidity_pct,
       avg(CASE WHEN door_open THEN 1.0 ELSE 0.0 END)    AS door_open_fraction,
       avg(CASE WHEN compressor_on THEN 1.0 ELSE 0.0 END) AS compressor_duty
FROM fridge_telemetry
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('fridge_5min',
    start_offset => INTERVAL '2 days',
    end_offset   => INTERVAL '5 minutes',
    schedule_interval => INTERVAL '5 minutes',
    if_not_exists => TRUE);

-- Keep raw samples for 90 days
SELECT add_retention_policy('fridge_telemetry', INTERVAL '90 days', if_not_exists => TRUE);
