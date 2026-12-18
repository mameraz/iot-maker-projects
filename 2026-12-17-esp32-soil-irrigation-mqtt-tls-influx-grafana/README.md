# ESP32 soil-moisture irrigation controller → MQTT over TLS → Telegraf → InfluxDB 2 → Grafana

> **Not tested on hardware.** The firmware, stack and dashboard were written and syntax-checked, but have not been run on a real ESP32, pump or sensor. Review and bench-test before you trust it with plants (or a carpet).

## Goal

Build a self-watering plant node that is safe by design and observable end to end:

- An **ESP32** reads a **capacitive soil-moisture sensor**, decides locally when to water, and drives a small **5 V pump** through a logic-level MOSFET.
- **Safety interlocks** run on the device even when the network is down: a reservoir **float switch** (no dry running), a **30 s cap per pulse**, a **soak time** between pulses, and a **daily pump budget** that resets at local midnight (NTP).
- Telemetry and events go over **MQTT with TLS and per-device ACLs** (plus Last Will "offline"). Calibration and thresholds are changed remotely with a **retained config message** and saved to NVS.
- **Telegraf → InfluxDB 2** stores the data, a **Flux task** downsamples it hourly into a one-year bucket, and a provisioned **Grafana** dashboard shows moisture, threshold, pump use, reservoir state and an event log.
- A **Python simulator** lets you test the whole stack before you wire anything.

## Parts

| Qty | Part | Notes |
|---|---|---|
| 1 | ESP32 DevKit (WROOM-32) | Any classic ESP32 with GPIO 25/26/27/34 |
| 1 | Capacitive soil-moisture sensor v1.2/v2.0 | 3.3 V capable; analog AOUT |
| 1 | 5 V mini submersible pump (≈100–200 mA) + silicone tube | |
| 1 | Logic-level N-MOSFET (IRLZ44N, AO3400 or similar) | Or a 3.3 V-triggerable relay module |
| 1 | Schottky diode 1N5819 (or 1N4007) | Flyback across the pump |
| 1 each | 220 Ω and 100 kΩ resistors | Gate resistor and gate pull-down (pump stays off during boot) |
| 1 | Float switch (normally open, closes when water present) | Reservoir interlock |
| 1 | 5 V 1 A supply for the pump | Common GND with the ESP32 |
| 1 | Docker host (Pi 4/5, NUC or laptop) | Runs Mosquitto, Telegraf, InfluxDB, Grafana |

## Wiring

