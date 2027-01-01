#!/usr/bin/env bash
# Create a read-only database role for Grafana. Run after "docker compose up -d timescaledb".
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source ./.env; set +a
: "${GRAFANA_DB_USER:?}" "${GRAFANA_DB_PASSWORD:?}"
docker compose exec -T timescaledb psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v ro_user="$GRAFANA_DB_USER" -v ro_pass="$GRAFANA_DB_PASSWORD" -v db="$POSTGRES_DB" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'ro_user', :'ro_pass')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'ro_user') \gexec
SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', :'ro_user', :'ro_pass') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db', :'ro_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'ro_user') \gexec
SELECT format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', :'ro_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO %I', :'ro_user') \gexec
SQL
echo "Grafana read-only role ready."
