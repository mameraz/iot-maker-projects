#!/usr/bin/env bash
# Creates a private lab CA and a broker certificate in ./certs (gitignored).
# Usage: ./scripts/gen-certs.sh mqtt.lab.lan   (a hostname that resolves to the Docker host)
set -euo pipefail
cd "$(dirname "$0")/.."
if [ $# -ge 1 ]; then HOST=$1; else HOST=mqtt.lab.lan; fi

mkdir -p certs
cd certs
if [ ! -f ca.key ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt \
    -days 825 -subj "/CN=EMG Lab CA"
fi

openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj "/CN=$HOST"
cat > server.ext <<EOF
subjectAltName=DNS:$HOST,DNS:mosquitto,DNS:localhost
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -out server.crt -days 397 -sha256 -extfile server.ext
rm -f server.csr server.ext

chmod 600 ca.key
# The broker runs as uid 1883 inside the container and must read the key (lab setup).
chmod 644 server.key server.crt ca.crt
echo "certs/ca.crt is the public CA to paste into secrets.h. Keep certs/ca.key private."
