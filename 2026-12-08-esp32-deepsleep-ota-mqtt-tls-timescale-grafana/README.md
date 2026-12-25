# Today's project: Battery-friendly ESP32 sensor node with deep sleep, MQTT over TLS, HTTPS OTA updates, and TimescaleDB plus Grafana


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

I haven't tested this on real hardware.

**Goal:** An ESP32 wakes every 5 minutes and reads temperature, humidity and pressure from a BME280. It publishes the reading over MQTT on TLS port 8883, with a username, password and per-device ACL, then goes back to deep sleep. About once an hour it checks an HTTPS manifest and updates itself when there's newer firmware. On the server, a small Python bridge writes each message to a **TimescaleDB** hypertable. That table has a continuous aggregate and a 90-day retention policy. A **Grafana** dashboard is provisioned automatically. Everything runs with one `docker compose up`.

## Parts
- ESP32 DevKit V1 (ESP32-WROOM-32, 4 MB flash)
- BME280 breakout. Many cheap "BME/BMP280" boards are really a BMP280, which has no humidity sensor.
- Breadboard and jumper wires
- Optional battery measurement: 2 × 100 kΩ resistors and a 1S LiPo
- A Linux host or Raspberry Pi 4/5 with Docker and the Compose plugin

## Wiring

| BME280 | ESP32 |
|---|---|
| VIN | 3V3 |
| GND | GND |
| SDA | GPIO21 |
| SCL | GPIO22 |

| Optional battery divider | Connection |
|---|---|
| Battery + → 100 kΩ → **GPIO34** | Divider top |
| GPIO34 → 100 kΩ → GND | Divider bottom (set `HAS_VBAT_DIVIDER 1`) |

On a DevKit, the USB-UART chip and the voltage regulator still draw several mA during deep sleep. For real battery life, use a low-quiescent board such as a FireBeetle or TinyPICO. A DevKit is fine on the bench.

## Project layout
```
esp32-tsdb/
├── .env.example
├── .gitignore
├── docker-compose.yml
├── gen-certs.sh
├── mosquitto/config/{mosquitto.conf, acl}      # passwd is created in step 4
├── db/initdb/10-schema.sh
├── db/sql/schema.sql
├── bridge/{Dockerfile, bridge.py}
├── grafana/provisioning/datasources/tsdb.yml
├── grafana/provisioning/dashboards/provider.yml
├── grafana/dashboards/esp32-env.json
├── nginx/ota.conf
├── ota/manifest.json
└── firmware/esp32_env_node/{esp32_env_node.ino, secrets.h.example}
```

## Secrets and certificates

`.gitignore`
See [`.gitignore`](.gitignore).

`.env.example` (copy it to `.env` and fill each value with `openssl rand -hex 24`)
Copy [`.env.example`](.env.example) to `.env` and fill in your values. Do not commit `.env`.

`gen-certs.sh` creates a private lab CA and one server certificate for both Mosquitto and the OTA server.
See [`gen-certs.sh`](gen-certs.sh).

## docker-compose.yml
See [`docker-compose.yml`](docker-compose.yml).

## Mosquitto

`mosquitto/config/mosquitto.conf`
See [`mosquitto/config/mosquitto.conf`](mosquitto/config/mosquitto.conf).

`mosquitto/config/acl`
See [`mosquitto/config/acl`](mosquitto/config/acl).

## TimescaleDB

`db/initdb/10-schema.sh` passes passwords from the environment, so none are written in the SQL.
See [`db/initdb/10-schema.sh`](db/initdb/10-schema.sh).

`db/sql/schema.sql`
See [`db/sql/schema.sql`](db/sql/schema.sql).

## MQTT → TimescaleDB bridge

`bridge/Dockerfile`
See [`bridge/Dockerfile`](bridge/Dockerfile).

`bridge/bridge.py`
See [`bridge/bridge.py`](bridge/bridge.py).

## Grafana provisioning

`grafana/provisioning/datasources/tsdb.yml`
See [`grafana/provisioning/datasources/tsdb.yml`](grafana/provisioning/datasources/tsdb.yml).

`grafana/provisioning/dashboards/provider.yml`
See [`grafana/provisioning/dashboards/provider.yml`](grafana/provisioning/dashboards/provider.yml).

`grafana/dashboards/esp32-env.json`
See [`grafana/dashboards/esp32-env.json`](grafana/dashboards/esp32-env.json).

## OTA server (nginx over TLS)

`nginx/ota.conf`
See [`nginx/ota.conf`](nginx/ota.conf).

