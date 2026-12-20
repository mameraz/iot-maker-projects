#!/usr/bin/env bash
# Usage: ./gen-certs.sh <broker-hostname-or-ip>   (lab CA + server cert, output in ./certs)
set -euo pipefail
HOST="${1:?Usage: $0 <broker-hostname-or-ip>}"
cd "$(dirname "$0")"
mkdir -p certs && cd certs
if [[ "$HOST" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
SAN="$SAN,DNS:mosquitto,DNS:localhost"
openssl req -x509 -newkey rsa:2048 -nodes -days 825 -keyout ca.key -out ca.crt \
  -subj "/CN=EDA Lab CA" -addext "basicConstraints=critical,CA:TRUE"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=$HOST"
printf "subjectAltName=%s\nbasicConstraints=CA:FALSE\n" "$SAN" > san.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out server.crt -days 825 -extfile san.ext
chmod 600 ca.key
chmod 644 server.key   # lab convenience so the container user can read it
rm -f server.csr san.ext
echo "Done. Paste certs/ca.crt into firmware/eda_node/secrets.h"
