# Refrigerator / Medicine-Fridge Monitor (Raspberry Pi + Sense HAT v2 → MQTT TLS → TimescaleDB → Grafana)

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.
>
> If you use this to watch a medicine, vaccine, or lab-sample fridge, treat it as a learning project only: it is **not a certified medical or cold-chain monitoring device** and must not replace a calibrated, alarmed fridge thermometer or the monitoring your procedures require.

## Goal

Turn a **Raspberry Pi with a Sense HAT v2** placed inside a refrigerator into a cold-storage monitor that reports:

- **Cabinet temperature, humidity and pressure** (Sense HAT v2 humidity and pressure sensors), plus the **dew point**.
- **Door open / closed**, inferred from the Sense HAT v2 **colour and brightness sensor** (TCS3400 on current Sense HAT v2 boards) clear channel (light comes in when the door opens), with hysteresis so flicker does not chatter.
- **Compressor running / idle**, inferred from the **IMU accelerometer** vibration level (the compressor makes the cabinet vibrate).
- **Door-opening counts**, how long the door has been open, and alarms: `temp_high` (above 8 °C for 10 min by default), `temp_low` (below 2 °C), `door_left_open` (open ≥ 60 s), and `compressor_idle` (no compressor activity for 2 h).

The **8x8 LED matrix** shows status (green = OK, yellow = door open or acknowledged alarm, red = active unacknowledged alarm), a white stripe while the door is open, and a blue corner while the compressor runs. Pressing the **joystick middle** acknowledges an alarm; up/down scrolls the current temperature. Telemetry (every 10 s) and events go over **MQTT over TLS 1.2** with per-device usernames/ACLs and a retained Last Will. A Python ingest service writes **TimescaleDB** hypertables (5-minute continuous aggregate, 90-day retention), and **Grafana** is provisioned with a dashboard. A simulator drives the stack without hardware.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Raspberry Pi (3, 4 or 5) with Raspberry Pi OS | 1 | Wi-Fi or Ethernet |
| Sense HAT v2 | 1 | Temperature, humidity, pressure, IMU, colour/brightness sensor, joystick, 8x8 LED matrix |
| USB power bank or long USB-C/micro-USB power lead | 1 | Route the cable through the door gasket; a power bank avoids running mains cable into the fridge |
| Small splash-resistant enclosure or zip bag with desiccant | 1 | Protect the Pi from condensation when the door opens |
| Reference thermometer (fridge thermometer) | 1 | Calibrate `TEMP_OFFSET_C` |
| Docker host (Linux / macOS / another Raspberry Pi) | 1 | Mosquitto TLS, TimescaleDB, ingest, Grafana |
| Optional: isolated IoT Wi-Fi / VLAN | 1 | Keep the Pi off the main LAN |

## Wiring

The Sense HAT v2 plugs straight onto the Raspberry Pi 40-pin GPIO header. No jumper wires are needed.

| Sense HAT v2 pin | Raspberry Pi pin | Function |
|---|---|---|
| 1, 17 | 3.3 V | Sensor power |
| 2, 4 | 5 V | LED matrix power |
| 3 | GPIO2 (SDA) | I2C data (all sensors, joystick controller) |
| 5 | GPIO3 (SCL) | I2C clock |
| 6, 9, 14, 20, 25, 30, 34, 39 | GND | Ground |
| 27, 28 | GPIO0 / GPIO1 (ID EEPROM) | HAT identification |

Mount the Sense HAT on the Pi, seat the Pi in its enclosure on a shelf away from the cooling plate, and run the power cable out through the gasket. Enable I2C with `sudo raspi-config` → Interface Options → I2C.

## Layout

```
.env.example
.gitignore
gen-certs.sh
make-passwd.sh
docker-compose.yml
db/init.sql
scripts/create-grafana-user.sh
mosquitto/config/mosquitto.conf
mosquitto/config/acl
mosquitto/certs/.gitkeep
ingest/Dockerfile
ingest/ingest.py
ingest/requirements.txt
grafana/provisioning/datasources/timescale.yml
grafana/provisioning/dashboards/dashboards.yml
grafana/provisioning/dashboards/json/fridge-dashboard.json
pi/fridge_monitor.py
pi/fridge-monitor.service
pi/pi.env.example
pi/requirements.txt
simulator/simulate_fridge.py
```

## Run it: backend (Docker host)

1. Copy the templates and set your own passwords:

   ```bash
   cp .env.example .env
   nano .env
   ```

2. Create the lab CA and broker certificate. Put the Docker host's LAN IP in `BROKER_IP` so the Pi can verify the certificate:

   ```bash
   chmod +x gen-certs.sh make-passwd.sh scripts/create-grafana-user.sh
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ```

3. Create the broker password file (device user `fridge-01` and `ingest`):

   ```bash
   ./make-passwd.sh
   ```

