Here's today's project, ready to copy and paste. It's an ESP32 with a DHT22 sensor that publishes over MQTT to Telegraf, InfluxDB and Grafana, all running in Docker Compose. I haven't run it on hardware.

> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.


**Parts:** ESP32 DevKit, DHT22, a 10 kΩ resistor (only for a bare 4-pin sensor), breadboard and jumpers, and a Docker host on the same LAN.

**Wiring**
| DHT22 | ESP32 |
|---|---|
| VCC | 3V3 |
| DATA | GPIO 4 (10 kΩ pull-up to 3V3 if bare sensor) |
| GND | GND |

**1. Setup and secrets**
Copy [`.env.example`](.env.example) to `.env`, then fill in the values (or generate them with the commands below). Never commit `.env`, `mosquitto/passwd`, or `esp32-dht22/secrets.h`.

```bash
mkdir -p iot-stack/{mosquitto,telegraf,grafana/provisioning/datasources,esp32-dht22} && cd iot-stack

cat > .env <<EOF
INFLUX_ADMIN_USER=admin
INFLUX_ADMIN_PASSWORD=$(openssl rand -hex 12)
INFLUX_ORG=home
INFLUX_BUCKET=iot
INFLUX_TOKEN=$(openssl rand -hex 24)
MQTT_USER=esp32
MQTT_PASS=$(openssl rand -hex 12)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 12)
EOF

printf ".env\nmosquitto/passwd\nesp32-dht22/secrets.h\n" > .gitignore

set -a; . ./.env; set +a
docker run --rm -v "$PWD/mosquitto:/mosquitto/config" eclipse-mosquitto:2 \
  mosquitto_passwd -c -b /mosquitto/config/passwd "$MQTT_USER" "$MQTT_PASS"
sudo chown 1883:1883 mosquitto/passwd && sudo chmod 600 mosquitto/passwd
```

**`docker-compose.yml`**
See [`docker-compose.yml`](docker-compose.yml).

**`mosquitto/mosquitto.conf`**
See [`mosquitto/mosquitto.conf`](mosquitto/mosquitto.conf).

**`telegraf/telegraf.conf`**
See [`telegraf/telegraf.conf`](telegraf/telegraf.conf).

**`grafana/provisioning/datasources/influx.yml`**
See [`grafana/provisioning/datasources/influx.yml`](grafana/provisioning/datasources/influx.yml).

**2. ESP32 firmware**

In the Arduino IDE, install the Espressif ESP32 board package and select "ESP32 Dev Module". From Library Manager, install PubSubClient, DHT sensor library (Adafruit), and Adafruit Unified Sensor.

`esp32-dht22/secrets.h` (fill in your values and don't commit it):
Copy [`esp32-dht22/secrets.h.example`](esp32-dht22/secrets.h.example) to `esp32-dht22/secrets.h` and fill in your values. Do not commit `esp32-dht22/secrets.h`.

`esp32-dht22/esp32-dht22.ino`
See [`esp32-dht22/esp32-dht22.ino`](esp32-dht22/esp32-dht22.ino).

**3. Run**
```bash
docker compose up -d
docker compose ps
grep GRAFANA_ADMIN_PASSWORD .env
```
Open http://localhost:3000 and log in as `admin` with that password. Then upload the sketch and open the Serial Monitor at 115200 baud.

**4. Verify**

Watch the broker:
```bash
set -a; . ./.env; set +a
docker compose exec mosquitto mosquitto_sub -u "$MQTT_USER" -P "$MQTT_PASS" -t 'sensors/#' -v
```
To test the backend without hardware, publish a fake reading from a second terminal:
```bash
docker compose exec mosquitto mosquitto_pub -u "$MQTT_USER" -P "$MQTT_PASS" \
  -t sensors/esp32-01/telemetry -m '{"temperature":24.5,"humidity":48.2,"rssi":-60}'
```
Check that InfluxDB is receiving data:
```bash
docker compose exec influxdb influx query \
  'from(bucket:"iot") |> range(start:-10m) |> filter(fn:(r)=>r._measurement=="environment") |> limit(n:4)' \
  --org "$INFLUX_ORG" --token "$INFLUX_TOKEN"
```

In Grafana, add a visualization using the InfluxDB-Flux data source and paste this Flux query:
See [`grafana/queries/environment.flux`](grafana/queries/environment.flux).
For humidity, change `temperature` to `humidity`. For a Stat or Gauge panel, use `range(start: -15m)` and end with `|> last()`.

**Alert idea:** Create a Grafana alert rule on the mean temperature over the last 5 minutes, firing when it's above 30. Add a second rule with "No data" set to Alerting so you hear about it when the ESP32 goes offline.

**Next-step idea:** Add a MAX30102 pulse oximeter (SDA GPIO 21, SCL GPIO 22) and publish heart rate and SpO₂, with an alert if SpO₂ stays below 92% for 2 minutes. You could also add Prometheus by scraping Telegraf's `[[outputs.prometheus_client]]` on port 9273. This is a learning build, not a medical device.

**Security:** `.env`, `mosquitto/passwd` and `secrets.h` are gitignored. InfluxDB listens on localhost only. MQTT on port 1883 uses a password but no TLS, so keep it off the internet until you add TLS.

Tomorrow's project arrives around 8 AM Central.
