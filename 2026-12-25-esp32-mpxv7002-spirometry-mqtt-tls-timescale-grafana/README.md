# ESP32 MPXV7002DP Spirometry and Peak-Flow Trainer (MQTT TLS → TimescaleDB → Grafana)

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.
>
> **Educational only.** This is not a certified medical device and must not be used to diagnose, screen, or monitor anyone. Use a disposable mouthpiece and a bacterial/viral filter, and do not share a mouthpiece between people.

## Goal

Build a bench spirometry trainer around an **ESP32** and an **NXP MPXV7002DP** differential-pressure sensor (±2 kPa) across a small flow restriction:

- Sample differential pressure at **100 Hz** and convert it to flow with an orifice model, `Q = K × sign(ΔP) × sqrt(|ΔP|)`.
- During quiet breathing, estimate **tidal respiration rate** from expiratory onsets.
- After a button press, arm a **forced expiratory maneuver** and compute **peak expiratory flow (PEF)**, **FEV1**, **FVC**, and **FEV1/FVC**. The start of the maneuver is a flow threshold (0.40 L/s), not ATS back-extrapolation.
- Show live flow, pressure, respiration rate, and the last PEF on an optional **SSD1306 OLED**.
- Publish 1 Hz telemetry and maneuver events over **MQTT over TLS 1.2**, with a username that matches the device id, per-device ACLs, and a retained Last Will.
- Store samples in **TimescaleDB** (hypertable, 1-minute continuous aggregate, 30-day retention) and view them on a provisioned **Grafana** dashboard.
- Drive the stack without hardware using the Python simulator.

`FLOW_K` (default 4.0 L/s per √kPa) is a starting value. Calibrate it by pushing a known syringe volume through the tube and scaling K so the integrated volume matches.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| ESP32 DevKit (ESP32-WROOM-32) | 1 | Wi-Fi |
| MPXV7002DP differential pressure sensor, or a breakout labelled VS / GND / OUT | 1 | 5 V supply, analog output 0.5–4.5 V |
| 10 kΩ and 18 kΩ resistors | 1 each | Divider so 4.5 V becomes about 2.9 V at the ADC |
| 100 nF ceramic capacitor | 2 | One across VS–GND, one from the ADC node to GND |
| SSD1306 128×64 I2C OLED, address 0x3C | 1 | Optional |
| Momentary push button | 1 | Arms a forced maneuver |
| Flow tube with a small restriction, disposable mouthpiece, bacterial/viral filter | 1 | Keep the restriction modest so peak effort stays inside ±2 kPa |
| Silicone tubing to both sensor ports | 1 | Port nearer the mouth on the high-pressure side for expiration |
| 5 V supply for the sensor (ESP32 5V/VIN pin) | 1 | Sensor is specified for 4.75–5.25 V |
| Docker host | 1 | Mosquitto TLS, TimescaleDB, ingest, Grafana |

## Wiring

MPXV7002DP, top view, case 1351: pin 1 N/C, pin 2 VS, pin 3 GND, pin 4 VOUT, pins 5–8 N/C.

| From | To | Notes |
|---|---|---|
| MPXV7002DP pin 2 (VS) | ESP32 5V / VIN | 100 nF from VS to GND |
| MPXV7002DP pin 3 (GND) | ESP32 GND | Common ground |
| MPXV7002DP pin 4 (VOUT) | 10 kΩ resistor | Other end of the 10 kΩ goes to the ADC node |
| ADC node | ESP32 GPIO34 | ADC1 channel, input-only |
| ADC node | 18 kΩ resistor to GND | Divider ratio 18/28 ≈ 0.643; 4.5 V → ~2.89 V |
| ADC node | 100 nF to GND | Low-pass the analog reading |
| Button | GPIO27 and GND | Firmware uses INPUT_PULLUP; pressed = LOW |
| OLED VCC | ESP32 3V3 | Optional |
| OLED GND | ESP32 GND | |
| OLED SDA | GPIO21 | |
| OLED SCL | GPIO22 | |

Leave the tube open to room air during the 2-second zeroing at boot.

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
grafana/provisioning/dashboards/json/spiro-dashboard.json
firmware/spirometry_node/spirometry_node.ino
firmware/spirometry_node/secrets.h.example
simulator/simulate_spiro.py
```

## Run it: backend

1. Copy the template and set your own passwords:

   ```bash
   cp .env.example .env
   nano .env
   ```

2. Create the lab CA and broker certificate. Put the Docker host LAN IP in `BROKER_IP` so the ESP32 can verify the certificate:

   ```bash
   chmod +x gen-certs.sh make-passwd.sh scripts/create-grafana-user.sh simulator/simulate_spiro.py
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ```

3. Create the broker password file (device user `spiro-01` and `ingest`):

   ```bash
   ./make-passwd.sh
   ```

4. Start the stack and create the read-only Grafana database role:

   ```bash
   docker compose up -d --build
   ./scripts/create-grafana-user.sh
   docker compose restart grafana
   ```

5. Optional, without hardware:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt
   set -a; . ./.env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_spiro.py
   ```

## Run it: ESP32

1. In Arduino IDE, install the **esp32** board package and the libraries **PubSubClient**, **Adafruit SSD1306**, and **Adafruit GFX**.
2. Copy `firmware/spirometry_node/secrets.h.example` to `firmware/spirometry_node/secrets.h`. Fill in Wi-Fi, broker address, and the device password. Paste `mosquitto/certs/ca.crt` into `MQTT_CA_CERT`. `MQTT_HOST` must match a SAN on the broker certificate.
3. Select board **ESP32 Dev Module**, open `firmware/spirometry_node/spirometry_node.ino`, and upload.
4. Open the serial monitor at 115200. You should see `zero_kpa=...` after boot.

## How to verify

- `docker compose ps` shows mosquitto, timescaledb, ingest, and grafana running.
- With the simulator running:

  ```bash
  docker compose exec timescaledb psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c "SELECT time, device_id, flow_l_min, resp_bpm FROM spiro_telemetry ORDER BY time DESC LIMIT 5;"
  ```

  After about 20 seconds a maneuver row should appear in `spiro_maneuvers`.
- Grafana at `http://<docker-host>:3000` shows the dashboard **Educational Spirometry (ESP32 + MPXV7002DP)**.
- On hardware, breathe quietly through the tube: flow should swing positive on expiration and negative on inspiration, and respiration rate should settle near your breathing rate. Press the button, then perform one forced expiration. The OLED should show ARMED, then BLOW, then a PEF value, and Grafana should list the maneuver.
- A client without the password, or publishing outside its ACL, must be rejected. Port 1883 is not published.

## Security basics

- Credentials are only in `.env` and `secrets.h`, both gitignored. The repo ships `.example` templates.
- MQTT is TLS 1.2 only, password authentication is required, anonymous access is off, and ACLs limit `spiro-01` to its own topics.
- Grafana uses a read-only database role and sign-up is disabled.
- Keep the ESP32 on an isolated IoT VLAN or SSID where you can.

## Extension idea

Add ATS-style back-extrapolation for the FEV1 start time, and store the flow–volume curve of each maneuver as a JSON array so Grafana can plot the loop.

## Disclaimer

Educational only. Not a certified medical device. Do not use these PEF, FEV1, FVC, or respiration-rate numbers for clinical decisions.
