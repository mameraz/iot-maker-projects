#!/bin/sh
set -e
psql -v ON_ERROR_STOP=1 -v gpw="$GRAFANA_DB_PASSWORD" -v dbname="$POSTGRES_DB" \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE grafana_ro LOGIN PASSWORD :'gpw';
GRANT CONNECT ON DATABASE :"dbname" TO grafana_ro;
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_ro;
SQL
