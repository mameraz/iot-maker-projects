#!/usr/bin/env bash
set -euo pipefail
HOST="${1:?usage: ./make-certs.sh <broker-ip-or-dns-name>}"
D=mosquitto/config/certs
mkdir -p "$D" && cd "$D"
openssl req -x509 -newkey rsa:3072 -nodes -days 825 \
  -keyout ca.key -out ca.crt -subj "/CN=IoT Lab CA"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=$HOST"
if [[ "$HOST" =~ ^[0-9.]+$ ]]; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
printf "subjectAltName=%s\nextendedKeyUsage=serverAuth\n" "$SAN" > san.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -out server.crt -extfile san.ext
rm -f server.csr san.ext
chmod 600 ca.key server.key
echo "Done. Copy certs/ca.crt to the Pi. Move ca.key off this host once you're done issuing certs."
