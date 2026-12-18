#!/usr/bin/env bash
set -euo pipefail
NODE_IP="${1:?usage: ./gen-certs.sh <k3s-node-ip>}"
mkdir -p certs && cd certs
openssl req -x509 -newkey rsa:2048 -nodes -days 825 -sha256 \
  -keyout ca.key -out ca.crt -subj "/CN=vitals-lab-ca"
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr \
  -subj "/CN=mosquitto.vitals.svc"
cat > san.ext <<EOF
subjectAltName=DNS:mosquitto.vitals.svc,DNS:mosquitto.vitals.svc.cluster.local,DNS:${NODE_IP},IP:${NODE_IP}
extendedKeyUsage=serverAuth
basicConstraints=CA:FALSE
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -sha256 -extfile san.ext -out server.crt
chmod 600 ca.key server.key
echo "OK: certs/ca.crt certs/server.crt certs/server.key"
