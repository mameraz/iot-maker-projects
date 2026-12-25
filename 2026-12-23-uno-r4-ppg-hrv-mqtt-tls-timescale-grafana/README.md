# Optical PPG Pulse-Wave & HRV Monitor (Arduino UNO R4 WiFi + MAX30102 + SSD1306 → MQTT TLS → TimescaleDB → Grafana)

> **Educational only — not a certified medical device.** Do not use for clinical diagnosis, patient monitoring, or treatment decisions.
>
> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.

## Goal

Read a fingertip optical photoplethysmogram (PPG) on an **Arduino UNO R4 WiFi** with a **MAX30102** (IR channel at 100 Hz FIFO), detect beats, and compute a rolling 30-beat heart-rate variability window: BPM, IBI, RMSSD, SDNN, and pNN50, plus Perfusion Index. A **SSD1306 OLED** shows live HR, PI, RMSSD/SDNN, and a scrolling pulse-wave sparkline. Summaries publish every 2 s over **MQTT TLS 1.2** with per-device ACLs and a Last Will. A Python ingest worker writes TimescaleDB hypertables (plus a 1-minute continuous aggregate). Grafana is provisioned with a four-panel dashboard. A Python simulator can drive the stack without the UNO R4.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Arduino UNO R4 WiFi | 1 | Built-in Wi-Fi and `WiFiSSLClient` TLS |
| MAX30102 pulse-oximeter breakout | 1 | I2C address `0x57`; 3.3 V preferred |
| SSD1306 128×64 I2C OLED | 1 | I2C address `0x3C` |
| Breadboard and jumper wires | 1 set | Shared I2C bus |
| USB-C cable | 1 | Power and serial |
| Docker host (Linux / macOS / Raspberry Pi) | 1 | Mosquitto TLS, TimescaleDB, ingest, Grafana |
| Optional: isolated IoT Wi-Fi / VLAN | 1 | Keep the node off the main LAN |

## Wiring (shared I2C bus)

UNO R4 WiFi I2C is on **SDA** / **SCL** (A4 / A5, or the Qwiic connector). Both peripherals share 3.3 V, GND, SDA, and SCL.

| From | To | Notes |
|---|---|---|
| UNO R4 WiFi `3.3V` | MAX30102 `VIN`/`VCC` and SSD1306 `VCC` | 3.3 V rail; do not feed 5 V into a 3.3 V-only MAX30102 module |
| UNO R4 WiFi `GND` | MAX30102 `GND` and SSD1306 `GND` | Common ground |
| UNO R4 WiFi `SDA` (A4 / Qwiic) | MAX30102 `SDA` and SSD1306 `SDA` | Shared I2C data |
| UNO R4 WiFi `SCL` (A5 / Qwiic) | MAX30102 `SCL` and SSD1306 `SCL` | Shared I2C clock |
| MAX30102 | — | Address `0x57` |
| SSD1306 | — | Address `0x3C` |

Some cheap MAX30102 boards pull I2C up to 1.8 V. If the sensor is not detected, confirm the module pull-ups go to 3.3 V. Rest a fingertip gently on the MAX30102 window; pressing hard collapses the pulse wave.

## Layout

```
.env.example
.gitignore
gen-certs.sh
make-passwd.sh
docker-compose.yml
db/init.sql
mosquitto/config/{mosquitto.conf,acl}
mosquitto/certs/.gitkeep
ingest/{Dockerfile,ingest.py,requirements.txt}
grafana/provisioning/{datasources,dashboards}
firmware/ppg_hrv_node/{ppg_hrv_node.ino,arduino_secrets.h.example}
simulator/simulate_ppg.py
```

## Step-by-step run instructions

1. **Copy secrets templates** (never commit the real files):
   ```bash
   cp .env.example .env
   # Edit .env: replace every CHANGE_ME_* value with a long random string.
   ```

2. **Generate the lab CA and broker certificate**. Pass the hostname and LAN IP the UNO R4 will use (must match `MQTT_HOST` in `arduino_secrets.h` and the cert SAN):
   ```bash
   chmod +x gen-certs.sh make-passwd.sh
   ./gen-certs.sh mosquitto 192.168.1.50
   ```

3. **Create Mosquitto password hashes** from `.env`:
   ```bash
   ./make-passwd.sh
   ```

