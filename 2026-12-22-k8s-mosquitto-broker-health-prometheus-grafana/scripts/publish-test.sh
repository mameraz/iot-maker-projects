#!/usr/bin/env bash
# Publishes one test message as the "device" user from a throw-away pod.
set -euo pipefail
NS=iot-broker
pw="$(kubectl -n "$NS" get secret device-mqtt -o jsonpath='{.data.password}' | base64 -d)"
kubectl -n "$NS" run mosq-pub --rm -i --restart=Never --image=eclipse-mosquitto:2.0.20 \
  --env="PW=$pw" --command -- sh -c \
  'mosquitto_pub -h mosquitto -u device -P "$PW" -t devices/test/temp -m 21.5 && echo published'
