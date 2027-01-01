#!/bin/bash
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE env_readings (
  time         timestamptz NOT NULL,
  device       text        NOT NULL,
  temp_c       real,
  humidity     real,
  pressure_hpa real,
  accel_g      real
);
SELECT create_hypertable('env_readings', 'time');
SELECT add_retention_policy('env_readings', INTERVAL '30 days');

CREATE TABLE fall_events (
  id      bigserial   PRIMARY KEY,
  time    timestamptz NOT NULL DEFAULT now(),
  device  text        NOT NULL,
  peak_g  real,
  status  text        NOT NULL CHECK (status IN ('confirmed','cancelled'))
);

CREATE ROLE vitals_writer  LOGIN PASSWORD '${WRITER_PASS}';
CREATE ROLE grafana_reader LOGIN PASSWORD '${READER_PASS}';
GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO vitals_writer, grafana_reader;
GRANT USAGE ON SCHEMA public TO vitals_writer, grafana_reader;
GRANT INSERT ON env_readings, fall_events TO vitals_writer;
GRANT USAGE ON SEQUENCE fall_events_id_seq TO vitals_writer;
GRANT SELECT ON env_readings, fall_events TO grafana_reader;
EOSQL
