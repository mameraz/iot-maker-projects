#!/usr/bin/env bash
# Create mosquitto/config/passwd with the device and ingest users. Passwords come from .env.
set -euo pipefail
cd "$(dirname "$0")"
[[ -f .env ]] || { echo "Copy .env.example to .env and fill it in first." >&2; exit 1; }
set -a; source ./.env; set +a
: "${MQTT_DEVICE_USER:?}" "${MQTT_DEVICE_PASS:?}" "${MQTT_INGEST_USER:?}" "${MQTT_INGEST_PASS:?}"

IMG=eclipse-mosquitto:2
docker run --rm -v "$PWD/mosquitto/config:/cfg" "$IMG" \
  mosquitto_passwd -b -c /cfg/passwd "$MQTT_DEVICE_USER" "$MQTT_DEVICE_PASS"
docker run --rm -v "$PWD/mosquitto/config:/cfg" "$IMG" \
  mosquitto_passwd -b /cfg/passwd "$MQTT_INGEST_USER" "$MQTT_INGEST_PASS"
chmod 644 mosquitto/config/passwd
echo "Wrote mosquitto/config/passwd (gitignored)."
