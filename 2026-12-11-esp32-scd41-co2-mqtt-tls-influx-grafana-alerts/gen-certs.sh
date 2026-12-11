#!/usr/bin/env bash
# Private CA + Mosquitto server certificate for a closed lab network.
set -euo pipefail
HOST_IP="${1:?usage: ./gen-certs.sh <docker-host-ip>}"
mkdir -p certs && cd certs
openssl req -x509 -newkey rsa:2048 -nodes -days 825 -sha256 \
  -keyout ca.key -out ca.crt -subj "/CN=air-lab-ca"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr \
  -subj "/CN=mosquitto"
# The ESP32 TLS stack may only match DNS SAN entries, so the IP goes in as DNS: and IP:
cat > san.ext <<EOF
subjectAltName=DNS:mosquitto,DNS:localhost,DNS:${HOST_IP},IP:${HOST_IP},IP:127.0.0.1
extendedKeyUsage=serverAuth
basicConstraints=CA:FALSE
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -sha256 -extfile san.ext -out server.crt
chmod 600 ca.key server.key
chmod 644 ca.crt server.crt
echo "OK: certs/ca.crt certs/server.crt certs/server.key (keep ca.key offline)"
