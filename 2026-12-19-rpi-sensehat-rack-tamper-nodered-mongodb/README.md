# Raspberry Pi Sense HAT v2 Server-Rack Environmental & Tamper Monitor (MQTT TLS + HMAC → Node-RED → MongoDB)

> **Status:** Not tested on hardware. Verified statically (syntax & schema checks); review pinout, sensor calibration, and credentials before deploying.

## Goal
Monitor a home-lab server rack, network closet, or equipment cabinet using a **Raspberry Pi with Sense HAT v2**:
- Detect **thermal & humidity excursions** (temperature + relative humidity + barometric pressure).
- Detect **physical tampering**: cabinet door opening via the Sense HAT v2's **TCS34725 ambient light sensor** and chassis bumps/tilts via the **3-axis IMU accelerometer**.
- Display live status (`OK` green, `WARN` amber, `ALARM` flashing red) on the **8×8 RGB LED matrix**, with local alarm acknowledgement via the **joystick middle button**.
- Authenticate and sign every telemetry packet with **MQTT over TLS 1.2+**, **per-device Mosquitto ACLs**, **Last Will & Testament (LWT)** presence, and **HMAC-SHA256 payload signing**.
- Ingest, verify, and alert in **Node-RED**, storing readings in a **MongoDB 7 native Time-Series collection** (30-day TTL) plus separate `alerts`, `security_rejects`, and `device_status` audit collections.

## Parts List
- **Raspberry Pi** (3B+, 4, 5, or Zero 2 W) running Raspberry Pi OS Bookworm with Wi-Fi or Ethernet
- **Raspberry Pi Sense HAT v2** (built-in temperature/humidity/pressure sensors, IMU accelerometer, TCS34725 colour/light sensor, 8×8 RGB LED matrix, 5-way joystick)
- **5V USB-C power supply** (optional: Pi UPS HAT for power-loss resilience)
- **Docker host** (laptop, NUC, or second Pi) running Docker & Docker Compose v2

## Wiring Table (Sense HAT v2 on 40-Pin GPIO Header)
The Sense HAT v2 seats directly onto the Raspberry Pi's 40-pin GPIO header—no breadboard or jumper wires needed. Key buses used by this project:

| Raspberry Pi Pin | BCM GPIO | Function | Sense HAT v2 Component |
|---|---|---|---|
| Pin 1 / 17 | 3V3 | 3.3 V logic power | Sensors & logic |
| Pin 2 / 4 | 5V | 5 V power | 8×8 LED matrix |
| Pin 6 / 9 / 14 / 20 / 25 / 30 / 34 / 39 | GND | Ground | Common ground |
| Pin 3 | GPIO 2 (SDA1) | I2C1 Data | HTS221/LPS25H, IMU, TCS34725 colour sensor, ATTiny88 |
| Pin 5 | GPIO 3 (SCL1) | I2C1 Clock | Same I2C1 bus |
| Pin 27 / 28 | ID_SD / ID_SC | HAT EEPROM I2C0 | Auto-configuration EEPROM |

## Architecture
```
Raspberry Pi + Sense HAT v2
  └─ pi/rack_monitor.py (HMAC-SHA256 signed JSON + LWT)
       │ MQTT over TLS 1.2+ (port 8883, per-device ACL)
       ▼
Mosquitto 2 (Docker)
       │
       ▼
Node-RED 4 (Docker, authenticated editor)
  ├─ Verifies HMAC-SHA256 → rejects invalid frames to MongoDB `security_rejects`
  ├─ Writes valid telemetry → MongoDB Time-Series `telemetry` (30-day TTL)
  ├─ Evaluates tamper/thermal/LWT rules → MongoDB `alerts` + `device_status`
  └─ Exposes `GET http://127.0.0.1:1880/rack/summary`
```

## Quick Start (Docker Stack)
1. Copy `.env.example` to `.env` and replace every `CHANGE_ME_*` value (generate `RACK_HMAC_SECRET` with `openssl rand -hex 32`).
2. Generate TLS certificates (pass your Docker host's LAN IP so the Pi can verify the server certificate):
   ```bash
   ./scripts/gen-certs.sh 192.168.1.50
   ```
3. Generate Mosquitto password file and Node-RED admin password hash:
   ```bash
   ./scripts/setup.sh
   ```
4. Start the stack:
   ```bash
   docker compose up -d --build
   ```
5. Open Node-RED at `http://127.0.0.1:1880`, log in with `NODERED_ADMIN_USER` / `NODERED_ADMIN_PASS`, double-click the **Mosquitto TLS** broker config inside any MQTT node, enter `MQTT_INGEST_USER` and `MQTT_INGEST_PASS` on the **Security** tab, and click **Deploy**.

## Quick Start (Raspberry Pi)
1. Enable I2C (`sudo raspi-config` → Interface Options → I2C → Enable) and install system Sense HAT support:
   ```bash
   sudo apt update && sudo apt install -y sense-hat python3-venv
   ```
2. Copy `pi/rack_monitor.py`, `pi/requirements.txt`, `pi/pi.env.example`, and `certs/ca.crt` to `~/rack-monitor/` on the Pi.
3. Create a venv that inherits system `sense_hat` packages, install deps, and configure `pi.env`:
   ```bash
   cd ~/rack-monitor
   python3 -m venv --system-site-packages .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp pi.env.example pi.env && chmod 600 pi.env
   # Edit pi.env with your Docker host LAN IP, MQTT_PASS, and RACK_HMAC_SECRET
   python3 rack_monitor.py
   ```

## Verify It Works (With or Without Hardware)
Run the included simulator on your Docker host:
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r pi/requirements.txt
python3 sim/simulate_rack_node.py
```
Then query the live Node-RED summary endpoint:
```bash
curl -s http://127.0.0.1:1880/rack/summary | python3 -m json.tool
```
You should see:
- `latest_telemetry` populated with the normal & excursion readings,
- `security_rejects_total: 1` (proving the tampered bad-HMAC packet was blocked),
- `open_alerts_count: 0` (because the simulator's signed `local_ack` event acknowledged them).

Inspect the MongoDB collections directly:
```bash
docker exec -i rack-mongodb mongosh -u "$MONGO_APP_USER" -p "$MONGO_APP_PASS" --authenticationDatabase rack_monitor rack_monitor < mongo/queries.js
```

## Security Notes
- Never commit `.env`, `pi/pi.env`, `certs/`, `nodered/.nodered.env`, or `mosquitto/config/passwd`.
- MongoDB and Node-RED are bound to `127.0.0.1` by default; if exposing Node-RED on your LAN, put it behind a TLS reverse proxy (Caddy/Traefik/Nginx).
- Mosquitto enforces TLS 1.2+, password authentication, and per-device ACLs so a compromised node cannot spoof another rack's topic.
- Node-RED enforces HMAC-SHA256 verification using `crypto.timingSafeEqual` before writing telemetry.

## Extension Idea
Add a **MongoDB Change Stream** or **Node-RED HTTP Request node** wired to `ALERT_WEBHOOK_URL` (Telegram, Slack, or PagerDuty) with a 5-minute per-device cooldown, and pair it with a second Raspberry Pi or ESP32 outside the rack to compute **intake-vs-exhaust ΔT** (thermal rise across the rack).
