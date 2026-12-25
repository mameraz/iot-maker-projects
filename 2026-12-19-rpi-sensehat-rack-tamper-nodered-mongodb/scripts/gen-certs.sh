#!/usr/bin/env bash
set -euo pipefail

# Usage: ./scripts/gen-certs.sh [EXTRA_LAN_IP]
# Generates a local CA and a Mosquitto server certificate with SANs for Docker & LAN.

EXTRA_IP="${1:-}"
CERT_DIR="./certs"
mkdir -p "${CERT_DIR}"

SAN="DNS:mosquitto,DNS:localhost,IP:127.0.0.1"
if [[ -n "${EXTRA_IP}" ]]; then
  SAN="${SAN},IP:${EXTRA_IP}"
fi

echo "[certs] Generating local CA..."
openssl req -x509 -newkey rsa:4096 -sha256 -days 825 -nodes \
  -keyout "${CERT_DIR}/ca.key" \
  -out "${CERT_DIR}/ca.crt" \
  -subj "/CN=RackMonitor-Local-CA"

echo "[certs] Generating Mosquitto server key & CSR (SAN=${SAN})..."
openssl req -newkey rsa:2048 -nodes \
  -keyout "${CERT_DIR}/server.key" \
  -out "${CERT_DIR}/server.csr" \
  -subj "/CN=mosquitto"

cat > "${CERT_DIR}/server.ext" <<EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = ${SAN}
EOF

openssl x509 -req -in "${CERT_DIR}/server.csr" \
  -CA "${CERT_DIR}/ca.crt" -CAkey "${CERT_DIR}/ca.key" -CAcreateserial \
  -out "${CERT_DIR}/server.crt" -days 825 -sha256 \
  -extfile "${CERT_DIR}/server.ext"

rm -f "${CERT_DIR}/server.csr" "${CERT_DIR}/server.ext"
chmod 600 "${CERT_DIR}/ca.key" "${CERT_DIR}/server.key"
chmod 644 "${CERT_DIR}/ca.crt" "${CERT_DIR}/server.crt"

echo "[certs] Done. Copy ${CERT_DIR}/ca.crt to your Raspberry Pi."
