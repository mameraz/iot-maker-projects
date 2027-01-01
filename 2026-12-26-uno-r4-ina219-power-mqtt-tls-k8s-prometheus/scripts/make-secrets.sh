#!/usr/bin/env bash
# Creates the lab CA, the broker certificate, Mosquitto password hashes,
# and the Kubernetes Secrets. Generated files stay in ./certs (gitignored).
# Usage: ./scripts/make-secrets.sh [broker-dns-name] [broker-ip-or-node-ip]
set -euo pipefail

NS=iot-power
BROKER_HOST="${1:-mosquitto}"
BROKER_IP="${2:-127.0.0.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/certs"
mkdir -p "$OUT"
chmod 700 "$OUT"

openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
  -keyout "$OUT/ca.key" -out "$OUT/ca.crt" \
  -subj "/CN=INA219-Power-Lab-CA"

openssl req -new -nodes -newkey rsa:2048 \
  -keyout "$OUT/server.key" -out "$OUT/server.csr" \
  -subj "/CN=$BROKER_HOST"

cat > "$OUT/san.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:$BROKER_HOST,DNS:mosquitto,DNS:mosquitto.iot-power.svc,DNS:localhost,IP:$BROKER_IP,IP:127.0.0.1
EOF

openssl x509 -req -in "$OUT/server.csr" \
  -CA "$OUT/ca.crt" -CAkey "$OUT/ca.key" -CAcreateserial \
  -out "$OUT/server.crt" -days 365 -extfile "$OUT/san.ext"

rm -f "$OUT/server.csr" "$OUT/san.ext" "$OUT/ca.srl"
chmod 600 "$OUT/ca.key" "$OUT/server.key"
chmod 644 "$OUT/ca.crt" "$OUT/server.crt"

dev_pw="$(openssl rand -base64 24 | tr -d '/+=')"
exp_pw="$(openssl rand -base64 24 | tr -d '/+=')"
umask 077
printf 'device_username=power-uno-r4-01\ndevice_password=%s\nexporter_username=power-exporter\nexporter_password=%s\n' \
  "$dev_pw" "$exp_pw" > "$OUT/credentials.env"

: > "$OUT/passwd"
docker run --rm -v "$OUT:/work" eclipse-mosquitto:2.0.20 sh -c \
  "mosquitto_passwd -b -c /work/passwd power-uno-r4-01 '$dev_pw' && mosquitto_passwd -b /work/passwd power-exporter '$exp_pw'"
chmod 640 "$OUT/passwd"

kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"

kubectl -n "$NS" create secret generic mosquitto-passwd --from-file=passwd="$OUT/passwd" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic mosquitto-tls \
  --from-file=ca.crt="$OUT/ca.crt" \
  --from-file=server.crt="$OUT/server.crt" \
  --from-file=server.key="$OUT/server.key" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic mosquitto-ca --from-file=ca.crt="$OUT/ca.crt" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic exporter-mqtt \
  --from-literal=username=power-exporter --from-literal=password="$exp_pw" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic device-mqtt \
  --from-literal=username=power-uno-r4-01 --from-literal=password="$dev_pw" \
  --dry-run=client -o yaml | kubectl apply -f -

echo
echo "Secrets created in namespace $NS."
echo "Device and exporter passwords are in $OUT/credentials.env (gitignored)."
echo "Paste $OUT/ca.crt into firmware/power_node/arduino_secrets.h as MQTT_CA_CERT."
echo "Broker certificate SAN includes DNS:$BROKER_HOST and IP:$BROKER_IP."
