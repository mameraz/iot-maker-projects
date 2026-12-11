#!/usr/bin/env bash
# Run on the Raspberry Pi (Raspberry Pi OS Bookworm) from inside the pi/ folder.
set -euo pipefail
cd "$(dirname "$0")"
sudo apt-get update
sudo apt-get install -y sense-hat python3-venv python3-dev i2c-tools postgresql-client
sudo raspi-config nonint do_i2c 0
# --system-site-packages lets the venv see the apt-installed sense_hat module
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
if [ ! -f eda.env ]; then
  cp eda.env.example eda.env
  chmod 600 eda.env
  echo "Created eda.env. Edit it before starting the logger."
fi
echo "Next: copy server/certs/ca.crt to $(pwd)/ca.crt, edit eda.env, then run:"
echo "  .venv/bin/python eda_logger.py --selftest"
