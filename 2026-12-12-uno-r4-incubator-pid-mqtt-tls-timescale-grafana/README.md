# DIY 37 °C lab incubator: Arduino UNO R4 WiFi PID + MQTT/TLS + TimescaleDB + Grafana

> **Not tested on hardware.** This project was written and reviewed in an environment without the hardware. Bench-test it before you trust it.
>
> **Educational only:** this is not a certified medical device or a validated lab incubator. Don't use it for clinical samples or anything where a temperature excursion matters.
>
> **Heater safety:** put a 60–70 °C thermal fuse in series with the heater, fuse the 12 V supply, never leave it running unattended until you've tested the fault behavior, and keep the electronics outside the warm, humid chamber.

## Goal

Hold a small insulated box (a styrofoam cooler works) at a setpoint such as 37 °C for culture or enzyme demos. The UNO R4 WiFi runs a PID loop with anti-windup and derivative-on-measurement. A DS18B20 reads the temperature and a logic-level MOSFET drives a 12 V heating pad. The OLED shows live status. Telemetry goes over **MQTT with TLS and per-device ACLs** into **TimescaleDB** (a hypertable plus a 1-minute continuous aggregate), and **Grafana** shows how well your PID tuning performs. You can change the setpoint, the PID gains, or enable/disable it remotely over MQTT. A Python **simulator** lets you test the whole stack before you wire anything.

## Parts list

| Qty | Part |
|---|---|
| 1 | Arduino UNO R4 WiFi |
| 1 | SSD1306 128×64 I2C OLED (address 0x3C) |
| 1 | DS18B20 waterproof probe + 4.7 kΩ resistor |
| 1 | IRLZ44N (or other logic-level N-MOSFET) + 220 Ω gate resistor + 10 kΩ gate pull-down |
| 1 | 12 V silicone heating pad, about 10 W (≤ 1 A) |
| 1 | 12 V 2 A power supply + inline fuse (2 A) |
| 1 | 60–70 °C thermal fuse (in series with the heater, taped to the pad) |
| 1 | 1N5819 or 1N4007 diode across the heater (optional, harmless for resistive loads) |
| 1 | Small 12 V or 5 V fan (optional, for even air inside the box) |
| 1 | Insulated box, breadboard, jumper wires |
| 1 | A Docker host (Linux PC, NAS or Raspberry Pi 4/5) on the same LAN/IoT VLAN |

## Wiring

| From | To | Notes |
|---|---|---|
| OLED VCC / GND | UNO 5V / GND | |
| OLED SDA / SCL | UNO SDA / SCL header (A4/A5) | I2C, 0x3C |
| DS18B20 red / black | 5V / GND | |
| DS18B20 yellow (data) | D2 | 4.7 kΩ from D2 to 5V |
| D3 (PWM) | 220 Ω → MOSFET gate | 10 kΩ gate → GND so the heater stays off at boot |
| MOSFET source | GND | **Common ground** with the 12 V supply |
| MOSFET drain | Heater (−) | |
| Heater (+) | Thermal fuse → inline fuse → 12 V (+) | |
| 12 V (+) | UNO VIN (optional) | The UNO R4 VIN accepts 6–24 V |

Put the DS18B20 probe in the middle of the chamber air, not touching the pad.

## Files

| Path | Purpose |
|---|---|
| `firmware/incubator_pid/incubator_pid.ino` | UNO R4 WiFi firmware (PID, safety states, OLED, MQTT/TLS) |
| `firmware/incubator_pid/arduino_secrets.h.example` | Wi-Fi, broker and CA template |
| `docker-compose.yml` | Mosquitto (TLS), TimescaleDB, ingest, optional simulator, Grafana |
| `mosquitto/config/` | Broker config and ACL (passwd is generated, gitignored) |
| `gen-certs.sh`, `make-passwd.sh`, `set-setpoint.sh` | Lab CA + broker cert, MQTT users, remote setpoint helper |
| `db/init/`, `db/queries.sql` | Hypertable, continuous aggregate, retention, least-privilege roles, tuning queries |
| `ingest/` | Python MQTT → TimescaleDB ingest with deviation and fault warnings, plus `sim.py` |
| `grafana/` | Provisioned datasource and the "Lab incubator PID" dashboard |
| `.env.example` | Every password the stack needs (copy to `.env`) |

## MQTT topics

| Topic | Direction | Payload |
|---|---|---|
| `lab/incubator/<id>/telemetry` | device → broker, every 5 s | JSON: `t, sp, out, p, i, d, kp, ki, kd, state, rssi, up` |
| `lab/incubator/<id>/status` | device → broker (retained, LWT) | `online` / `offline` |
| `lab/incubator/<id>/cmd/setpoint` | operator → device | `25.0`–`42.0` |
| `lab/incubator/<id>/cmd/tunings` | operator → device | `kp,ki,kd`, e.g. `18,0.25,40` |
| `lab/incubator/<id>/cmd/enable` | operator → device | `1`/`on`/`true`, otherwise disabled |

