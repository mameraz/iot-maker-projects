#!/usr/bin/env bash
# Runs once, on first start with an empty data volume. Creates least-privilege roles.
set -euo pipefail
: "${INGEST_PASSWORD:?INGEST_PASSWORD is required}"
: "${GRAFANA_DB_PASSWORD:?GRAFANA_DB_PASSWORD is required}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v ingest_pw="$INGEST_PASSWORD" -v grafana_pw="$GRAFANA_DB_PASSWORD" <<'EOSQL'
CREATE ROLE eda_ingest LOGIN PASSWORD :'ingest_pw';
CREATE ROLE grafana_ro LOGIN PASSWORD :'grafana_pw';
GRANT CONNECT ON DATABASE eda TO eda_ingest, grafana_ro;
GRANT USAGE ON SCHEMA public TO eda_ingest, grafana_ro;
GRANT INSERT ON eda_samples, eda_events, eda_markers TO eda_ingest;
GRANT SELECT ON eda_samples, eda_events, eda_markers, eda_scr_per_minute TO grafana_ro;
EOSQL
