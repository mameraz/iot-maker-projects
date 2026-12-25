#!/bin/bash
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v writer_pw="$WRITER_PASSWORD" -v reader_pw="$GRAFANA_DB_PASSWORD" \
  -f /sql/schema.sql
