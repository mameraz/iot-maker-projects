CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE incubator_telemetry (
  time        timestamptz      NOT NULL,
  device_id   text             NOT NULL,
  temp_c      double precision,
  setpoint_c  double precision,
  output_pct  double precision,
  p_term      double precision,
  i_term      double precision,
  d_term      double precision,
  kp          double precision,
  ki          double precision,
  kd          double precision,
  state       text,
  rssi        integer
);

SELECT create_hypertable('incubator_telemetry', by_range('time', INTERVAL '1 day'));
CREATE INDEX ON incubator_telemetry (device_id, time DESC);

-- 1-minute rollup for long time ranges
CREATE MATERIALIZED VIEW incubator_1m
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 minute', time) AS bucket,
       device_id,
       avg(temp_c)                    AS temp_avg,
       min(temp_c)                    AS temp_min,
       max(temp_c)                    AS temp_max,
       avg(setpoint_c)                AS setpoint_avg,
       avg(output_pct)                AS output_avg,
       avg(abs(temp_c - setpoint_c))  AS abs_err_avg
FROM incubator_telemetry
GROUP BY bucket, device_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy('incubator_1m',
  start_offset      => INTERVAL '2 hours',
  end_offset        => INTERVAL '1 minute',
  schedule_interval => INTERVAL '1 minute');

SELECT add_retention_policy('incubator_telemetry', INTERVAL '30 days');
