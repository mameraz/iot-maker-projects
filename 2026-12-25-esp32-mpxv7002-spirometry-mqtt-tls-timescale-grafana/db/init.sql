-- TimescaleDB schema for the ESP32 MPXV7002DP educational spirometry node
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS spiro_telemetry (
    time              TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id         TEXT             NOT NULL,
    pressure_kpa      DOUBLE PRECISION,
    flow_lps          DOUBLE PRECISION,
    flow_l_min        DOUBLE PRECISION,
    resp_bpm          DOUBLE PRECISION,
    maneuver_active   BOOLEAN,
    armed             BOOLEAN,
    last_pef_l_min    DOUBLE PRECISION
);
SELECT create_hypertable('spiro_telemetry', 'time', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS spiro_maneuvers (
    time         TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id    TEXT             NOT NULL,
    pef_l_min    DOUBLE PRECISION,
    fev1_l       DOUBLE PRECISION,
    fvc_l        DOUBLE PRECISION,
    fev1_fvc     DOUBLE PRECISION,
    duration_s   DOUBLE PRECISION
);
SELECT create_hypertable('spiro_maneuvers', 'time', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS spiro_events (
    time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id  TEXT        NOT NULL,
    event      TEXT        NOT NULL,
    detail     JSONB
);
SELECT create_hypertable('spiro_events', 'time', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS spiro_maneuvers_device_idx ON spiro_maneuvers (device_id, time DESC);
CREATE INDEX IF NOT EXISTS spiro_events_device_idx ON spiro_events (device_id, time DESC);

-- 1-minute rollups of the live flow trace
CREATE MATERIALIZED VIEW IF NOT EXISTS spiro_1min
WITH (timescaledb.continuous) AS
SELECT time_bucket('1 minute', time) AS bucket,
       device_id,
       avg(flow_l_min)  AS flow_avg_l_min,
       max(flow_l_min)  AS flow_max_l_min,
       min(flow_l_min)  AS flow_min_l_min,
       avg(resp_bpm)    AS resp_bpm
FROM spiro_telemetry
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('spiro_1min',
    start_offset => INTERVAL '2 hours',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute',
    if_not_exists => TRUE);

SELECT add_retention_policy('spiro_telemetry', INTERVAL '30 days', if_not_exists => TRUE);
