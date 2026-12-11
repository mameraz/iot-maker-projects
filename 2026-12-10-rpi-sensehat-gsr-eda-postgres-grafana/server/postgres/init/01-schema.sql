-- Runs once, on first start with an empty data volume.
CREATE TABLE eda_samples (
    ts        timestamptz NOT NULL,
    device    text        NOT NULL,
    raw_v     real        NOT NULL,
    smooth_v  real,
    tonic_v   real,
    phasic_v  real
);
CREATE INDEX eda_samples_device_ts ON eda_samples (device, ts DESC);
CREATE INDEX eda_samples_ts_brin ON eda_samples USING brin (ts);

CREATE TABLE eda_events (
    ts          timestamptz NOT NULL,
    device      text        NOT NULL,
    amplitude_v real        NOT NULL
);
CREATE INDEX eda_events_ts ON eda_events (ts DESC);

CREATE TABLE eda_markers (
    ts      timestamptz NOT NULL,
    device  text        NOT NULL,
    label   text        NOT NULL
);
CREATE INDEX eda_markers_ts ON eda_markers (ts DESC);

CREATE VIEW eda_scr_per_minute AS
SELECT date_trunc('minute', ts) AS minute,
       device,
       count(*)          AS scr_count,
       avg(amplitude_v)  AS mean_amplitude_v
FROM eda_events
GROUP BY 1, 2;
