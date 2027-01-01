CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS dosing_telemetry (
    time                 TIMESTAMPTZ      NOT NULL,
    device_id            TEXT             NOT NULL,
    state                TEXT             NOT NULL,
    target_rate_ml_h     DOUBLE PRECISION NOT NULL,
    actual_rate_ml_h     DOUBLE PRECISION NOT NULL,
    cmd_volume_ml        DOUBLE PRECISION NOT NULL,
    grav_volume_ml       DOUBLE PRECISION NOT NULL,
    grav_error_pct       DOUBLE PRECISION NOT NULL,
    hourly_volume_ml     DOUBLE PRECISION NOT NULL,
    scale_grams          DOUBLE PRECISION NOT NULL,
    limit_ok             BOOLEAN          NOT NULL,
    estop_ok             BOOLEAN          NOT NULL
);

SELECT create_hypertable('dosing_telemetry', 'time', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS idx_dosing_telemetry_device_time
    ON dosing_telemetry (device_id, time DESC);

CREATE TABLE IF NOT EXISTS dosing_faults (
    id          BIGSERIAL   PRIMARY KEY,
    time        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    device_id   TEXT        NOT NULL,
    fault_code  TEXT        NOT NULL,
    detail      TEXT        NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dosing_faults_device_time
    ON dosing_faults (device_id, time DESC);

-- 1-minute continuous aggregate for fast Grafana trend queries
CREATE MATERIALIZED VIEW IF NOT EXISTS dosing_telemetry_1m
WITH (timescaledb.continuous) AS
SELECT
    time_bucket('1 minute', time) AS bucket,
    device_id,
    AVG(target_rate_ml_h) AS avg_target_rate_ml_h,
    AVG(actual_rate_ml_h) AS avg_actual_rate_ml_h,
    MAX(cmd_volume_ml)    AS max_cmd_volume_ml,
    MAX(grav_volume_ml)   AS max_grav_volume_ml,
    AVG(grav_error_pct)   AS avg_grav_error_pct,
    MAX(hourly_volume_ml) AS max_hourly_volume_ml
FROM dosing_telemetry
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('dosing_telemetry_1m',
    start_offset => INTERVAL '1 hour',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute',
    if_not_exists => TRUE);

SELECT add_retention_policy('dosing_telemetry', INTERVAL '30 days', if_not_exists => TRUE);
