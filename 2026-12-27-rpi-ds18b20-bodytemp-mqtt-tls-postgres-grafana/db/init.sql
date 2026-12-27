-- PostgreSQL schema for the Raspberry Pi DS18B20 body-temperature trend logger
-- Educational only. Not a certified medical device.

CREATE TABLE IF NOT EXISTS bodytemp_readings (
    time           TIMESTAMPTZ      NOT NULL DEFAULT now(),
    device_id      TEXT             NOT NULL,
    probe_c        DOUBLE PRECISION,
    probe_avg_c    DOUBLE PRECISION,
    ambient_c      DOUBLE PRECISION,
    delta_c        DOUBLE PRECISION,
    rate_c_per_h   DOUBLE PRECISION,
    probe_ok       BOOLEAN,
    state          TEXT,
    alarm_active   BOOLEAN,
    acknowledged   BOOLEAN,
    alarms         TEXT
);
CREATE INDEX IF NOT EXISTS bodytemp_readings_device_time_idx
    ON bodytemp_readings (device_id, time DESC);

CREATE TABLE IF NOT EXISTS bodytemp_events (
    time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    device_id  TEXT        NOT NULL,
    event      TEXT        NOT NULL,
    detail     JSONB
);
CREATE INDEX IF NOT EXISTS bodytemp_events_device_time_idx
    ON bodytemp_events (device_id, time DESC);

-- 1-minute rollups for longer ranges
CREATE OR REPLACE VIEW bodytemp_1min AS
SELECT date_trunc('minute', time) AS bucket,
       device_id,
       avg(probe_avg_c)  AS probe_avg_c,
       min(probe_c)      AS probe_min_c,
       max(probe_c)      AS probe_max_c,
       avg(ambient_c)    AS ambient_c,
       avg(rate_c_per_h) AS rate_c_per_h,
       bool_or(alarm_active) AS alarm_active
FROM bodytemp_readings
GROUP BY 1, 2;
