#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  echo "Creating .env from .env.example with random passwords..."
  cp .env.example .env
  rand_pw() { openssl rand -base64 18 | tr -dc 'A-Za-z0-9' | head -c 20; }
  sed -i.bak     -e "s/change-me-device-pass/$(rand_pw)/"     -e "s/change-me-ingest-pass/$(rand_pw)/"     -e "s/change-me-db-pass/$(rand_pw)/"     -e "s/change-me-grafana-pass/$(rand_pw)/"     .env && rm -f .env.bak
  echo "Generated .env — review BROKER_IP inside .env before flashing the UNO R4."
fi

# shellcheck disable=SC1091
source .env

mkdir -p pki mosquitto/certs mosquitto/auth

if [[ ! -f pki/ca.key ]]; then
  echo "Generating local CA + Mosquitto TLS certificate for IP ${BROKER_IP}..."
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650     -keyout pki/ca.key -out pki/ca.crt     -subj "/CN=IoT-Lab-Dosing-CA"

  cat > pki/broker.ext <<EOF
subjectAltName = IP:${BROKER_IP},DNS:mosquitto,DNS:localhost
extendedKeyUsage = serverAuth
EOF

  openssl req -newkey rsa:2048 -nodes     -keyout pki/broker.key -out pki/broker.csr     -subj "/CN=${BROKER_IP}"

  openssl x509 -req -in pki/broker.csr -CA pki/ca.crt -CAkey pki/ca.key     -CAcreateserial -out pki/broker.crt -days 825 -sha256     -extfile pki/broker.ext
fi

cp pki/ca.crt mosquitto/certs/ca.crt
cp pki/broker.crt mosquitto/certs/broker.crt
cp pki/broker.key mosquitto/certs/broker.key
chmod 644 mosquitto/certs/ca.crt mosquitto/certs/broker.crt
chmod 600 mosquitto/certs/broker.key

echo "Generating Mosquitto password file..."
: > mosquitto/auth/passwd
docker run --rm -v "$(pwd)/mosquitto/auth:/auth" eclipse-mosquitto:2.0   mosquitto_passwd -b /auth/passwd "${MQTT_DEVICE_USER}" "${MQTT_DEVICE_PASS}"
docker run --rm -v "$(pwd)/mosquitto/auth:/auth" eclipse-mosquitto:2.0   mosquitto_passwd -b /auth/passwd "${MQTT_INGEST_USER}" "${MQTT_INGEST_PASS}"

echo "Setup complete."
echo "Next:"
echo "  1) Copy firmware/uno_r4_syringe_dosing/arduino_secrets.h.example -> arduino_secrets.h"
echo "     and paste mosquitto/certs/ca.crt + credentials from .env."
echo "  2) Start stack: docker compose up -d --build"
echo "  3) Optional hardware-free test: python3 simulator/simulate_pump.py"
