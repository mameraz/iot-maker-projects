# ESP32 + SCD41 CO₂ ventilation monitor → MQTT over TLS → Telegraf → InfluxDB 2 → Grafana with provisioned alerts (Docker Compose)

> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware or in Docker.

**Goal:** An ESP32 reads true NDIR CO₂ (plus temperature and humidity) from a Sensirion SCD41 every 5 s and shows air quality on three LEDs (green < 800 ppm, yellow 800–1199, red ≥ 1200). Every 30 s it publishes JSON over **MQTT on TLS** (port 8883, per-device username/password, pinned private CA, Last Will "offline"). **Telegraf** subscribes over TLS and writes into **InfluxDB 2**. **Grafana** comes up fully provisioned: Flux data source, dashboard, two **alert rules** ("CO₂ above 1200 ppm for 5 min" and "node silent for 10 min") and a **Telegram** contact point, all as code. Compared with the Dec 2 stack, this adds TLS everywhere on MQTT, broker ACLs, LWT, and Grafana alerting provisioned from files.

## Parts
- ESP32 DevKit (ESP32-WROOM-32), arduino-esp32 core 3.x
- Sensirion SCD41 breakout (I²C 0x62; e.g. Adafruit 5190 or a Grove/Sensirion board)
- 3 LEDs (green, yellow, red) + 3 × 220 Ω resistors
- Breadboard, jumpers, USB cable
- A Docker host on the same LAN (Linux PC or Raspberry Pi 4/5) with Docker Compose v2 and `openssl`
- Optional: a Telegram bot (from @BotFather) and your chat ID for phone alerts

## Wiring

| From | Pin | ESP32 |
|---|---|---|
| SCD41 | VIN / GND | 3V3 / GND |
| SCD41 | SDA / SCL | GPIO21 / GPIO22 |
| Green LED | anode → 220 Ω | GPIO25 (cathode → GND) |
| Yellow LED | anode → 220 Ω | GPIO26 (cathode → GND) |
| Red LED | anode → 220 Ω | GPIO27 (cathode → GND) |

Keep the SCD41 away from the ESP32's warm regulator and out of direct breath for normal readings.

## Layout
```
.
├── .env.example                 # copy to .env (gitignored)
├── docker-compose.yml
├── gen-certs.sh
├── mosquitto/config/{mosquitto.conf, acl}      # passwd is created locally and gitignored
├── telegraf/telegraf.conf
├── grafana/provisioning/{datasources/influxdb.yml, dashboards/provider.yml, alerting/rules.yml, alerting/contact-points.yml}
├── grafana/dashboards/esp32-air.json
└── firmware/esp32_co2_node/{esp32_co2_node.ino, secrets.h.example}
```

## Files
- [`docker-compose.yml`](docker-compose.yml) — Mosquitto (TLS only), InfluxDB 2 (localhost-only port), Telegraf, Grafana
- [`gen-certs.sh`](gen-certs.sh) — private CA and server cert (SAN: `mosquitto` + your host IP)
- [`mosquitto/config/mosquitto.conf`](mosquitto/config/mosquitto.conf), [`mosquitto/config/acl`](mosquitto/config/acl)
- [`telegraf/telegraf.conf`](telegraf/telegraf.conf)
- [`grafana/provisioning/…`](grafana/provisioning/) and [`grafana/dashboards/esp32-air.json`](grafana/dashboards/esp32-air.json)
- [`firmware/esp32_co2_node/esp32_co2_node.ino`](firmware/esp32_co2_node/esp32_co2_node.ino) — Library Manager: **PubSubClient** (Nick O'Leary) and **Sensirion I2C SCD4x** (1.x API)
- Copy [`firmware/esp32_co2_node/secrets.h.example`](firmware/esp32_co2_node/secrets.h.example) to `secrets.h` and fill it in. Do not commit `secrets.h`.

## Run it
1. **Secrets:** `cp .env.example .env`, then replace every `change-me` with `openssl rand -hex 32` output. Leave the Telegram placeholders if you don't want phone alerts.
2. **Certificates:** `chmod +x gen-certs.sh && ./gen-certs.sh 192.168.1.50` (your Docker host's IP).
3. **Broker users:**
   ```bash
   set -a; . ./.env; set +a
   DEVICE_PW=$(openssl rand -hex 16); echo "Device password for secrets.h: $DEVICE_PW"
   docker run --rm -v "$PWD/mosquitto/config:/w" eclipse-mosquitto:2.0.20 mosquitto_passwd -c -b /w/passwd "$MQTT_USER" "$MQTT_PASS"
   docker run --rm -v "$PWD/mosquitto/config:/w" eclipse-mosquitto:2.0.20 mosquitto_passwd -b /w/passwd esp32-air-01 "$DEVICE_PW"
   sudo chown 1883:1883 certs/server.key mosquitto/config/passwd   # mosquitto runs as uid 1883
   sudo chmod 600 mosquitto/config/passwd
   ```
   Keep `MQTT_USER=telegraf`; the ACL grants read access to that user name.
4. **Start the stack:** `docker compose up -d` then `docker compose ps`.
5. **Firmware:** in Arduino IDE 2 install the ESP32 boards package (3.x) and the two libraries, copy `secrets.h.example` → `secrets.h`, paste the full text of `certs/ca.crt` and the device password, select **ESP32 Dev Module**, upload, and open Serial Monitor at 115200.

## Verify
- Serial shows `MQTT TLS... connected` and a `sent {"device":"esp32-air-01","co2":...}` line every 30 s; the LEDs track CO₂.
- `docker compose logs mosquitto` shows the device and `telegraf-air` connecting; `docker compose logs telegraf` has no TLS or auth errors.
- **Broker security checks** (from a PC with `mosquitto-clients`):
  - Succeeds: `mosquitto_pub --cafile certs/ca.crt -h 192.168.1.50 -p 8883 -u esp32-air-01 -P "$DEVICE_PW" -t air/esp32-air-01/state -m '{"device":"esp32-air-01","co2":1500,"temp_c":22,"rh":40,"rssi":-50}'`
  - Refused: the same without `-u/-P`. Fails verification: the same without `--cafile`. Dropped by the ACL: publishing to `air/other/state`.
- **Data:** `docker compose exec influxdb influx query --org lab --token "$INFLUX_TOKEN" 'from(bucket:"iot") |> range(start:-10m) |> filter(fn:(r)=>r._measurement=="air") |> last()'`
- **Grafana:** open `http://<host>:3000`, log in with the `.env` admin, open **IoT → ESP32 CO2 air quality**. Under **Alerting → Alert rules**, both rules sit in **IoT Alerts**.
- **Alert test:** breathe gently near the sensor (or send the 1500 ppm test message above repeatedly). The red LED lights, the rule goes Pending, then Firing after 5 min, and Telegram gets the message. Unplug the ESP32 for 10 min to fire the "node silent" rule.

## Security notes
- No plain MQTT listener: 8883 with TLS 1.2+, no anonymous access, per-user ACLs, and devices can only write under their own topic prefix.
- All credentials come from `.env` / `secrets.h` (both gitignored); only `.example` templates are committed. Keep `certs/ca.key` offline.
- InfluxDB is bound to 127.0.0.1. Put Grafana behind HTTPS (reverse proxy) before exposing it beyond the lab VLAN.

## Extension idea
Add a command topic `air/esp32-air-01/cmd` (ACL: device read) to trigger SCD41 forced recalibration (`performForcedRecalibration(420, correction)` after 3 min outdoors) or toggle automatic self-calibration, and log every recalibration as an annotation in Grafana.