States: `run`, `disabled`, `overtemp` (≥ 45 °C, latched until ≤ 42 °C), `sensor_fault` (3 bad reads in a row). In every non-run state the heater is off. The heater is also forced off during the blocking Wi-Fi/TLS reconnect, which runs at most once a minute.

## Run it

1. **Secrets:** `cp .env.example .env`, then replace every value (for example `openssl rand -hex 16`).
2. **Certificates:** `./gen-certs.sh broker.lab.local 192.168.1.50` (your broker hostname and IP). Add a DNS entry for that hostname on your router or Pi-hole, so the UNO can verify the certificate by name.
3. **MQTT users:** `./make-passwd.sh` (creates `incubator01`, `ingest`, `operator` and `sim01`).
4. **Stack:** `docker compose up -d --build`
5. **Simulator first (no hardware needed):** `docker compose --profile sim up -d sim`. It runs at 20× speed, so a 3-hour Grafana window fills in about 9 minutes.
6. **Firmware:**
   - In Arduino IDE, install the board package "Arduino UNO R4 Boards" (update the UNO R4 WiFi's Wi-Fi firmware to the latest version so `WiFiSSLClient::setCACert` is available).
   - Install these libraries: **ArduinoMqttClient**, **OneWire**, **DallasTemperature**, **Adafruit SSD1306**, **Adafruit GFX**.
   - Copy `arduino_secrets.h.example` to `arduino_secrets.h`. Fill in Wi-Fi, the broker hostname, `DEVICE_MQTT_PASSWORD`, and paste `certs/ca.crt`.
   - Upload, then open Serial Monitor at 115200 baud.
7. **Bench test with the heater supply off first.** Check the OLED, then confirm `MQTT: connected over TLS` on serial. Only then switch on 12 V.
8. **Remote control:** `./set-setpoint.sh 30` (or `./set-setpoint.sh 30 sim01` for the simulator).

## Verify it works

- `docker compose ps` shows all services up. `docker compose logs ingest` shows `subscribed to lab/incubator/+/telemetry`.
- Watch the raw traffic as operator:
  ~~~bash
  set -a; . ./.env; set +a
  docker compose exec -e P="$OPERATOR_MQTT_PASSWORD" mosquitto sh -c \
    'mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt -u operator -P "$P" -t "lab/incubator/#" -v'
  ~~~
- Check the rows: `docker compose exec timescaledb psql -U postgres -d incubator -c "SELECT time, device_id, temp_c, setpoint_c, output_pct, state FROM incubator_telemetry ORDER BY time DESC LIMIT 5;"`
- Open Grafana at `http://<docker-host>:3000` (admin / `GRAFANA_ADMIN_PASSWORD`), then go to **Lab → Lab incubator PID**. Temperature should rise and settle near the setpoint, and the I term should carry the steady-state output.
- Run the tuning report: `docker compose exec -T timescaledb psql -U postgres -d incubator < db/queries.sql` (time in band, overshoot, time to settle after each setpoint change).
- **Security checks:** a connection without TLS on 1883 fails (no listener). Anonymous logins on 8883 are refused. `sim01` can't publish to `lab/incubator/incubator01/telemetry` (the ACL drops it silently).
- **Safety checks:** unplug the DS18B20 data wire. Within 3 s the state should read `sensor_fault`, the output 0 %, and ingest should log `ALERT … state=sensor_fault`. Stop Wi-Fi and the PID keeps running locally.

## Tuning tips

Start with `./set-setpoint.sh` steps of 3–5 °C and watch the "PID terms" panel. Overshoot means lowering `ki` or raising `kd`. A slow approach means raising `kp`. Push new gains without reflashing: publish `20,0.2,60` to `cmd/tunings` as operator.

## Extension idea

Add a relay auto-tuner (Åström–Hägglund): toggle the heater between 0 and 100 % around the setpoint, measure the oscillation amplitude and period, compute Ziegler–Nichols or Tyreus–Luyben gains, and publish them on `cmd/tunings`. Then compare the before and after runs in Grafana with the "time to band" query.

## Security notes

- No secrets are in the code. `.env`, `arduino_secrets.h`, `certs/` and `mosquitto/config/passwd` are gitignored, and only `.example` templates are committed.
- MQTT is TLS-only with per-user passwords and ACLs, so each device can only write its own topics. Only `operator` can send commands.
- The database uses least-privilege roles (`ingest` can only insert and select, `grafana_ro` can only read). Postgres isn't published to the host.
- Keep the stack on an isolated IoT VLAN. Grafana runs plain HTTP on 3000: put it behind a reverse proxy with TLS if you expose it beyond the lab LAN.
