#!/usr/bin/env bash
set -euo pipefail
HOST_DNS="${1:-iot-hub.lan}"      # name the ESP32 will use (router DNS / DHCP host entry)
HOST_IP="${2:-192.168.1.50}"      # LAN IP of the Docker host
mkdir -p certs && cd certs
openssl req -x509 -new -nodes -newkey rsa:2048 -sha256 -days 3650 \
  -keyout ca.key -out ca.crt -subj "/CN=IoT Lab CA"
openssl req -new -nodes -newkey rsa:2048 -keyout server.key -out server.csr -subj "/CN=${HOST_DNS}"
cat > server.ext <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:${HOST_DNS},DNS:mosquitto,DNS:localhost,IP:${HOST_IP}
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out server.crt -days 825 -sha256 -extfile server.ext
chmod 600 ca.key
echo "Done. Keep ca.key offline; paste ca.crt into firmware secrets.h."
