# ESP32 + ADS1115 EDA/GSR Stress Monitor → MQTT over TLS → PostgreSQL → Grafana

> **Not tested on hardware.** Syntax-checked only (Python compiles, JSON/shell validated, certificate generation verified). Bench-test before trusting it.
>
> **Educational only — not a certified medical device.** Do not use it to diagnose, monitor, or treat anyone.
>
> **Electrical safety:** the electrodes touch skin. Power the ESP32 from a **battery or battery power bank only** while electrodes are worn (never USB from a mains-powered computer or charger), keep the series resistor in place, and remove electrodes if you feel any tingling. The design limits DC through the skin to roughly 6 µA.

## Goal
Measure electrodermal activity (skin conductance level, SCL) at 8 Hz, publish 1 Hz summaries over authenticated MQTT/TLS, store them in PostgreSQL, detect skin-conductance responses (SCRs, short arousal peaks) and chart everything in Grafana.

## Parts
ESP32 DevKit (3.3 V), ADS1115 module, 470 kΩ and 10 kΩ resistors (1%), two Ag/AgCl finger electrodes (or two snap electrodes on index and middle finger), breadboard, battery power bank, Docker host.

## Wiring
| From | To |
|---|---|
| ADS1115 VDD | ESP32 3V3 |
| ADS1115 GND, ADDR | ESP32 GND |
| ADS1115 SDA / SCL | GPIO21 / GPIO22 |
| ESP32 3V3 | 10 kΩ → electrode 1 |
| electrode 2 | node N |
| node N | 470 kΩ → GND |
| node N | ADS1115 A0 |
| ESP32 3V3 | ADS1115 A1 (measures the real supply) |

## Run
1. `cp .env.example .env` and set strong passwords.
2. `./mosquitto/gen-certs.sh <docker-host-ip-or-name>` then `./mosquitto/create-users.sh` (use the same ingest password as in `.env`).
3. `docker compose up -d --build`
4. Copy `firmware/eda_node/secrets.h.example` to `secrets.h`, fill it in, paste `mosquitto/certs/ca.crt`. In Arduino IDE install ESP32 core 3.x, Adafruit ADS1X15, PubSubClient, ArduinoJson 7; flash.
5. Open http://localhost:3000 (admin / your `GRAFANA_ADMIN_PASSWORD`) → dashboard **EDA / GSR monitor**.
No hardware? `pip install paho-mqtt && cd simulator && MQTT_PASSWORD=<device password> python simulate.py`.

## Verify
- Serial monitor prints a JSON line each second and "MQTT connected".
- `docker compose logs ingest` shows "MQTT connected: Success".
- `docker compose exec postgres psql -U eda -c "select * from eda_readings order by ts desc limit 5"`.
- Press your fingers together or take a deep breath: SCL climbs and `scr_events` gets rows.
- Anonymous connect must fail: `mosquitto_pub -h HOST -p 8883 --cafile mosquitto/certs/ca.crt -t eda/x/telemetry -m 1`.

## Security
No secrets in git (only `.example` templates); TLS 1.2 + per-user passwords + topic ACLs; read-only Grafana DB role; Postgres not published; Grafana bound to localhost.

## Extension
Add a 1 Hz skin-temperature channel (MLX90614) and compute an arousal index (SCR rate × temperature drop), or high-pass SCL in SQL for tonic/phasic separation.
