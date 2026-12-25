# Daily IoT project, Dec 7: ESP32 + AD8232 single-lead ECG → MQTT over TLS → MongoDB, with heart rate and alerts


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

> Educational project only. This is not a certified medical device, so don't use it for diagnosis.
> ⚡ Safety: while electrodes are on a person, power the ESP32 from a USB power bank or a laptop on battery. Never use a mains-powered PC or charger.

**Goal:** Sample a single-lead ECG at 250 Hz on an ESP32 and send it in 1-second batches to Mosquitto over TLS with auth. A Python worker saves the raw waveform in a **MongoDB time-series collection**, finds R-peaks to calculate heart rate, and raises alerts for bradycardia, tachycardia or leads off. Alerts go into MongoDB and, if you want, to a phone through ntfy. A simulator lets you test the whole stack before you wire any hardware.

Repo folder suggestion: `2026-12-07-esp32-ad8232-ecg-mqtt-mongodb/`

## Parts
- ESP32 DevKit (WROOM-32)
- AD8232 ECG breakout (SparkFun or a clone) with a 3-lead cable and disposable gel electrodes
- Breadboard and jumpers
- USB power bank (see the safety note)
- A Docker host on your LAN (a Pi 4/5 or any Linux box)

## Wiring
| AD8232 | ESP32 | Notes |
|---|---|---|
| 3.3V | 3V3 | Use 3.3 V only |
| GND | GND | |
| OUTPUT | GPIO34 | ADC1 pin. ADC2 pins don't work while Wi-Fi is on |
| LO+ | GPIO32 | Leads-off detect |
| LO- | GPIO33 | Leads-off detect |
| SDN | not connected | Pulled up on the board |

Electrodes: RA (red) under the right clavicle, LA (yellow) under the left clavicle, RL (green) on the lower left abdomen. Stay still while you test.

## Project layout
```
ecg-stack/
  .env                  # secrets (gitignored)
  .gitignore
  docker-compose.yml
  make-certs.sh
  mosquitto/config/{mosquitto.conf,acl}   # passwd is generated
  ingest/{Dockerfile,ingest.py,sim.py}
  firmware/ecg_mqtt/{ecg_mqtt.ino,secrets.h}  # secrets.h gitignored
```

### `.gitignore`
See [`.gitignore`](.gitignore).

### `.env`
Copy [`.env.example`](.env.example) to `.env` and fill in your values. Do not commit `.env`.

### `make-certs.sh`
See [`make-certs.sh`](make-certs.sh).

### `mosquitto/config/mosquitto.conf`
See [`mosquitto/config/mosquitto.conf`](mosquitto/config/mosquitto.conf).

### `mosquitto/config/acl`
See [`mosquitto/config/acl`](mosquitto/config/acl).

### `docker-compose.yml`
See [`docker-compose.yml`](docker-compose.yml).

### `ingest/Dockerfile`
See [`ingest/Dockerfile`](ingest/Dockerfile).

### `ingest/ingest.py`
See [`ingest/ingest.py`](ingest/ingest.py).

### `ingest/sim.py` (synthetic ECG for testing without hardware)
See [`ingest/sim.py`](ingest/sim.py).

### `firmware/ecg_mqtt/secrets.h` (gitignored)
Copy [`firmware/ecg_mqtt/secrets.h.example`](firmware/ecg_mqtt/secrets.h.example) to `firmware/ecg_mqtt/secrets.h` and fill in your values. Do not commit `firmware/ecg_mqtt/secrets.h`.

### `firmware/ecg_mqtt/ecg_mqtt.ino`
(Arduino-ESP32 core 3.x. Library: **PubSubClient** by Nick O'Leary.)
See [`firmware/ecg_mqtt/ecg_mqtt.ino`](firmware/ecg_mqtt/ecg_mqtt.ino).

## How to run it
1. **Certificates:** `chmod +x make-certs.sh && ./make-certs.sh 192.168.1.50` (use your broker's LAN IP).
2. **MQTT users:**
   ```bash
   set -a; source .env; set +a
   docker run --rm -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 sh -c \
     'mosquitto_passwd -b -c /mosquitto/config/passwd ecg01 "$1" && mosquitto_passwd -b /mosquitto/config/passwd ingest "$2"' \
     _ "$MQTT_DEV_PASS" "$MQTT_INGEST_PASS"
   sudo chown 1883:1883 mosquitto/config/passwd certs/server.key
   sudo chmod 600 mosquitto/config/passwd certs/server.key
   ```
3. **Start the stack:** `docker compose up -d --build`, then `docker compose logs -f ingest`. You should see `MQTT connected: Success`.
4. **Test without hardware:** `docker compose run --rm ingest python sim.py`. After about 8 s the ingest logs should show `ecg01 HR 72 bpm`.
5. **Test an alert:** `docker compose run --rm -e SIM_BPM=165 ingest python sim.py`. After about 13 s you should get `ALERT ecg01 tachy`, plus a push if `NTFY_URL` is set. Stop the simulator before you start the ESP32, because both use the `ecg01` client.
6. **Firmware:** install PubSubClient, fill in `secrets.h` with the device password and the full contents of `certs/ca.crt`, then flash. The serial monitor should show `Wi-Fi OK`, then `MQTT TLS connect... ok`.

## How to check it works
- **Serial Plotter (optional):** add `Serial.println(analogRead(PIN_ECG));` in a test sketch to see the QRS spikes before you add MQTT.
- **Broker log:** `docker compose logs mosquitto` shows `New client connected ... u'ecg01'`. A bad password or a non-TLS client gets refused.
- **MongoDB queries:**
  ```bash
  docker compose exec mongo sh -c 'mongosh -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin ecg'
  ```
  ```js
  db.ecg_raw.countDocuments()                       // grows by 1 per second
  db.vitals.find({hr:{$exists:true}}).sort({ts:-1}).limit(5)
  db.alerts.find().sort({ts:-1}).limit(5)
  // per-minute HR summary, last 30 min
  db.vitals.aggregate([
    {$match:{hr:{$exists:true}, ts:{$gte:new Date(Date.now()-30*60*1000)}}},
    {$group:{_id:{$dateTrunc:{date:"$ts",unit:"minute"}},
             avg:{$avg:"$hr"}, min:{$min:"$hr"}, max:{$max:"$hr"}, n:{$sum:1}}},
    {$sort:{_id:1}}
  ])
  ```
- **Leads-off test:** pull off one electrode. Within 10 s you should see `ALERT ecg01 leads_off`, and `vitals` documents with `lo: 1`.
- **Retention:** `db.getCollectionInfos({name:"ecg_raw"})` shows `expireAfterSeconds: 604800`, so raw ECG is deleted after 7 days.

## Security basics in this build
- TLS on MQTT with your own CA. The ESP32 checks the broker certificate with `setCACert`, and there's no `setInsecure()`.
- Anonymous MQTT is off. Each client has its own user, and ACLs control what it can do: the device can only publish under its own topic, and ingest can only read.
- Secrets live in `.env` and `secrets.h`, both gitignored. MongoDB listens on localhost only and needs auth.
- ECG data is health data, so you'd treat it as PHI in a real deployment. Next steps would be disk encryption, per-user MongoDB roles instead of root, and audit logging.

## Extension idea
Run **Pan-Tompkins R-peak detection on the ESP32** and publish only beat times, HR and HRV (RMSSD) every 5 s. Then add a MongoDB **change stream** (`db.vitals.watch()`) that feeds a small FastAPI WebSocket page showing the live strip and HR trend. That cuts bandwidth by about 100×, and you can keep full-rate raw streaming for when an alert fires.
