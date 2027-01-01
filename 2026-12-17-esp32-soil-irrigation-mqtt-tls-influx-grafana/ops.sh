#!/usr/bin/env bash
# Operator helper: send commands / retained config to a node as the "ops" MQTT user.
#   ./ops.sh water 8                      # run the pump for 8 s
#   ./ops.sh stop
#   ./ops.sh config '{"low":40,"pulse_s":6,"auto":true}'
#   ./ops.sh watch                        # print every garden/# message
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
DEV="${DEVICE:-$MQTT_DEVICE_USER}"
SUB=(docker compose exec -T mosquitto mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt -u ops -P "$MQTT_OPS_PASSWORD")
PUB=(docker compose exec -T mosquitto mosquitto_pub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt -u ops -P "$MQTT_OPS_PASSWORD" -q 1)

case "${1:-}" in
  water)  "${PUB[@]}" -t "garden/$DEV/cmd" -m "{\"cmd\":\"water\",\"seconds\":${2:-5}}" ;;
  stop)   "${PUB[@]}" -t "garden/$DEV/cmd" -m '{"cmd":"stop"}' ;;
  config) "${PUB[@]}" -r -t "garden/$DEV/config" -m "${2:?JSON config required}" ;;
  watch)  "${SUB[@]}" -v -t 'garden/#' ;;
  *) echo "usage: $0 water [seconds] | stop | config '<json>' | watch" >&2; exit 1 ;;
esac