| From | To | Notes |
|---|---|---|
| Soil sensor VCC | ESP32 GPIO25 | Powered only while sampling (≈5 mA) |
| Soil sensor GND | ESP32 GND | |
| Soil sensor AOUT | ESP32 GPIO34 | ADC1 (ADC2 can't be used with Wi-Fi) |
| Float switch leg 1 | ESP32 GPIO27 | Internal pull-up; closed = LOW = water present |
| Float switch leg 2 | GND | |
| ESP32 GPIO26 | MOSFET gate via 220 Ω | |
| MOSFET gate | GND via 100 kΩ | Keeps the pump off at boot/reset |
| MOSFET source | GND (common) | |
| MOSFET drain | Pump − | |
| Pump + | +5 V pump supply | |
| 1N5819 | Across the pump: cathode (stripe) to +5 V, anode to drain | Flyback protection |
| Pump supply GND | ESP32 GND | Common ground is required |

Keep the electronics above the reservoir and away from splashes; a drip loop on cables helps.

## Files

| Path | What it is |
|---|---|
| `firmware/esp32_irrigation/esp32_irrigation.ino` | ESP32 firmware |
| `firmware/esp32_irrigation/secrets.h.example` | Wi-Fi/MQTT/CA template → copy to `secrets.h` (git-ignored) |
| `.env.example` | Stack credentials template → copy to `.env` (git-ignored) |
| `setup.sh` | Creates the lab CA + broker cert (SANs: mosquitto, localhost, BROKER_IP) and the Mosquitto password file |
| `docker-compose.yml` | Mosquitto 2.0.20 (TLS only), InfluxDB 2.7, Telegraf 1.32, Grafana 11.3 |
| `mosquitto/config/` | Broker config and ACL |
| `telegraf/telegraf.conf` | Two MQTT consumers (telemetry, events) → InfluxDB |
| `influx/garden-hourly.flux` | Hourly downsampling task |
| `grafana/` | Provisioned datasource and dashboard |
| `ops.sh` | Send water/stop/config commands or watch topics as the `ops` user |
| `simulator/sim_node.py` | Fake node for testing without hardware |

## MQTT topics (device `plant01`)

| Topic | Direction | Payload |
|---|---|---|
| `garden/plant01/telemetry` | device → | `{"raw":2100,"sensor_ok":1,"moisture":48.5,"low":35,"tank_ok":1,"pump":0,"pump_s_today":10.0,"auto":1,"rssi":-61,"uptime_s":3600}` |
| `garden/plant01/event` | device → | `{"event":"water_start","reason":"auto","seconds":5}` (also `water_stop`, `blocked`, `config_applied`) |
| `garden/plant01/status` | device →, retained | `online` / `offline` (LWT) |
| `garden/plant01/cmd` | → device | `{"cmd":"water","seconds":8}` or `{"cmd":"stop"}` |
| `garden/plant01/config` | → device, retained | `{"dry":2900,"wet":1250,"low":35,"pulse_s":5,"soak_s":600,"max_daily_s":120,"auto":true}` (any subset) |

## Run it

1. **Server stack**
   ```bash
   cp .env.example .env && chmod 600 .env   # fill in real values; BROKER_IP = Docker host LAN IP
   ./setup.sh                                # prints the CA certificate at the end
   docker compose up -d
   docker compose exec influxdb influx bucket create -n garden_1h -r 365d
   docker compose exec influxdb influx task create -f /influx-tasks/garden-hourly.flux
   ```
2. **Test without hardware**
   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install -r simulator/requirements.txt
   export MQTT_PASSWORD='<MQTT_DEVICE_PASSWORD from .env>'
   python3 simulator/sim_node.py --host localhost --user plant01 --interval 5
   ```
   Stop the simulator (Ctrl-C) before flashing a real node with the same username.
3. **Firmware**
   - Arduino IDE 2.x → Boards Manager: *esp32 by Espressif* 3.x → board *ESP32 Dev Module*.
   - Library Manager: *PubSubClient* (Nick O'Leary) and *ArduinoJson* 7.x.
   - Copy `secrets.h.example` to `secrets.h`, fill in Wi-Fi, `SECRET_MQTT_HOST` = BROKER_IP, the device password and the CA PEM from `setup.sh`.
   - Upload, open Serial Monitor at 115200.
4. **Calibrate**: note `raw` with the probe in dry air and in a glass of water (up to the line), then send them:
   ```bash
   ./ops.sh config '{"dry":2950,"wet":1280,"low":35,"pulse_s":5,"soak_s":600,"max_daily_s":120,"auto":true}'
   ```
5. Open Grafana at `http://<docker-host>:3000` → folder *Garden* → *ESP32 soil irrigation*.

## Verify it works

- `docker compose logs mosquitto` shows `New client connected ... u'plant01'` (and `telegraf`), with no plain 1883 listener.
- `./ops.sh watch` prints `garden/plant01/status online` and telemetry every 30 s (5 s for the simulator).
- `./ops.sh water 3` → `water_start` then about 3 s later `water_stop` with `reason":"done"`; the pump LED (GPIO2) lights for the same time.
- Lift the float switch (or open it) and send `./ops.sh water 3` → `blocked / tank_empty`. Pull it mid-pulse → `water_stop / tank_empty`.
- Set `{"max_daily_s":4}`, water twice → the second run is trimmed or `blocked / daily_cap`.
- Negative test: `mosquitto_pub` as `plant01` to `garden/otherplant/cmd` is denied by the ACL (the broker logs it; nothing arrives).
- Grafana: the moisture line drops slowly and jumps after each pulse; the event table lists the pulses. After an hour, `from(bucket:"garden_1h")` in the InfluxDB Data Explorer (via `http://localhost:8086` on the host) returns `soil_1h` rows.

## Security basics

- No secrets in code: `secrets.h` and `.env` are git-ignored; only `.example` templates are committed.
- MQTT is TLS-only (TLS 1.2+), anonymous access is off, and the ACL keeps each device inside `garden/<its-username>/#`; Telegraf is read-only.
- InfluxDB is bound to 127.0.0.1; Grafana sign-up is disabled. Put the node on an IoT VLAN/SSID.
- `ops.sh` passes the ops password on the container command line; that's fine for a single-user lab host, but use a client cert or a password file on shared machines.

## Extension idea

Add **evapotranspiration-aware watering**: pull tomorrow's forecast (temperature, humidity, rain probability) in Node-RED or a small Python service, and publish a retained `config` that raises `low` on hot dry days and sets `"auto":false` when rain is likely. Then add a Grafana alert on `tank_ok == 0` or on `status` going `offline` for more than 10 minutes.
