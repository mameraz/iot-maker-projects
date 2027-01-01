# ESP32 educational IV drip-rate monitor

**Not tested on hardware.** The firmware, Docker Compose stack, ingest service, and Grafana dashboard were written as a copy-and-paste starting point and have not been run on an ESP32 or in Docker.

**Educational only. Not a certified medical device.** Do not use this project to control, verify, or alarm a real infusion, and do not use it to diagnose or monitor anyone. The IR sensor is clipped on the outside of a drip chamber and does not touch a person, but keep the electronics out of the fluid path, keep liquids off the board, and power the bench from USB or a battery rather than a supply that is also connected to a patient.

## Goal

Count drops falling through an IV drip chamber with an IR slot sensor on an ESP32, estimate drops per minute and mL/h, show the result on an SSD1306 OLED, sound a local buzzer when flow stops or leaves a configured band, and log the trace over MQTT TLS into TimescaleDB for a Grafana dashboard.

Default assumptions, all constants in the sketch:

- Macro drip set: 20 drops/mL. Change `DROPS_PER_ML` to 60 for a micro drip set.
- Expected band: 10 to 40 drops/min.
- No-flow alarm: no accepted drop for 15 seconds after the first drop.
- Short press on the button acknowledges and silences the current alarm. Hold the button for 2 seconds to reset the counters.

## Parts

| Qty | Part |
|---|---|
| 1 | ESP32 DevKit (ESP32-WROOM-32) |
| 1 | IR slot / photo-interrupter module with digital output (LM393 comparator), wide enough to clip around a drip chamber |
| 1 | SSD1306 128x64 I2C OLED, address 0x3C |
| 1 | Active buzzer |
| 1 | Momentary push button |
| 1 | IV drip chamber or a clear tube used only as a bench stand-in, plus a way to drip water for the demo |
| — | Jumper wires, USB cable, breadboard |

Libraries (Arduino Library Manager): PubSubClient, Adafruit SSD1306, Adafruit GFX Library. Board package: esp32 by Espressif.

## Wiring

| From | To | Notes |
|---|---|---|
| IR sensor VCC | ESP32 3V3 | Use 3.3 V so the digital output stays at ESP32 logic levels |
| IR sensor GND | ESP32 GND | Common ground |
| IR sensor DO | ESP32 GPIO 27 | `DROP_ACTIVE_LOW = true` if DO goes LOW while a drop blocks the beam. Flip the constant if your module is inverted |
| OLED VCC | ESP32 3V3 | |
| OLED GND | ESP32 GND | |
| OLED SDA | ESP32 GPIO 21 | |
| OLED SCL | ESP32 GPIO 22 | |
| Buzzer + | ESP32 GPIO 26 | Active buzzer. If the buzzer draws more than a GPIO should, drive it through a transistor |
| Buzzer − | ESP32 GND | |
| Button | ESP32 GPIO 32 and GND | Internal pull-up; pressed = LOW |
| On-board LED | GPIO 2 | Mirrors the buzzer on many DevKit boards |

Clip the sensor so the beam crosses the chamber where drops fall, and keep the chamber vertical. Ambient IR and a wet chamber wall can cause missed or extra pulses; the 40 ms debounce rejects edges that arrive too close together.

## Repository layout

```
2026-12-31-esp32-iv-drip-rate-mqtt-tls-timescale-grafana/
├── .env.example
├── .gitignore
├── README.md
├── db/init.sql
├── docker-compose.yml
├── gen-certs.sh
├── make-passwd.sh
├── firmware/drip_node/drip_node.ino
├── firmware/drip_node/secrets.h.example
├── grafana/provisioning/...
├── ingest/
├── mosquitto/
├── scripts/create-grafana-user.sh
└── simulator/simulate_drip.py
```

## Run the stack

1. Copy the environment template and edit the placeholders:

   ```bash
   cp .env.example .env
   ```

2. Create the lab CA and broker certificate. Put the Docker host LAN IP in `BROKER_IP` so the ESP32 can verify the certificate:

   ```bash
   chmod +x gen-certs.sh make-passwd.sh scripts/create-grafana-user.sh
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ./make-passwd.sh
   ```

3. Start TimescaleDB, create the read-only Grafana role, then start everything:

   ```bash
   docker compose up -d timescaledb
   ./scripts/create-grafana-user.sh
   docker compose up -d --build
   ```

## Flash the ESP32

1. Copy `firmware/drip_node/secrets.h.example` to `firmware/drip_node/secrets.h`.
2. Fill in Wi-Fi, broker address, and the device password from `.env`. `MQTT_USER` and `DEVICE_ID` must both be `drip-01`, matching the ACL.
3. Paste `mosquitto/certs/ca.crt` into the certificate placeholder.
4. In Arduino IDE select an ESP32 Dev Module, install the libraries listed above, and upload `firmware/drip_node/drip_node.ino`.
5. Open Serial Monitor at 115200.

## Try it without the sensor

From this folder, with the stack running:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install paho-mqtt==2.1.0
set -a; source ./.env; set +a
MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_drip.py
```

The simulator publishes as `drip-01`: about 20 drops/min, then slow, then no flow, then fast, repeating.

## Verify

- Serial Monitor prints `MQTT connected`.
- The OLED shows state, drops/min, mL/h, and the drop count. Dripping water through the chamber should increase the count.
- Stopping the drip for 15 seconds after flow has started should show `no_flow` and pulse the buzzer. A short button press silences it and marks the alarm acknowledged. A 2 second hold resets the count.
- Watch MQTT:

  ```bash
  set -a; source ./.env; set +a
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt \
    -u "$MQTT_INGEST_USER" -P "$MQTT_INGEST_PASS" -t 'telemed/drip/#' -v
  ```

- Check TimescaleDB:

  ```bash
  docker compose exec timescaledb psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
    "SELECT time, device_id, drops_per_min, ml_per_h, total_drops, state, alarm FROM drip_telemetry ORDER BY time DESC LIMIT 5;"
  docker compose exec timescaledb psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
    "SELECT time, device_id, event, detail FROM drip_events ORDER BY time DESC LIMIT 5;"
  ```

- Open Grafana at `http://<docker-host>:3000`, sign in with the admin credentials from `.env`, and open **Educational IV Drip-Rate Monitor (ESP32)**.

## Security basics

- No secrets are committed. Credentials live in `.env` and `firmware/drip_node/secrets.h`, which are gitignored. Only `.example` templates are in the repo.
- MQTT listens only on TLS 1.2 port 8883, with a private CA, certificate checks on the clients, passwords, `allow_anonymous false`, and ACLs so `drip-01` can only publish its own `telemed/drip/drip-01/...` topics.
- The ingest service takes the device identity from the topic, accepts only known states, and range-checks numeric fields.
- TimescaleDB is not published to the host. Grafana uses a read-only database role, and sign-up is disabled.
- Keep the stack on an isolated lab network.

## Extension idea

Add a second chamber sensor on another ESP32 as `drip-02`, give it its own password and ACL lines, and compare the two drip rates on the same dashboard. A retained command topic could also change the low and high drop-rate limits without reflashing, as long as the device still enforces local bounds.
