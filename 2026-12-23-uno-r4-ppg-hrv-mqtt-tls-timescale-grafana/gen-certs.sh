#!/usr/bin/env bash
set -euo pipefail

BROKER_HOST="${1:-mosquitto}"
BROKER_IP="${2:-127.0.0.1}"
OUT_DIR="$(cd "$(dirname "$0")" && pwd)/mosquitto/certs"
mkdir -p "$OUT_DIR"

openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
  -keyout "$OUT_DIR/ca.key" -out "$OUT_DIR/ca.crt" \
  -subj "/CN=PPG-Lab-CA"

openssl req -new -nodes -newkey rsa:2048 \
  -keyout "$OUT_DIR/server.key" -out "$OUT_DIR/server.csr" \
  -subj "/CN=$BROKER_HOST"

cat > "$OUT_DIR/san.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:$BROKER_HOST,DNS:localhost,IP:$BROKER_IP,IP:127.0.0.1
EOF

openssl x509 -req -in "$OUT_DIR/server.csr" \
  -CA "$OUT_DIR/ca.crt" -CAkey "$OUT_DIR/ca.key" -CAcreateserial \
  -out "$OUT_DIR/server.crt" -days 365 -extfile "$OUT_DIR/san.ext"

rm -f "$OUT_DIR/server.csr" "$OUT_DIR/san.ext" "$OUT_DIR/ca.srl"
chmod 600 "$OUT_DIR/ca.key" "$OUT_DIR/server.key"
chmod 644 "$OUT_DIR/ca.crt" "$OUT_DIR/server.crt"

echo "Generated TLS certs in $OUT_DIR (SAN: DNS:$BROKER_HOST, IP:$BROKER_IP)"
