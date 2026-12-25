#!/usr/bin/env bash
set -euo pipefail
HOST_IP=${1:?usage: ./make-certs.sh <broker-LAN-IP> [dns-name]}
HOST_DNS=${2:-ecg-broker.local}
mkdir -p certs && cd certs
openssl req -x509 -newkey rsa:2048 -nodes -days 825 -sha256 \
  -keyout ca.key -out ca.crt -subj "/CN=ECG Lab CA"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=${HOST_DNS}"
printf "subjectAltName=DNS:%s,DNS:mosquitto,DNS:localhost,IP:%s\nextendedKeyUsage=serverAuth\n" \
  "$HOST_DNS" "$HOST_IP" > san.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -sha256 -extfile san.ext -out server.crt
echo "Done. Paste certs/ca.crt into firmware secrets.h"
