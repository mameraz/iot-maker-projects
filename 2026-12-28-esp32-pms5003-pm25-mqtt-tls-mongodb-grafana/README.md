# ESP32 + PMS5003 Particulate Monitor → MQTT TLS → MongoDB → Grafana

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.

## Goal

Measure indoor **PM1.0, PM2.5 and PM10** with a Plantower **PMS5003** on an **ESP32**, and keep a history you can chart:

- UART frames are checked for the `0x42 0x4D` header, length `28`, and checksum before any value is used.
- The node reports the **atmospheric** concentrations, averages the frames collected in a 10 s window, and also reports the six particle-count bins (particles per 0.1 L).
- Between cycles the PMS5003 **SET** pin is driven low so the fan sleeps. A cycle is about 60 s: 30 s warm-up, 10 s collection, 20 s sleep.
- Three LEDs show an educational PM2.5 band: green at or below 15 µg/m³, yellow above 15 and up to 35 µg/m³, red above 35 µg/m³. These bands are for the demo, not a regulatory index.
- Telemetry, band-change events, sensor-fault events, and a retained Last Will go over **MQTT over TLS 1.2** with per-device usernames and ACLs.
- A Python ingest service stores readings in a **MongoDB 7 time-series collection** (90-day TTL) and computes a PM2.5 AQI with the US EPA May 2024 breakpoints, labelled educational.
- Grafana reads MongoDB through a small **read-only query API** and the Infinity datasource plugin, because the MongoDB datasource is not part of Grafana OSS.
- A simulator publishes the same JSON so the stack can be checked without the sensor.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| ESP32 DevKit (ESP32-WROOM-32) | 1 | USB cable for flashing |
| Plantower PMS5003 with adapter cable | 1 | Needs 5 V; UART is 3.3 V logic |
| Green, yellow and red LEDs | 3 | Status bands |
| 330 Ω resistors | 3 | One in series with each LED |
| Jumper wires and a breadboard | 1 set | |
| 5 V supply capable of about 200 mA | 1 | The PMS5003 fan draws a pulse of current at start-up; USB power from the DevKit 5 V pin is usually enough on the bench |
| Docker host (Linux / macOS / another computer) | 1 | Mosquitto TLS, MongoDB, ingest, query API, Grafana |

## Wiring

| PMS5003 pin | Name | ESP32 | Notes |
|---|---|---|---|
| 1 | VCC | 5V / VIN | 4.5–5.5 V. The fan does not run on 3.3 V |
| 2 | GND | GND | Common ground |
| 3 | SET | GPIO25 | HIGH = measuring, LOW = sleep. Leave open if you do not want sleep; the firmware still works if SET is tied high, but the fan will not stop |
| 4 | RX | GPIO17 (TX2) | Optional. The sensor streams frames in active mode without commands |
| 5 | TX | GPIO16 (RX2) | Sensor data into the ESP32 |
| 6 | RESET | not connected | High or open = run |

| LED | ESP32 | Series resistor |
|---|---|---|
| Green anode | GPIO18 | 330 Ω to the LED, cathode to GND |
| Yellow anode | GPIO19 | 330 Ω to the LED, cathode to GND |
| Red anode | GPIO23 | 330 Ω to the LED, cathode to GND |

## Layout

```
.env.example
.gitignore
gen-certs.sh
make-passwd.sh
docker-compose.yml
mongo/init-mongo.js
mosquitto/config/mosquitto.conf
mosquitto/config/acl
mosquitto/certs/.gitkeep
ingest/Dockerfile
ingest/ingest.py
ingest/requirements.txt
queryapi/Dockerfile
queryapi/query_api.py
queryapi/requirements.txt
grafana/provisioning/datasources/infinity.yml
grafana/provisioning/dashboards/dashboards.yml
grafana/provisioning/dashboards/json/pms5003-dashboard.json
firmware/pms5003_node/pms5003_node.ino
firmware/pms5003_node/secrets.h.example
simulator/simulate_pms5003.py
```

## Run it: backend (Docker host)

1. Copy the templates and set your own passwords:

   ```bash
   cp .env.example .env
   nano .env
   ```