4. Start the stack and create the read-only Grafana database role:

   ```bash
   docker compose up -d --build
   ./scripts/create-grafana-user.sh
   docker compose restart grafana
   ```

5. Optional, without hardware: run the simulator from the project folder.

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt
   set -a; . ./.env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_fridge.py
   ```

## Run it: Raspberry Pi

1. Install dependencies:

   ```bash
   sudo apt update && sudo apt install -y python3-venv python3-sense-hat i2c-tools
   sudo useradd --system --create-home --shell /usr/sbin/nologin fridge || true
   sudo mkdir -p /opt/fridge /etc/fridge
   sudo cp pi/fridge_monitor.py pi/requirements.txt /opt/fridge/
   sudo python3 -m venv --system-site-packages /opt/fridge/venv
   sudo /opt/fridge/venv/bin/pip install -r /opt/fridge/requirements.txt
   ```

2. Copy `mosquitto/certs/ca.crt` from the Docker host to `/etc/fridge/ca.crt`. Copy `pi/pi.env.example` to `/etc/fridge/pi.env`, fill in the broker address and the device password, then lock it down:

   ```bash
   sudo cp pi/pi.env.example /etc/fridge/pi.env
   sudo nano /etc/fridge/pi.env
   sudo chown -R fridge:fridge /etc/fridge /opt/fridge
   sudo chmod 600 /etc/fridge/pi.env
   ```

3. Run it in the foreground first:

   ```bash
   sudo -u fridge sh -c 'set -a; . /etc/fridge/pi.env; exec /opt/fridge/venv/bin/python /opt/fridge/fridge_monitor.py'
   ```

   To test the logic on a desk without a Sense HAT, add `SIMULATE=1`.

4. Install the service:

   ```bash
   sudo cp pi/fridge-monitor.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now fridge-monitor
   journalctl -u fridge-monitor -f
   ```

## Calibration

- Put a reference thermometer next to the Pi for an hour and set `TEMP_OFFSET_C` to reference minus measured (the Sense HAT sits on the warm Pi, so this is usually negative).
- With the door closed, note `light_clear` in the log (near 0 in a dark fridge). With the door open, note the value. Set `DOOR_OPEN_LUX` about halfway and `DOOR_CLOSE_LUX` a little above the closed value.
- Watch `vibration_g`: it should jump while the compressor runs. Set `VIB_ON_G` between the idle and running levels. If the fridge is nearly vibration-free, rely on the temperature cycle instead.

## How to verify it works

- `docker compose ps` shows all four services up, and `docker compose logs ingest` prints `connected and subscribed`.
- On the Pi, the log prints one JSON telemetry line every 10 s.
- Open the fridge door: the matrix shows a white stripe and turns yellow, and a `door_open` event is logged. Leave it open for more than 60 s: the matrix turns red (`door_left_open`). Close it and check `door_closed` with `duration_s`.
- Press the joystick: the alarm is acknowledged and the matrix turns yellow with a yellow corner dot.
- Check the broker rejects plaintext and anonymous clients:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 1883 -t '#' -v        # should fail: nothing listens on 1883
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt -t '#' -v   # should fail: no credentials
  ```

- Watch traffic with credentials:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt -u ingest -P "$MQTT_INGEST_PASS" -t 'home/fridge/#' -v
  ```

- Check the database:

  ```bash
  docker compose exec timescaledb psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c "SELECT time, device_id, temp_avg_c, door_open, compressor_on, alarms FROM fridge_telemetry ORDER BY time DESC LIMIT 5;" \
    -c "SELECT time, event, detail FROM fridge_events ORDER BY time DESC LIMIT 10;"
  ```

- Open Grafana at `http://<docker-host>:3000`, sign in with the admin credentials from `.env`, and open **Fridge / Medicine-Fridge Monitor (Sense HAT v2)**. Pick the device in the dropdown.

## Security basics

- No secrets are committed: credentials live in `.env` and `/etc/fridge/pi.env` (gitignored / chmod 600), and only `.example` templates are in the repo.
- MQTT is TLS 1.2 only on port 8883, with a private CA, certificate hostname/IP checks on the clients, passwords, `allow_anonymous false`, and ACLs so each device can only write its own `home/fridge/<device>/...` topics. The device username must equal `DEVICE_ID`.
- The ingest service takes the device identity from the topic, not from the payload.
- Grafana uses its own read-only database role, sign-up is disabled, and TimescaleDB is not published to the host.
- Run the Pi service as an unprivileged user with systemd hardening. Keep certificates and `ca.key` off shared storage.

## Extension idea

Add Grafana alert rules on `fridge_telemetry` (for example `temp_avg_c > 8` for 10 minutes, or no rows for 5 minutes to catch a silent Pi) with an email or Telegram contact point, and publish a retained `home/fridge/<id>/cmd` message so a joystick-acknowledged alarm can also be acknowledged from a phone.
