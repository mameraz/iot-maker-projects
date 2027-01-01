#!/usr/bin/env bash
# Installs the exporter on Raspberry Pi OS (Bookworm). Run: sudo ./install.sh
set -euo pipefail

APP_DIR=/opt/sensehat-exporter
CONF_DIR=/etc/sensehat-exporter
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo" >&2
  exit 1
fi

apt-get update
apt-get install -y sense-hat python3-venv

if ! id sensehat &>/dev/null; then
  useradd --system --home-dir /var/lib/sensehat-exporter --no-create-home --shell /usr/sbin/nologin sensehat
fi
for g in i2c input video gpio; do
  if getent group "$g" >/dev/null; then usermod -aG "$g" sensehat; fi
done

install -d -m 0755 "$APP_DIR"
install -m 0755 "$SRC_DIR/sensehat_exporter.py" "$APP_DIR/"
install -m 0644 "$SRC_DIR/requirements.txt" "$APP_DIR/"
python3 -m venv --system-site-packages "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

install -d -m 0750 -g sensehat "$CONF_DIR" "$CONF_DIR/tls"
if [[ ! -f "$CONF_DIR/sensehat-exporter.env" ]]; then
  install -m 0640 -g sensehat "$SRC_DIR/sensehat-exporter.env.example" "$CONF_DIR/sensehat-exporter.env"
fi

install -m 0644 "$SRC_DIR/sensehat-exporter.service" /etc/systemd/system/sensehat-exporter.service
systemctl daemon-reload

cat <<EOF
Installed. Next:
  1. Copy server.crt, server.key and ca.crt into $CONF_DIR/tls/
     sudo chown root:sensehat $CONF_DIR/tls/* && sudo chmod 0640 $CONF_DIR/tls/server.key
  2. Review $CONF_DIR/sensehat-exporter.env
  3. sudo systemctl enable --now sensehat-exporter
EOF
