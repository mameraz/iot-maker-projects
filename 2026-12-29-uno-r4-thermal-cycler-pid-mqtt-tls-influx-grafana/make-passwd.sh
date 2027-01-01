#!/usr/bin/env bash
# Builds mosquitto/config/passwd (gitignored) from the passwords in .env.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "Create .env from .env.example first"; exit 1; }
set -a; . ./.env; set +a

docker run --rm -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2.0.20 sh -c '
  f=/mosquitto/config/passwd
  mosquitto_passwd -b -c "$f" "$1" "$2" &&
  mosquitto_passwd -b "$f" telegraf "$3" &&
  mosquitto_passwd -b "$f" operator "$4" &&
  mosquitto_passwd -b "$f" sim01 "$5" &&
  chmod 0700 "$f"
' _ "$DEVICE_MQTT_USER" "$DEVICE_MQTT_PASSWORD" "$TELEGRAF_MQTT_PASSWORD" \
    "$OPERATOR_MQTT_PASSWORD" "$SIM_MQTT_PASSWORD"
echo "Wrote mosquitto/config/passwd (users: $DEVICE_MQTT_USER, telegraf, operator, sim01)"
