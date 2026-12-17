#!/usr/bin/env bash
# One-time setup: lab CA + broker certificate, and the Mosquitto password file.
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo "Copy .env.example to .env and fill it in first." >&2; exit 1; }
set -a; . ./.env; set +a
: "${BROKER_IP:?}" "${MQTT_DEVICE_USER:?}" "${MQTT_DEVICE_PASSWORD:?}" "${MQTT_TELEGRAF_PASSWORD:?}" "${MQTT_OPS_PASSWORD:?}"

C=mosquitto/certs
mkdir -p "$C" mosquitto/auth

if [ ! -f "$C/ca.crt" ]; then
  echo "Creating lab CA and broker certificate (SAN: mosquitto, localhost, $BROKER_IP)"
  openssl req -x509 -newkey rsa:3072 -nodes -days 825 -sha256 \
    -keyout "$C/ca.key" -out "$C/ca.crt" -subj "/CN=garden-lab-ca"
  openssl req -newkey rsa:2048 -nodes -keyout "$C/server.key" -out "$C/server.csr" -subj "/CN=mosquitto"
  printf 'subjectAltName=DNS:mosquitto,DNS:localhost,IP:%s\nextendedKeyUsage=serverAuth\n' "$BROKER_IP" > "$C/san.ext"
  openssl x509 -req -in "$C/server.csr" -CA "$C/ca.crt" -CAkey "$C/ca.key" -CAcreateserial \
    -out "$C/server.crt" -days 825 -sha256 -extfile "$C/san.ext"
  rm -f "$C/server.csr" "$C/san.ext"
  chmod 600 "$C/ca.key" "$C/server.key"
else
  echo "Certificates already exist in $C (delete the folder to regenerate)."
fi

echo "Writing Mosquitto password file"
docker run --rm -v "$PWD/mosquitto/auth:/auth" eclipse-mosquitto:2.0.20 sh -c '
  rm -f /auth/passwd && touch /auth/passwd && chmod 600 /auth/passwd &&
  mosquitto_passwd -b /auth/passwd "$1" "$2" &&
  mosquitto_passwd -b /auth/passwd telegraf "$3" &&
  mosquitto_passwd -b /auth/passwd ops "$4"' sh \
  "$MQTT_DEVICE_USER" "$MQTT_DEVICE_PASSWORD" "$MQTT_TELEGRAF_PASSWORD" "$MQTT_OPS_PASSWORD"

echo
echo "Done. Paste this CA certificate into firmware/esp32_irrigation/secrets.h (SECRET_CA_CERT):"
cat "$C/ca.crt"
