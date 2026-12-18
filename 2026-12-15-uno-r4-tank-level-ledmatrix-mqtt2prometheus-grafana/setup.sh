#!/usr/bin/env bash
# One-time setup: private CA + broker cert, Mosquitto password file and ACL.
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo "Copy .env.example to .env and set real values first." >&2; exit 1; }
set -a; . ./.env; set +a
for v in BROKER_IP MQTT_DEVICE_PASS MQTT_M2P_PASS MQTT_OPS_PASS GRAFANA_ADMIN_PASSWORD; do
  [ -n "$(printenv "$v" || true)" ] || { echo "$v is empty in .env" >&2; exit 1; }
done

mkdir -p certs mosquitto/auth
if [ ! -f certs/ca.crt ]; then
  echo "Creating private CA and broker certificate (SAN: mosquitto, localhost, 127.0.0.1, $BROKER_IP)"
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 825 \
    -keyout certs/ca.key -out certs/ca.crt -subj "/CN=tank-lab-ca"
  openssl req -newkey rsa:2048 -nodes -sha256 \
    -keyout certs/server.key -out certs/server.csr -subj "/CN=mosquitto"
  printf 'subjectAltName=DNS:mosquitto,DNS:localhost,IP:127.0.0.1,IP:%s\nextendedKeyUsage=serverAuth\n' "$BROKER_IP" > certs/server.ext
  openssl x509 -req -in certs/server.csr -CA certs/ca.crt -CAkey certs/ca.key -CAcreateserial \
    -days 825 -sha256 -extfile certs/server.ext -out certs/server.crt
  rm -f certs/server.csr certs/server.ext
  chmod 600 certs/ca.key
fi

cp mosquitto/acl mosquitto/auth/acl
docker run --rm \
  -e DEV="$MQTT_DEVICE_PASS" -e M2P="$MQTT_M2P_PASS" -e OPS="$MQTT_OPS_PASS" \
  -v "$PWD/mosquitto/auth:/auth" -v "$PWD/certs:/certs" \
  eclipse-mosquitto:2 sh -c '
    set -e
    rm -f /auth/passwd
    mosquitto_passwd -c -b /auth/passwd tank01 "$DEV"
    mosquitto_passwd -b /auth/passwd m2p "$M2P"
    mosquitto_passwd -b /auth/passwd ops "$OPS"
    chown 1883:1883 /auth/passwd /auth/acl /certs/server.key
    chmod 0700 /auth/passwd /auth/acl
    chmod 0600 /certs/server.key
  '
echo "Done. Paste certs/ca.crt into firmware/tank_level_r4/arduino_secrets.h, then: docker compose up -d"
