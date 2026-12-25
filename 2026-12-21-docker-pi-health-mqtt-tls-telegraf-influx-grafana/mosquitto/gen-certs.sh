#!/usr/bin/env bash
# Usage: ./mosquitto/gen-certs.sh <broker-hostname-or-ip>
# Creates a private CA and a server certificate valid for the broker name you give,
# plus "mosquitto" (used by Telegraf inside Docker) and "localhost".
set -euo pipefail
HOST="${1:?usage: $0 <broker-hostname-or-ip>}"
cd "$(dirname "$0")"
mkdir -p certs && cd certs
if [[ "$HOST" =~ ^[0-9.]+$ ]]; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
SAN="$SAN,DNS:mosquitto,DNS:localhost"

openssl genrsa -out ca.key 4096
openssl req -x509 -new -nodes -key ca.key -sha256 -days 1825 -subj "/CN=pihealth-lab-ca" -out ca.crt
openssl genrsa -out server.key 2048
openssl req -new -key server.key -subj "/CN=$HOST" -out server.csr
printf "subjectAltName=%s\nextendedKeyUsage=serverAuth\n" "$SAN" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out server.crt -days 825 -sha256 -extfile server.ext
rm -f server.csr server.ext ca.srl
# The mosquitto container user must be able to read the key; keep the CA key private.
chmod 644 server.key server.crt ca.crt
chmod 600 ca.key
echo "Certificates written to mosquitto/certs/. Copy ca.crt (only) to each Raspberry Pi."
