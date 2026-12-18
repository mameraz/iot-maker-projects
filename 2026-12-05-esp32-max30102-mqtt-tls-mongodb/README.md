# Today's project: ESP32 pulse and SpO2 monitor with MQTT over TLS, MongoDB and live alerts


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

This is a telemedicine project. It's for learning only and is not a certified medical device, so don't use it to diagnose or monitor anyone for real. I haven't run it on hardware.

**Goal:** An ESP32 reads heart rate and SpO2 from a MAX30102 and publishes them once a second to Mosquitto. The connection uses TLS, a username and password, and per-topic access rules. A Python service saves each reading into a MongoDB time-series collection. If 3 readings in a row show SpO2 below 92% or a heart rate outside 50–120 bpm, it raises an alert. The alert is saved in MongoDB and published back over MQTT, and the ESP32 turns on its LED when it gets one. Mosquitto, MongoDB and the Python service run in Docker Compose.

## Parts
- ESP32 DevKit (WROOM-32)
- MAX30102 pulse oximeter breakout
- Breadboard and jumper wires
- A computer or Raspberry Pi with Docker and Docker Compose, on the same LAN as the ESP32

## Wiring
| MAX30102 | ESP32 |
|---|---|
| VIN | 3V3 |
| GND | GND |
| SDA | GPIO 21 |
| SCL | GPIO 22 |
| INT | not connected |

Note: some cheap purple MAX30102 boards pull I2C up to 1.8 V. If the sensor isn't detected, check that the board's pull-ups go to 3.3 V.

## Project layout
```
telemed-spo2/
├── .env                  # secrets (never commit)
├── .gitignore
├── gen-certs.sh
├── docker-compose.yml
├── mongo-init.js
├── mosquitto/config/{mosquitto.conf, acl, passwd}
├── ingest/{Dockerfile, ingest.py}
└── firmware/spo2_mqtt/{spo2_mqtt.ino, secrets.h}
```

### .env (create random values with `openssl rand -hex 16`)
Copy [`.env.example`](.env.example) to `.env` and fill in your values. Do not commit `.env`.

### .gitignore
See [`.gitignore`](.gitignore).

### gen-certs.sh: a private CA plus a broker certificate for the Docker hostname and your LAN IP
See [`gen-certs.sh`](gen-certs.sh).

### mosquitto/config/mosquitto.conf
See [`mosquitto/config/mosquitto.conf`](mosquitto/config/mosquitto.conf).

### mosquitto/config/acl (least privilege)
See [`mosquitto/config/acl`](mosquitto/config/acl).

### docker-compose.yml
See [`docker-compose.yml`](docker-compose.yml).

### mongo-init.js (runs only the first time, while the data volume is empty)
See [`mongo-init.js`](mongo-init.js).

### ingest/Dockerfile
See [`ingest/Dockerfile`](ingest/Dockerfile).

### ingest/ingest.py
See [`ingest/ingest.py`](ingest/ingest.py).

### firmware/spo2_mqtt/secrets.h (gitignored; credentials stay out of the main sketch)
Copy [`firmware/spo2_mqtt/secrets.h.example`](firmware/spo2_mqtt/secrets.h.example) to `firmware/spo2_mqtt/secrets.h` and fill in your values. Do not commit `firmware/spo2_mqtt/secrets.h`.

### firmware/spo2_mqtt/spo2_mqtt.ino
Libraries: in Arduino IDE Library Manager, install **SparkFun MAX3010x Pulse and Proximity Sensor Library** and **PubSubClient** (Nick O'Leary). Board: ESP32 Dev Module.
See [`firmware/spo2_mqtt/spo2_mqtt.ino`](firmware/spo2_mqtt/spo2_mqtt.ino).

## Run it
1. Make the folders and files above, then fill in `.env` with random values.
2. Create the certificates: `chmod +x gen-certs.sh && ./gen-certs.sh 192.168.1.50` (use your broker machine's LAN IP).
3. Create the MQTT users:
```bash
set -a; source .env; set +a
docker run --rm -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 sh -c "
  mosquitto_passwd -c -b /mosquitto/config/passwd esp32-p001 '$ESP32_MQTT_PASS' &&
  mosquitto_passwd -b /mosquitto/config/passwd ingest '$MQTT_INGEST_PASS' &&
  mosquitto_passwd -b /mosquitto/config/passwd ops '$MQTT_OPS_PASS'"
sudo chown -R 1883:1883 mosquitto/config certs/server.key certs/server.crt
```
4. Start the stack: `docker compose up -d --build`, then check it with `docker compose logs -f ingest`. You should see `MQTT connected: Success`.
5. Paste `certs/ca.crt` into `secrets.h`, fill in Wi-Fi, the broker IP and the password, then flash the ESP32. Open Serial Monitor at 115200 baud.
6. Rest a fingertip lightly on the sensor and keep still. The first readings take about 4 seconds.

## Check that it works
- **Serial Monitor:** `MQTT connected (TLS)`, then about one JSON line per second while your finger is on the sensor.
- **Live MQTT feed** (as the read-only `ops` user):
```bash
mosquitto_sub -h localhost -p 8883 --cafile certs/ca.crt -u ops -P "$MQTT_OPS_PASS" -t 'clinic/#' -v
```
- **Readings in MongoDB, with per-minute averages:**
```bash
docker compose exec mongo mongosh -u "$MONGO_ROOT_USER" -p "$MONGO_ROOT_PASS" --authenticationDatabase admin telemed --eval '
db.vitals.find().sort({ts:-1}).limit(5).forEach(printjson);
db.vitals.aggregate([
  {$match:{"meta.patient":"p001", hr:{$ne:null}}},
  {$group:{_id:{$dateTrunc:{date:"$ts",unit:"minute"}}, hr:{$avg:"$hr"}, spo2:{$avg:"$spo2"}, n:{$sum:1}}},
  {$sort:{_id:-1}}, {$limit:10}]).forEach(printjson);'
```
- **Test the alert path without real low oxygen:** publish 3 fake low readings as the device user:
```bash
for i in 1 2 3; do
  mosquitto_pub -h localhost -p 8883 --cafile certs/ca.crt -u esp32-p001 -P "$ESP32_MQTT_PASS" \
    -t clinic/vitals/p001 -m '{"device":"test","hr":130,"hr_valid":1,"spo2":88,"spo2_valid":1,"ir":90000}'
  sleep 1
done
```
  You should see `clinic/alerts/p001` in the feed, an `ALERT` line in the ingest logs, a new document in `db.alerts`, and the ESP32 LED on for 10 seconds.
- **Security checks:** connecting on port 8883 without a password, or publishing to `clinic/vitals/p002` as `esp32-p001`, should be refused.

## Extension idea
Add an ntfy or Twilio call to `check_alert()` so alerts reach your phone. Or add a Telegraf `mqtt_consumer` (also over TLS) that copies the vitals into InfluxDB, then build a Grafana remote-vitals dashboard with HR and SpO2 panels and threshold alert rules.
