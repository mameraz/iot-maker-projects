# Raspberry Pi Fleet Health → MQTT over TLS → Telegraf → InfluxDB 2 → Grafana (Docker Compose)

> **Not tested on hardware.** Syntax-checked only. Bench-test before trusting it.

## Goal
Monitor one or more Raspberry Pis (CPU temperature, load, memory, disk, uptime, under-voltage/throttling flags) with a complete Docker Compose edge stack: Mosquitto (TLS 1.2, per-user passwords, topic ACLs, Last Will), Telegraf (MQTT consumer), InfluxDB 2.7 (30-day retention) and a provisioned Grafana dashboard. A Raspberry Pi with Sense HAT v2 can optionally show a green/orange/red status colour on its LED matrix.

## Parts
- Docker host (laptop, mini-PC or another Pi) with Docker Compose v2 and openssl
- Raspberry Pi (any model with Raspberry Pi OS and Python 3.9+); optional Sense HAT v2
- Same LAN; keep it on an isolated IoT VLAN/SSID if you can

## Wiring
| From | To |
|---|---|
| Sense HAT v2 (optional) | Pi 40-pin header (stacked) |
| Nothing else | Metrics come from /sys, /proc and vcgencmd |

## Layout
~~~
docker-compose.yml  .env.example  .gitignore
mosquitto/  mosquitto.conf  acl  gen-certs.sh  create-users.sh
telegraf/telegraf.conf
grafana/provisioning/{datasources,dashboards}  grafana/dashboards/pi-health.json
pi/  pi_health.py  requirements.txt  pi.env.example  pi-health.service
~~~

## Run
1. On the Docker host: `cp .env.example .env` and replace every value with long random strings (no spaces, quotes or $).
2. `./mosquitto/gen-certs.sh <docker-host-ip-or-name>` (use the name/IP the Pi will connect to).
3. `./mosquitto/create-users.sh pi-lab-01` and enter a device password (repeat for more Pis with different names).
4. `docker compose up -d`
5. Copy `mosquitto/certs/ca.crt` (never `ca.key`) to the Pi, e.g. `scp mosquitto/certs/ca.crt pi@raspberrypi:pi-health/`. Also copy the `pi/` files there.
6. On the Pi:
~~~bash
cd ~/pi-health
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt            # add: pip install sense-hat   (only if SENSE_HAT=1)
cp pi.env.example pi.env && chmod 600 pi.env && nano pi.env
set -a; . ./pi.env; set +a; python3 pi_health.py
~~~
7. Optional autostart: edit paths/user in `pi-health.service`, then `sudo cp pi-health.service /etc/systemd/system/ && sudo systemctl enable --now pi-health`.
8. Open http://localhost:3000 (admin / your `GRAFANA_ADMIN_PASSWORD`) → dashboard **Raspberry Pi fleet health**.

## Verify
- The Pi prints "MQTT connected" and a JSON line every 10 s.
- `docker compose logs telegraf` shows no TLS or auth errors.
- Query InfluxDB: `docker compose exec influxdb influx query 'from(bucket:"pihealth") |> range(start:-5m) |> filter(fn:(r)=>r._measurement=="pi_health") |> last()' --org lab` (add `--token` with your `INFLUX_TOKEN` if the CLI asks).
- Run `stress-ng --cpu 4 --timeout 120` on the Pi: the temperature and load panels climb (and the LED matrix turns orange/red with SENSE_HAT=1).
- Kill the script with `kill -9`: the Last Will flips the status panel to OFFLINE; a clean stop (Ctrl-C) also publishes offline.
- Anonymous connection must fail: `mosquitto_pub -h HOST -p 8883 --cafile mosquitto/certs/ca.crt -t pihealth/x/telemetry -m 1`.
- ACL check: a device user publishing to another device's topic is silently dropped.

## Security
No secrets in git (only `.example` templates); TLS 1.2 with a private CA and hostname verification; anonymous access disabled; per-user ACLs so a Pi can write only under its own name; the device identity is taken from the topic, not the payload; InfluxDB and Grafana bound to localhost; `ca.key` stays on the Docker host; Telegraf uses the InfluxDB admin token for simplicity: create a bucket-scoped write token for real use.

## Extension
Add a Grafana alert rule (CPU temp > 75 °C for 5 min, or no telemetry for 3 min) with a Telegram/e-mail contact point, or publish `vcgencmd measure_volts` as an extra field to catch failing power supplies.
