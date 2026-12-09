CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE readings (
  time          timestamptz      NOT NULL,
  device_id     text             NOT NULL,
  temp_c        double precision,
  humidity_pct  double precision,
  pressure_hpa  double precision,
  vbat_v        double precision,
  rssi_dbm      integer,
  boot_count    integer,
  fw_version    integer
);
SELECT create_hypertable('readings', 'time', chunk_time_interval => INTERVAL '7 days');
CREATE INDEX ON readings (device_id, time DESC);

-- Hourly rollup, kept up to date in the background
CREATE MATERIALIZED VIEW readings_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket('1 hour', time) AS bucket,
       device_id,
       avg(temp_c)       AS temp_avg,
       min(temp_c)       AS temp_min,
       max(temp_c)       AS temp_max,
       avg(humidity_pct) AS humidity_avg,
       avg(pressure_hpa) AS pressure_avg,
       min(vbat_v)       AS vbat_min,
       count(*)          AS samples
FROM readings
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('readings_hourly',
  start_offset      => INTERVAL '3 days',
  end_offset        => INTERVAL '1 hour',
  schedule_interval => INTERVAL '30 minutes');

-- Raw data kept 90 days; hourly rollup kept indefinitely
SELECT add_retention_policy('readings', INTERVAL '90 days');

-- Least-privilege roles
CREATE ROLE iot_writer     LOGIN PASSWORD :'writer_pw';
CREATE ROLE grafana_reader LOGIN PASSWORD :'reader_pw';
GRANT INSERT ON readings TO iot_writer;
GRANT SELECT ON readings, readings_hourly TO grafana_reader;
