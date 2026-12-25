CREATE TABLE eda_readings (
  ts          timestamptz      NOT NULL,
  device_id   text             NOT NULL,
  scl_us      double precision NOT NULL,
  min_us      double precision,
  max_us      double precision,
  samples     integer,
  rssi        integer,
  PRIMARY KEY (device_id, ts)
);
CREATE INDEX eda_readings_ts_idx ON eda_readings (ts DESC);

CREATE TABLE scr_events (
  ts            timestamptz      NOT NULL,
  device_id     text             NOT NULL,
  amplitude_us  double precision NOT NULL,
  PRIMARY KEY (device_id, ts)
);
