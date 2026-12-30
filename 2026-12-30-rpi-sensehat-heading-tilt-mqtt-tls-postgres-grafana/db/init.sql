-- PostgreSQL schema for the Raspberry Pi Sense HAT v2 heading and tilt alignment monitor

CREATE TABLE IF NOT EXISTS heading_readings (
    time            TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id       TEXT             NOT NULL,
    heading_deg     DOUBLE PRECISION,
    heading_avg_deg DOUBLE PRECISION,
    target_deg      DOUBLE PRECISION,
    error_deg       DOUBLE PRECISION,
    pitch_deg       DOUBLE PRECISION,
    roll_deg        DOUBLE PRECISION,
    tilt_deg        DOUBLE PRECISION,
    mag_ut          DOUBLE PRECISION,
    mag_baseline_ut DOUBLE PRECISION,
    aligned         BOOLEAN,
    disturbed       BOOLEAN,
    level           BOOLEAN,
    state           TEXT
);
CREATE INDEX IF NOT EXISTS heading_readings_device_time_idx
    ON heading_readings (device_id, time DESC);

CREATE TABLE IF NOT EXISTS heading_events (
    time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id  TEXT        NOT NULL,
    event      TEXT        NOT NULL,
    detail     JSONB
);
CREATE INDEX IF NOT EXISTS heading_events_device_time_idx
    ON heading_events (device_id, time DESC);

-- 1-minute rollups for longer ranges
CREATE OR REPLACE VIEW heading_1min AS
SELECT date_trunc('minute', time) AS bucket,
       device_id,
       avg(heading_avg_deg) AS heading_avg_deg,
       avg(error_deg)       AS error_deg,
       max(abs(error_deg))  AS error_abs_max_deg,
       avg(tilt_deg)        AS tilt_deg,
       max(tilt_deg)        AS tilt_max_deg,
       avg(mag_ut)          AS mag_ut,
       bool_or(aligned)     AS aligned_any,
       bool_or(disturbed)   AS disturbed_any
FROM heading_readings
GROUP BY 1, 2;
