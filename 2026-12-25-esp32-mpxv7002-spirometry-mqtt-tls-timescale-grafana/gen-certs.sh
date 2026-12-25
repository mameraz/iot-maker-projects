#!/usr/bin/env bash
# Create a lab CA and a Mosquitto server certificate. Output stays in mosquitto/certs (gitignored).
# Usage: BROKER_IP=192.168.1.50 BROKER_DNS=mqtt.lab.local ./gen-certs.sh
set -euo pipefail
cd "$(dirname "$0")"
OUT=mosquitto/certs
mkdir -p "$OUT"
BROKER_IP="${BROKER_IP:-127.0.0.1}"
BROKER_DNS="${BROKER_DNS:-mosquitto}"

if [[ -f "$OUT/ca.key" ]]; then
  echo "CA already exists in $OUT; delete it first to regenerate." >&2
  exit 1
fi

openssl genrsa -out "$OUT/ca.key" 4096
openssl req -x509 -new -nodes -key "$OUT/ca.key" -sha256 -days 3650 \
  -subj "/CN=spiro-lab-ca" -out "$OUT/ca.crt"

openssl genrsa -out "$OUT/server.key" 2048
openssl req -new -key "$OUT/server.key" -subj "/CN=${BROKER_DNS}" -out "$OUT/server.csr"
cat > "$OUT/server.ext" <<EOF
subjectAltName = DNS:${BROKER_DNS}, DNS:localhost, DNS:mosquitto, IP:${BROKER_IP}, IP:127.0.0.1
extendedKeyUsage = serverAuth
EOF
openssl x509 -req -in "$OUT/server.csr" -CA "$OUT/ca.crt" -CAkey "$OUT/ca.key" -CAcreateserial \
  -days 825 -sha256 -extfile "$OUT/server.ext" -out "$OUT/server.crt"
rm -f "$OUT/server.csr" "$OUT/server.ext"

# The broker runs as uid 1883 inside the container and must read the key.
chmod 644 "$OUT/ca.crt" "$OUT/server.crt" "$OUT/server.key"
chmod 600 "$OUT/ca.key"
echo "Certificates written to $OUT. Paste ca.crt into firmware/spirometry_node/secrets.h."
