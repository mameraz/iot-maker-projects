#!/usr/bin/env bash
# Sends a new setpoint (25-42 C) to a device over TLS as the "operator" user.
# Usage: ./set-setpoint.sh <celsius> [device_id]
set -euo pipefail
cd "$(dirname "$0")"
SP="${1:?usage: ./set-setpoint.sh <celsius> [device_id]}"
DEV="${2:-incubator01}"
[[ "$SP" =~ ^[0-9]+([.][0-9]+)?$ ]] || { echo "setpoint must be a number"; exit 1; }
[[ "$DEV" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "bad device id"; exit 1; }
set -a; . ./.env; set +a

docker compose exec -T -e P="$OPERATOR_MQTT_PASSWORD" -e T="lab/incubator/${DEV}/cmd/setpoint" -e M="$SP" \
  mosquitto sh -c 'mosquitto_pub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt -u operator -P "$P" -q 1 -t "$T" -m "$M"'
echo "Sent setpoint $SP C to $DEV"
