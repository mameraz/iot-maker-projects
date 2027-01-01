#!/usr/bin/env bash
# One-time setup: random secrets, private CA + broker TLS cert, Mosquitto password file.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env ]]; then
  cp .env.example .env
  for key in INFLUX_PASSWORD INFLUX_TOKEN GRAFANA_ADMIN_PASSWORD MQTT_TELEGRAF_PASSWORD MQTT_DEVICE_PASSWORD; do
    sed -i "s|^${key}=change-me$|${key}=$(openssl rand -hex 24)|" .env
  done
  chmod 600 .env
  echo "Created .env with random secrets. Check BROKER_SANS (your server's LAN IP) before the certificate is created."
fi
set -a; source .env; set +a

mkdir -p pki mosquitto/certs mosquitto/auth
if [[ ! -f mosquitto/certs/server.crt ]]; then
  openssl req -x509 -newkey rsa:3072 -nodes -days 825 -sha256 -subj "/CN=iot-resp-ca" \
    -keyout pki/ca.key -out pki/ca.crt
  chmod 600 pki/ca.key
  openssl req -newkey rsa:2048 -nodes -subj "/CN=mosquitto" \
    -keyout mosquitto/certs/server.key -out pki/server.csr
  printf "subjectAltName=DNS:mosquitto,%s\nextendedKeyUsage=serverAuth\n" "${BROKER_SANS}" > pki/server.ext
  openssl x509 -req -in pki/server.csr -CA pki/ca.crt -CAkey pki/ca.key -CAcreateserial \
    -days 825 -sha256 -extfile pki/server.ext -out mosquitto/certs/server.crt
  cp pki/ca.crt mosquitto/certs/ca.crt
  chmod 600 mosquitto/certs/server.key
  rm -f pki/server.csr pki/server.ext
  echo "Broker certificate created for: DNS:mosquitto,${BROKER_SANS}"
fi

if [[ ! -f mosquitto/auth/passwd ]]; then
  docker run --rm -v "$PWD/mosquitto/auth:/auth" eclipse-mosquitto:2.0.20 sh -c \
    "mosquitto_passwd -b -c /auth/passwd telegraf '${MQTT_TELEGRAF_PASSWORD}' && \
     mosquitto_passwd -b /auth/passwd '${MQTT_DEVICE_USER}' '${MQTT_DEVICE_PASSWORD}' && \
     chmod 0700 /auth/passwd"
  echo "Mosquitto users created: telegraf, ${MQTT_DEVICE_USER}"
fi

echo
echo "Next: docker compose up -d"
echo "Copy mosquitto/certs/ca.crt to the Pi, and put MQTT_DEVICE_USER / MQTT_DEVICE_PASSWORD from .env into the Pi's resp.env."