2. Create the lab CA and broker certificate. Put the Docker host's LAN IP in `BROKER_IP`:

   ```bash
   chmod +x gen-certs.sh make-passwd.sh
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ```

3. Create the broker password file (device user `pms-01` and `ingest`):

   ```bash
   ./make-passwd.sh
   ```

4. Start the stack:

   ```bash
   docker compose up -d --build
   docker compose ps
   ```

   Grafana installs the Infinity plugin on first start, so the host needs outbound HTTPS once.

5. Optional, without hardware:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt==2.1.0
   set -a; . ./.env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt SIM_COUNT=20 python3 simulator/simulate_pms5003.py
   ```

## Run it: ESP32

1. Install the **ESP32** board package and the **PubSubClient** library (Nick O'Leary) in the Arduino IDE.
2. Copy `firmware/pms5003_node/secrets.h.example` to `firmware/pms5003_node/secrets.h`. Fill in Wi-Fi, the broker address, and the device password. Paste `mosquitto/certs/ca.crt` between the certificate markers.
3. Open `firmware/pms5003_node/pms5003_node.ino`, select the ESP32 Dev Module, and upload.
4. Open the serial monitor at 115200 baud. After the first warm-up and collection window you should see one JSON line about once a minute.

`MQTT_HOST` must match a DNS name or IP address listed in the broker certificate SAN.

## How to verify it works

- `docker compose ps` shows mosquitto, mongo, ingest, query-api and grafana running, and `docker compose logs ingest` prints `connected and subscribed`.
- On the ESP32, the fan spins during warm-up and collection, then stops while SET is low. One LED is lit after a successful sample.
- Breathe gently near the inlet, or light an incense stick well away from anything flammable and waft the smoke past the inlet: PM2.5 should rise and the LED may change colour.
- Covering the inlet is not a useful test. Unplug the PMS5003 TX lead instead: the next collection window publishes a `sensor_fault` event and all three LEDs turn off.
- Check that plaintext and anonymous clients are rejected:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 1883 -t '#' -v        # should fail: nothing listens on 1883
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt -t '#' -v   # should fail: no credentials
  ```

- Watch traffic with the ingest credentials:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt \
    -u "$MQTT_INGEST_USER" -P "$MQTT_INGEST_PASS" -t 'air/pms5003/#' -v
  ```

- Check MongoDB:

  ```bash
  docker compose exec mongo mongosh -u "$MONGO_ROOT_USER" -p "$MONGO_ROOT_PASSWORD" --authenticationDatabase admin airquality --eval '
    db.pm_readings.find({}, {_id:0, ts:1, device_id:1, pm2_5:1, aqi_pm25:1, band:1}).sort({ts:-1}).limit(5).toArray();
    db.pm_events.find({}, {_id:0}).sort({ts:-1}).limit(5).toArray();
    db.pm_status.find({}, {_id:0}).toArray();
  '
  ```

- Check the query API from inside the Docker network:

  ```bash
  docker compose exec query-api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/api/latest?device=pms-01').read().decode())"
  ```

- Open Grafana at `http://<docker-host>:3000`, sign in with the admin credentials from `.env`, and open **ESP32 PMS5003 Particulate Monitor**. The device box defaults to `pms-01`.

## Security basics

- No secrets are committed. Credentials live in `.env` and `firmware/pms5003_node/secrets.h`, which are gitignored. Only `.example` templates are in the repo.
- MQTT is TLS 1.2 only on port 8883, with a private CA, certificate checks on the clients, passwords, `allow_anonymous false`, and ACLs so `pms-01` can only write its own `air/pms5003/pms-01/...` topics.
- The ingest service takes the device identity from the topic and range-checks numeric fields.
- MongoDB is not published to the host. The query API uses a read-only database user and is only reachable on the Docker network.
- Grafana sign-up is disabled. Keep the stack on an isolated lab network.

## Extension idea

Add a second PMS5003 in another room, give it username `pms-02` and matching ACL lines, and compare the two PM2.5 traces on the same dashboard by changing the device box. A retained command topic could also let you change the sleep interval without reflashing.
