#!/usr/bin/env bash
# Creates a private lab CA and a broker certificate in ./mosquitto/certs (gitignored).
# Usage: ./gen-certs.sh <broker-hostname> [broker-ip]
set -euo pipefail
HOST="${1:?usage: ./gen-certs.sh <broker-hostname> [broker-ip]}"
IP="${2:-}"
cd "$(dirname "$0")"
mkdir -p mosquitto/certs
cd mosquitto/certs

SAN="DNS:${HOST},DNS:mosquitto,DNS:localhost"
if [ -n "$IP" ]; then SAN="${SAN},IP:${IP}"; fi

openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes \
  -keyout ca.key -out ca.crt -subj "/CN=Thermal Cycler Lab CA"
openssl req -newkey rsa:2048 -sha256 -nodes \
  -keyout server.key -out server.csr -subj "/CN=${HOST}"
printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' \
  "$SAN" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out server.crt -days 825 -sha256 -extfile server.ext
rm -f server.csr server.ext

chmod 600 ca.key
# Lab trade-off: the broker container must read this key from a mount.
chmod 644 server.key server.crt ca.crt
echo "Created mosquitto/certs/ca.crt and server.crt for: $SAN"
echo "Paste mosquitto/certs/ca.crt (never ca.key) into firmware/thermal_cycler/arduino_secrets.h"
