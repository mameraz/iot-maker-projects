#!/usr/bin/env bash
# Creates a private lab CA and a PostgreSQL server certificate in ./certs (gitignored).
# Usage: ./gen-certs.sh <server-LAN-IP-or-hostname>   (the value the Pi will put in PGHOST)
set -euo pipefail
HOST="${1:?usage: ./gen-certs.sh <server-ip-or-hostname>}"
cd "$(dirname "$0")"
mkdir -p certs
cd certs
if [[ "$HOST" =~ ^[0-9.]+$ ]]; then
  SAN="IP:$HOST,DNS:postgres,DNS:localhost"
else
  SAN="DNS:$HOST,DNS:postgres,DNS:localhost"
fi
openssl req -x509 -newkey rsa:3072 -nodes -days 825 \
  -keyout ca.key -out ca.crt -subj "/CN=eda-lab-ca"
openssl req -newkey rsa:3072 -nodes -keyout server.key -out server.csr -subj "/CN=$HOST"
printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' "$SAN" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -out server.crt -extfile server.ext
rm -f server.csr server.ext
chmod 600 ca.key server.key
# PostgreSQL in the official image runs as uid 999 and refuses keys others can read.
sudo chown 999:999 server.key
echo "Done. Copy certs/ca.crt (public) to the Pi. Keep ca.key and server.key private."
