#!/usr/bin/env bash
set -euo pipefail

# Generates Mosquitto password file and Node-RED bcrypt admin password hash from .env.

if [[ ! -f .env ]]; then
  echo "ERROR: .env not found. Copy .env.example to .env and fill in strong passwords first." >&2
  exit 1
fi

set -a
source .env
set +a

if [[ ! -f certs/ca.crt || ! -f certs/server.crt || ! -f certs/server.key ]]; then
  echo "ERROR: TLS certs missing. Run ./scripts/gen-certs.sh [LAN_IP] first." >&2
  exit 1
fi

echo "[setup] Creating Mosquitto password file..."
PASSWD_FILE="./mosquitto/config/passwd"
: > "${PASSWD_FILE}"
docker run --rm -v "$(pwd)/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2.0.20 \
  sh -c "mosquitto_passwd -b /mosquitto/config/passwd '${MQTT_DEVICE_USER}' '${MQTT_DEVICE_PASS}' && \
         mosquitto_passwd -b /mosquitto/config/passwd '${MQTT_INGEST_USER}' '${MQTT_INGEST_PASS}'"
chmod 600 "${PASSWD_FILE}"

echo "[setup] Generating Node-RED admin password hash..."
HASH="$(docker run --rm nodered/node-red:4.0.9 node -e "console.log(require('bcryptjs').hashSync(process.argv[1], 10))" "${NODERED_ADMIN_PASS}")"
printf 'NODERED_ADMIN_PASS_HASH=%s\n' "${HASH}" > ./nodered/.nodered.env
chmod 600 ./nodered/.nodered.env

echo "[setup] Ready. Start the stack with: docker compose up -d --build"
echo "[setup] Remember to enter MQTT_INGEST_USER / MQTT_INGEST_PASS in Node-RED's 'Mosquitto TLS' broker node on first login."
