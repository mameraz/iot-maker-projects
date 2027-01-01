#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -f "$DIR/.env" ]]; then
  echo "Create .env from .env.example first." >&2
  exit 1
fi

set -a
source "$DIR/.env"
set +a

PASSWD_FILE="$DIR/mosquitto/config/passwd"
: > "$PASSWD_FILE"

docker run --rm -v "$DIR/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2.0 \
  sh -c "mosquitto_passwd -b /mosquitto/config/passwd '$MQTT_DEVICE_USER' '$MQTT_DEVICE_PASS' && \
         mosquitto_passwd -b /mosquitto/config/passwd '$MQTT_INGEST_USER' '$MQTT_INGEST_PASS'"

chmod 600 "$PASSWD_FILE"
echo "Wrote $PASSWD_FILE"
