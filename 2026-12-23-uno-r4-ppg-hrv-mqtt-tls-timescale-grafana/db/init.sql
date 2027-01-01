CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS ppg_summary (
    ts                   TIMESTAMPTZ      NOT NULL DEFAULT NOW(),
    device_id            TEXT             NOT NULL,
    finger               BOOLEAN          NOT NULL,
    bpm                  DOUBLE PRECISION NOT NULL,
    ibi_ms               DOUBLE PRECISION NOT NULL,
    rmssd_ms             DOUBLE PRECISION NOT NULL,
    sdnn_ms              DOUBLE PRECISION NOT NULL,
    pnn50_pct            DOUBLE PRECISION NOT NULL,
    perfusion_index_pct  DOUBLE PRECISION NOT NULL,
    beats_in_window      INTEGER          NOT NULL,
    rssi_dbm             INTEGER          NOT NULL
);

SELECT create_hypertable('ppg_summary', 'ts', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_ppg_summary_device_ts ON ppg_summary (device_id, ts DESC);

CREATE TABLE IF NOT EXISTS device_status (
    ts         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    device_id  TEXT        NOT NULL,
    status     TEXT        NOT NULL
);

SELECT create_hypertable('device_status', 'ts', if_not_exists => TRUE);

CREATE MATERIALIZED VIEW IF NOT EXISTS ppg_hrv_1m
WITH (timescaledb.continuous) AS
SELECT
    time_bucket('1 minute', ts) AS bucket,
    device_id,
    AVG(bpm)                    AS avg_bpm,
    AVG(rmssd_ms)               AS avg_rmssd_ms,
    AVG(sdnn_ms)                AS avg_sdnn_ms,
    AVG(pnn50_pct)              AS avg_pnn50_pct,
    AVG(perfusion_index_pct)    AS avg_pi_pct,
    COUNT(*)                    AS sample_count
FROM ppg_summary
WHERE finger = TRUE
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('ppg_hrv_1m',
    start_offset      => INTERVAL '1 hour',
    end_offset        => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute',
    if_not_exists     => TRUE);

SELECT add_retention_policy('ppg_summary', INTERVAL '30 days', if_not_exists => TRUE);
