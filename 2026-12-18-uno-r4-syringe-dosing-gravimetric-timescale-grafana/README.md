# Arduino UNO R4 WiFi Benchtop Syringe Dosing Prototype with Gravimetric Feedback → MQTT over TLS → TimescaleDB → Grafana

> **Educational & benchtop laboratory fluid-handling prototype only — NOT a certified medical device.** Never use this project for human or animal infusion, medication delivery, or clinical care.
>
> **Not tested on hardware.** All firmware, SQL, Docker Compose, and Grafana assets were written and statically validated, not yet run on physical hardware.

## Goal

Build a closed-loop benchtop syringe-pump / peristaltic dosing prototype on the **Arduino UNO R4 WiFi** that dispenses a target rate (`mL/h`) and target volume (`mL`) while continuously cross-checking delivered volume against an **HX711 load-cell scale** (gravimetric verification). On-device fail-safe interlocks halt the stepper driver immediately on occlusion (under-delivery > 15%), over-delivery/free-flow (> 15%), hardware endstop trigger, emergency-stop press, or hourly volume cap. Telemetry and immutable fault events stream over **MQTT TLS 1.2+ with per-device ACLs** into **TimescaleDB (PostgreSQL)** and a provisioned **Grafana** dashboard with alert rules. Includes a Python simulator so you can verify the entire stack without wiring hardware.

## Parts List

| Component | Quantity | Notes |
|---|---:|---|
| Arduino UNO R4 WiFi | 1 | Built-in Wi-Fi + TLS (`WiFiSSLClient`) |
| SSD1306 128×64 I2C OLED Display (`0x3C`) | 1 | Live state, flow rate, commanded vs gravimetric mL |
| A4988 or TMC2209 Stepper Driver + NEMA 17 Stepper | 1 | Drives syringe leadscrew or peristaltic head |
| 12 V DC Power Supply + 100 µF Electrolytic Capacitor | 1 | Separate motor power rail (`VMOT`) |
| HX711 Load-Cell Amplifier + 1 kg Bar Load Cell | 1 | Gravimetric collection-beaker scale |
| Micro Limit Switch (Normally Closed, NC) | 1 | Plunger endstop (open wire = safe fault) |
| Emergency-Stop Pushbutton (Normally Closed, NC) | 1 | Immediate hardware halt (open wire = safe fault) |
| Piezo Buzzer or Fault LED + 220 Ω Resistor | 1 | Local audible/visual fault indicator |
| Docker Host (Linux / macOS / Raspberry Pi) | 1 | Runs Mosquitto TLS, TimescaleDB, Ingest, Grafana |

## Wiring Table (Arduino UNO R4 WiFi)

| Peripheral | Pin | UNO R4 WiFi Pin | Notes |
|---|---|---|---|
| SSD1306 OLED | `SDA` / `SCL` | `A4` / `A5` (or Qwiic) | I2C address `0x3C`, 3.3 V / 5 V |
| A4988 / TMC2209 | `STEP` | `D2` | Non-blocking step pulse |
| A4988 / TMC2209 | `DIR` | `D3` | Forward dosing direction |
| A4988 / TMC2209 | `EN` | `D4` | Active LOW; `HIGH` disables driver on fault |
| A4988 / TMC2209 | `VMOT` / `GND` | External 12 V / Common GND | Add 100 µF capacitor across `VMOT`–`GND` |
| HX711 Amplifier | `DOUT` / `SCK` | `D5` / `D6` | 5 V logic, calibrate with known mass |
| Plunger Endstop | `NC` / `COM` | `D7` / `GND` | `INPUT_PULLUP`: `HIGH` = triggered or broken wire |
| E-Stop Button | `NC` / `COM` | `D8` / `GND` | `INPUT_PULLUP`: `HIGH` = pressed or broken wire |
| Fault Alarm | `+` / `-` | `D9` / `GND` | Active HIGH on any safety fault |

## Security Basics

- **No hard-coded secrets**: Only `.env.example` and `arduino_secrets.h.example` are tracked. Real credentials and PKI keys are git-ignored.
- **MQTT over TLS 1.2+**: Mosquitto listens only on port `8883` with a locally generated CA and broker certificate containing your host's IP SAN.
- **Least-privilege per-device ACLs**: `pump01` can only publish to `dosing/pump01/{telemetry,status,fault}` and subscribe to `dosing/pump01/config`. The `ingest` worker is read-only on `dosing/#`.
- **Firmware safety clamping**: Even if a remote MQTT message requests an extreme flow rate or volume, the UNO R4 firmware clamps inputs to hard-coded ceilings (`60 mL/h`, `50 mL/run`, `100 mL/h` rolling cap).

## Step-by-Step Run Instructions

1. **Generate secrets, local CA, broker TLS certs, and Mosquitto passwords**:
   ```bash
   chmod +x setup.sh
   ./setup.sh
   # Edit .env if you want to set BROKER_IP to your LAN IP
   ```
2. **Start the Docker Compose stack**:
   ```bash
   docker compose up -d --build
   ```
3. **Verify without hardware using the Python simulator**:
   ```bash
   pip install paho-mqtt
   python3 simulator/simulate_pump.py
   ```
4. **Open Grafana**: Visit `http://localhost:3000`, log in with `GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD` from `.env`, and open **Biomedicine Lab → Benchtop Syringe Dosing & Gravimetric Verification**.
5. **Flash the Arduino UNO R4 WiFi** (when wiring real hardware):
   - Copy `firmware/uno_r4_syringe_dosing/arduino_secrets.h.example` to `arduino_secrets.h`.
   - Paste `mosquitto/certs/ca.crt`, Wi-Fi credentials, `BROKER_IP`, and `MQTT_DEVICE_USER` / `MQTT_DEVICE_PASS`.
   - Install `PubSubClient`, `ArduinoJson`, `Adafruit SSD1306`, `Adafruit GFX`, and `HX711` in Arduino IDE and upload.

## How to Verify It Works

- Check ingest logs: `docker compose logs -f ingest` — you should see `Connected to MQTT broker mosquitto:8883 over TLS`.
- Query TimescaleDB directly:
  ```bash
  docker compose exec timescaledb psql -U "$(grep POSTGRES_USER .env | cut -d= -f2)" -d dosing \
    -c "SELECT time, device_id, state, target_rate_ml_h, actual_rate_ml_h, grav_error_pct FROM dosing_telemetry ORDER BY time DESC LIMIT 5;"
  ```
- Watch the simulator hit tick 26: it triggers `FAULT_OCCLUSION`, which appears in Grafana's **Safety & Fault Audit Log** table and fires the **Benchtop Pump Fault Triggered** alert rule.

## Extension Idea

Add an **in-line optical bubble / air-in-line sensor** (IR LED + phototransistor across clear silicone tubing on `A0`) and a **signed JSON recipe verifier** (HMAC-SHA256 using a pre-shared key on the UNO R4) so dosing recipes published to `dosing/pump01/config` are cryptographically authenticated end-to-end even if the MQTT broker is compromised.