4. **Start the Docker Compose stack**:
   ```bash
   docker compose up -d --build
   ```

5. **Drive the stack without hardware** using the Python simulator (from this folder, after exporting the device credentials from `.env`):
   ```bash
   pip install 'paho-mqtt>=2.1.0,<3.0'
   set -a; source .env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_ppg.py
   ```

6. **Open Grafana**: visit `http://localhost:3000`, log in with `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` from `.env`, then open **Biomedicine Lab → PPG Pulse-Wave & HRV Monitor (Educational Only)**.

7. **Flash the Arduino UNO R4 WiFi** (Arduino IDE, board **Arduino UNO R4 WiFi**):
   - Install **Arduino UNO R4 Boards** core ≥ 1.2.0 (WiFiS3).
   - Library Manager: **PubSubClient** (Nick O'Leary), **SparkFun MAX3010x Pulse and Proximity Sensor Library**, **Adafruit GFX Library**, **Adafruit SSD1306**.
   - Copy `firmware/ppg_hrv_node/arduino_secrets.h.example` to `firmware/ppg_hrv_node/arduino_secrets.h`.
   - Fill in Wi-Fi SSID/password, broker LAN IP, MQTT device user/password, and paste the full `mosquitto/certs/ca.crt` PEM into `MQTT_CA_CERT`.
   - Upload `ppg_hrv_node.ino`. Open Serial Monitor at 115200 baud.

## Verification queries

Ingest logs should show TLS connect and inserts:

```bash
docker compose logs -f ingest
```

Latest summaries and 1-minute HRV rollup:

```bash
docker compose exec timescaledb psql -U ppg_ingest -d ppg_lab -c \
  "SELECT ts, device_id, finger, bpm, ibi_ms, rmssd_ms, sdnn_ms, pnn50_pct, perfusion_index_pct, beats_in_window, rssi_dbm
   FROM ppg_summary ORDER BY ts DESC LIMIT 10;"

docker compose exec timescaledb psql -U ppg_ingest -d ppg_lab -c \
  "SELECT bucket, device_id, avg_bpm, avg_rmssd_ms, avg_sdnn_ms, avg_pnn50_pct, avg_pi_pct, sample_count
   FROM ppg_hrv_1m ORDER BY bucket DESC LIMIT 10;"

docker compose exec timescaledb psql -U ppg_ingest -d ppg_lab -c \
  "SELECT ts, device_id, status FROM device_status ORDER BY ts DESC LIMIT 10;"
```

On the bench: place a finger on the MAX30102. The OLED should switch from the placement prompt to HR / PI / HRV plus a sparkline. Lift the finger and `finger` should go false in the next MQTT summary. Stop the simulator with Ctrl+C; the Last Will should insert `offline` into `device_status`.

Anonymous MQTT must fail:

```bash
mosquitto_pub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt \
  -t biomed/ppg/uno-r4-01/summary -m '{}'
```

## Security notes

- Only `.env.example` and `arduino_secrets.h.example` are tracked. Real `.env`, `arduino_secrets.h`, `mosquitto/certs/*` (except `.gitkeep`), and `mosquitto/config/passwd` are gitignored.
- Mosquitto listens on **8883 only**, TLS 1.2, anonymous access disabled, password file plus ACLs.
- Device user `ppg-uno-r4-01` may **write** only `biomed/ppg/uno-r4-01/summary` and `.../status`. Ingest user `ppg-ingest` may **read** `biomed/ppg/+/summary` and `.../status`.
- Ingest takes `device_id` from the ACL-enforced topic, not from the JSON payload.
- Keep `ca.key` and `server.key` on the Docker host (`chmod 600`). Copy only `ca.crt` onto the UNO R4 secrets file.
- Grafana and TimescaleDB passwords come from `.env`. Bind this stack to a lab network; do not expose 8883 or 3000 to the public internet.
- Educational PPG/HRV numbers are for learning signal processing and IoT pipelines. They are not clinical measurements.

## Extension idea

Use both MAX30102 LEDs (Red + IR) to explore a dual-wavelength **R-ratio** (AC/DC red over AC/DC IR) and look for the **dicrotic notch** on the IR pulse wave. With a second optical site (or a simultaneous ECG lead), you can also sketch a crude **pulse-wave velocity** estimate from the time delay between proximal and distal waveforms — still educational only, not a diagnostic measurement.
