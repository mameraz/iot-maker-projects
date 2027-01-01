#!/usr/bin/env bash
# Builds mosquitto/passwd (hashed) from the MQTT_* values in .env.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "Copy .env.example to .env first" >&2; exit 1; }
set -a; . ./.env; set +a

rm -f mosquitto/passwd
touch mosquitto/passwd
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD/mosquitto:/m" \
  -e MQTT_TELEGRAF_USER -e MQTT_TELEGRAF_PASS \
  -e MQTT_OPERATOR_USER -e MQTT_OPERATOR_PASS \
  -e MQTT_DEVICE_USER -e MQTT_DEVICE_PASS \
  eclipse-mosquitto:2 sh -c '
    mosquitto_passwd -b /m/passwd "$MQTT_TELEGRAF_USER" "$MQTT_TELEGRAF_PASS" &&
    mosquitto_passwd -b /m/passwd "$MQTT_OPERATOR_USER" "$MQTT_OPERATOR_PASS" &&
    mosquitto_passwd -b /m/passwd "$MQTT_DEVICE_USER" "$MQTT_DEVICE_PASS"'
# The broker (uid 1883) must be able to read it (lab setup).
chmod 644 mosquitto/passwd
echo "Wrote mosquitto/passwd with 3 users"
