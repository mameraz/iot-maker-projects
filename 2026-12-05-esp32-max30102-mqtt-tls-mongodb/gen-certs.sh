#!/usr/bin/env bash
set -euo pipefail
HOST_IP="${1:?usage: ./gen-certs.sh <broker LAN IP, e.g. 192.168.1.50>}"
mkdir -p certs
openssl req -x509 -new -nodes -newkey rsa:2048 -sha256 -days 825 \
  -keyout certs/ca.key -out certs/ca.crt -subj "/CN=Telemed Lab CA"
openssl req -new -nodes -newkey rsa:2048 \
  -keyout certs/server.key -out certs/server.csr -subj "/CN=mosquitto"
# IP listed as both IP and DNS SAN so older and newer mbedTLS builds on the ESP32 both match it
printf "subjectAltName=DNS:mosquitto,DNS:localhost,IP:%s,DNS:%s\nextendedKeyUsage=serverAuth\n" \
  "$HOST_IP" "$HOST_IP" > certs/san.ext
openssl x509 -req -in certs/server.csr -CA certs/ca.crt -CAkey certs/ca.key -CAcreateserial \
  -out certs/server.crt -days 825 -sha256 -extfile certs/san.ext
chmod 600 certs/ca.key
echo "Done. Paste certs/ca.crt into firmware secrets.h"
