#!/usr/bin/env bash
# Generates random broker credentials and creates the Kubernetes Secrets.
# Nothing is written to the repo; the password file lives in a temp dir that is removed on exit.
set -euo pipefail
NS=iot-broker
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

exp_pw="$(openssl rand -base64 24 | tr -d '/+=')"
dev_pw="$(openssl rand -base64 24 | tr -d '/+=')"

kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

# Build the hashed Mosquitto password file with the official image.
: > "$tmp/passwd"
docker run --rm -v "$tmp:/work" eclipse-mosquitto:2.0.20 sh -c \
  "mosquitto_passwd -b -c /work/passwd exporter '$exp_pw' && mosquitto_passwd -b /work/passwd device '$dev_pw'"

kubectl -n "$NS" create secret generic mosquitto-passwd --from-file=passwd="$tmp/passwd" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic exporter-mqtt --from-literal=username=exporter \
  --from-literal=password="$exp_pw" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic device-mqtt --from-literal=username=device \
  --from-literal=password="$dev_pw" --dry-run=client -o yaml | kubectl apply -f -
echo "Secrets created in namespace $NS (passwords are only stored in the cluster)."
