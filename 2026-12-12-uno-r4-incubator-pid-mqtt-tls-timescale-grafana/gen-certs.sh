#!/usr/bin/env bash
# Creates a private lab CA and a broker certificate in ./certs (gitignored).
# Usage: ./gen-certs.sh <broker-hostname> [broker-ip]
set -euo pipefail
HOST="${1:?usage: ./gen-certs.sh <broker-hostname> [broker-ip]}"
IP="${2:-}"
cd "$(dirname "$0")"
mkdir -p certs
cd certs

SAN="DNS:${HOST},DNS:mosquitto,DNS:localhost"
if [ -n "$IP" ]; then SAN="${SAN},IP:${IP}"; fi

openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes \
  -keyout ca.key -out ca.crt -subj "/CN=Incubator Lab CA"
openssl req -newkey rsa:2048 -sha256 -nodes \
  -keyout server.key -out server.csr -subj "/CN=${HOST}"
printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' \
  "$SAN" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out server.crt -days 825 -sha256 -extfile server.ext
rm -f server.csr server.ext

chmod 600 ca.key
# Lab trade-off: the broker container runs as uid 1883 and reads this read-only mount,
# so the server key is world-readable on the host. Keep this folder on a single-user host.
chmod 644 server.key server.crt ca.crt
echo "Created certs/ca.crt and certs/server.crt for: $SAN"
echo "Paste certs/ca.crt (never ca.key) into firmware/incubator_pid/arduino_secrets.h"
