#!/usr/bin/env bash
# Creates mosquitto/passwd with users device_eda and ingest. You are prompted for each password.
set -euo pipefail
cd "$(dirname "$0")"
rm -f passwd && touch passwd
docker run --rm -it -v "$PWD:/m" eclipse-mosquitto:2 mosquitto_passwd -c /m/passwd device_eda
docker run --rm -it -v "$PWD:/m" eclipse-mosquitto:2 mosquitto_passwd /m/passwd ingest
chmod 644 passwd
echo "Use the same ingest password as MQTT_INGEST_PASSWORD in .env"
