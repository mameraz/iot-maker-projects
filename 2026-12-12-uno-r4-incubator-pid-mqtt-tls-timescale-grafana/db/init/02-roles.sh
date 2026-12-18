#!/bin/bash
# Least-privilege roles; passwords come from the container environment (.env).
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v ingest_pw="$INGEST_DB_PASSWORD" -v grafana_pw="$GRAFANA_DB_PASSWORD" <<'EOSQL'
CREATE ROLE ingest LOGIN PASSWORD :'ingest_pw';
GRANT INSERT, SELECT ON incubator_telemetry TO ingest;

CREATE ROLE grafana_ro LOGIN PASSWORD :'grafana_pw';
GRANT SELECT ON incubator_telemetry, incubator_1m TO grafana_ro;
EOSQL
