#!/usr/bin/env bash
# Usage: ./mosquitto/create-users.sh <device-name>
# Creates/updates the "telegraf" user (password from .env) and one device user.
# The device name is also its MQTT username and its topic prefix (pihealth/<device>/...).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
: "${MQTT_TELEGRAF_PASSWORD:?set MQTT_TELEGRAF_PASSWORD in .env}"
DEVICE="${1:?usage: $0 <device-name>}"
[[ "$DEVICE" =~ ^[a-z0-9-]+$ ]] || { echo "device name: lowercase letters, digits, dashes only"; exit 1; }
[ "$DEVICE" != "telegraf" ] || { echo "reserved name"; exit 1; }
read -rsp "Password for MQTT device user '$DEVICE': " DEVICE_PW; echo
[ -n "$DEVICE_PW" ] || { echo "empty password"; exit 1; }
touch mosquitto/passwd
run() { docker run --rm -e PW --user "$(id -u):$(id -g)" -v "$PWD/mosquitto:/work" eclipse-mosquitto:2 sh -c "$1"; }
PW="$MQTT_TELEGRAF_PASSWORD" run 'mosquitto_passwd -b /work/passwd telegraf "$PW"'
PW="$DEVICE_PW" run "mosquitto_passwd -b /work/passwd $DEVICE \"\$PW\""
chmod 644 mosquitto/passwd
echo "Users now in mosquitto/passwd:"; cut -d: -f1 mosquitto/passwd
echo "Restart the broker if it is already running: docker compose restart mosquitto"