`ota/manifest.json` (starts at v1, so devices on v1 don't update)
See [`ota/manifest.json`](ota/manifest.json).

## ESP32 firmware (Arduino IDE, esp32 core 3.x)

Libraries: **PubSubClient** (Nick O'Leary), **ArduinoJson** 7.x, **Adafruit BME280** and **Adafruit Unified Sensor**. Board: *ESP32 Dev Module*. Partition scheme: *Default 4MB with spiffs*, which has two OTA slots.

`firmware/esp32_env_node/secrets.h.example` (copy it to `secrets.h`, which is gitignored)
Copy [`firmware/esp32_env_node/secrets.h.example`](firmware/esp32_env_node/secrets.h.example) to `firmware/esp32_env_node/secrets.h` and fill in your values. Do not commit `firmware/esp32_env_node/secrets.h`.

`firmware/esp32_env_node/esp32_env_node.ino`
See [`firmware/esp32_env_node/esp32_env_node.ino`](firmware/esp32_env_node/esp32_env_node.ino).

## Run it

1. **Create the folders and files** above. Then run `chmod +x gen-certs.sh db/initdb/10-schema.sh`.
2. **DNS:** give the Docker host a name such as `iot-hub.lan` that the ESP32 can resolve. A static DHCP lease plus a local DNS entry on your router works. Generate the certificates with that name and the host's IP:
   `./gen-certs.sh iot-hub.lan 192.168.1.50`
3. **Secrets:** `cp .env.example .env`, then fill each value with `openssl rand -hex 24`.
4. **MQTT users.** Each command prompts for a password, so nothing lands in your shell history. Use `BRIDGE_MQTT_PASSWORD` from `.env` for `bridge`.
   ```bash
   docker run --rm -it -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 \
     mosquitto_passwd -c /mosquitto/config/passwd node-livingroom
   docker run --rm -it -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 \
     mosquitto_passwd /mosquitto/config/passwd bridge
   sudo chown 1883:1883 mosquitto/config/passwd mosquitto/config/acl certs/server.key
   sudo chmod 600 mosquitto/config/passwd certs/server.key
   ```
   (uid 1883 is the `mosquitto` user inside the container. nginx's master process runs as root and can still read the key.)
5. **Start the stack:** `docker compose up -d --build`, then `docker compose ps`.
6. **Flash the ESP32:** copy `secrets.h.example` to `secrets.h`, paste `certs/ca.crt` into it, and set `SLEEP_SECONDS` to 30 for testing. Upload, then open the Serial Monitor at 115200. The USB port drops during each sleep, so reopen the monitor or press EN to see a fresh boot.
7. **Grafana:** open `http://<host>:3000` and sign in as `admin` with `GRAFANA_ADMIN_PASSWORD`. Go to **Dashboards → IoT → ESP32 environment nodes**.

## Verify it works
- **Serial:** you should see `Wi-Fi OK`, `Publish OK: {"temp_c":22.41,...}`, `Firmware current (v1, server v1)` and `Sleeping 30 s`.
- **Bridge:** `docker compose logs -f bridge` should show `inserted node-livingroom temp=22.41 ...` on every wake.
- **Database:**
  ```bash
  docker compose exec timescaledb psql -U postgres -d iot -c \
    "SELECT time, device_id, temp_c, humidity_pct, rssi_dbm, fw_version FROM readings ORDER BY time DESC LIMIT 5;"
  docker compose exec timescaledb psql -U postgres -d iot -c \
    "CALL refresh_continuous_aggregate('readings_hourly', NULL, NULL); SELECT * FROM readings_hourly ORDER BY bucket DESC LIMIT 3;"
  ```
  The hourly view only shows data once it has been refreshed, either by the policy or by the `CALL` above.
- **Test without hardware:**
  ```bash
  docker compose exec mosquitto mosquitto_pub --cafile /mosquitto/certs/ca.crt -h mosquitto -p 8883 \
    -u node-livingroom -P '<node password>' -t sensors/node-livingroom/env \
    -m '{"temp_c":21.5,"humidity_pct":40,"pressure_hpa":1012.3,"rssi_dbm":-61,"boot":1,"fw":1}'
  ```
- **Security checks:**
  - A wrong password gives `Connection Refused: not authorised`.
  - Publishing to `sensors/someone-else/env` with the node's credentials gets dropped by the ACL, so the bridge logs nothing.
  - `curl --cacert certs/ca.crt https://iot-hub.lan:8443/manifest.json` should return the manifest. Plain `curl` should fail certificate verification.
- **OTA end to end:**
  1. Set `#define FW_VERSION 2`.
  2. In the Arduino IDE, choose **Sketch → Export Compiled Binary**.
  3. Copy `build/esp32.esp32.esp32/esp32_env_node.ino.bin` to `ota/firmware-v2.bin`.
  4. Edit `ota/manifest.json` to `{"version": 2, "url": "https://iot-hub.lan:8443/firmware-v2.bin"}`.
  5. Power-cycle the node to force a check on boot #1, or wait about 12 wakes.

  Serial should show `OTA v1 -> v2`, then a reboot, then `fw v2`. The Grafana **Node health** table should then show `fw = 2`.

## Security notes
- No secrets are in the repo: passwords live in `.env`, Mosquitto's `passwd` file and a gitignored `secrets.h`. The database roles are least-privilege: the bridge can only INSERT and Grafana can only SELECT.
- MQTT runs only on TLS 8883 with a private CA, no anonymous access, and an ACL that limits each device to its own topic. The ESP32 checks the server certificate, and therefore the OTA source, against the pinned CA. Postgres isn't exposed outside the compose network.
- Gap: anyone holding the board can read Wi-Fi and MQTT credentials from flash. The extension below closes that.

## Extension idea
**Signed firmware and locked-down hardware.** Add a `sha256` and an ECDSA P-256 `signature` field to `manifest.json`, made with an offline key. On the ESP32, stream the `.bin` through `Update.write()` while hashing it with mbedTLS, and check the signature against an embedded public key before calling `Update.end(true)`. Then enable **Secure Boot v2 and flash encryption** using ESP-IDF or the Arduino-as-component build. That way a stolen board can't be re-flashed with rogue firmware or dumped for its credentials. It's a hands-on version of the CISSP software-security and cryptography domains.
