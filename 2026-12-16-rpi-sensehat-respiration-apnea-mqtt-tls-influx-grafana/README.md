# Raspberry Pi + Sense HAT v2 respiration-rate & apnea monitor → MQTT TLS → Telegraf → InfluxDB 2 → Grafana

> **Educational only, not a certified medical device.** Do not use it to diagnose, to monitor patients, or to make any clinical decision. It makes no body contact through electrodes: the Pi sits on top of clothing, so no electrical isolation is needed. Power it from a USB power bank, not a mains supply, while it rests on a person.

> **Not tested on hardware.** The signal-processing chain was run against the built-in simulator (`--simulate`), and the configs were syntax-checked. Tune the thresholds on your own Pi.

## Goal
Measure breathing rate without touching the skin. Lay the Pi with its Sense HAT flat on the upper abdomen of someone lying on their back. Each breath tilts the board by a fraction of a degree, and the LSM9DS1 accelerometer picks that up. A Python service then does the following:

1. Converts acceleration to pitch and roll, then band-passes both at 0.05 to 0.7 Hz (about 3 to 42 breaths/min) with biquad filters.
2. Projects both angles onto their principal axis, using a 2×2 PCA over the last 30 s.
3. Counts breaths with a hysteresis zero-crossing detector and computes the respiration rate (RR) from the median breath interval over 30 s.
4. Flags **apnea** (no breath for 20 s or more), **tachypnea** (above 25/min) and **bradypnea** (below 8/min). It ignores motion artefacts (|a| more than 0.12 g away from 1 g).
5. Animates a breathing bar on the 8×8 LED matrix: green means OK, amber means abnormal rate, red means apnea, and blue means weak signal or motion.
6. Publishes JSON over **MQTT with TLS and per-device ACLs**. Telegraf writes it to InfluxDB 2, and a provisioned Grafana dashboard displays it.

## Parts
| Qty | Part |
|---|---|
| 1 | Raspberry Pi 3/4/5 with Raspberry Pi OS Bookworm |
| 1 | Sense HAT v2 (LSM9DS1 IMU, 8×8 LED matrix) |
| 1 | USB power bank, plus a case or thin foam pad |
| 1 | Server (any Linux box, or the same Pi) with Docker and the Compose plugin |

## Wiring
| Sense HAT | Raspberry Pi | Notes |
|---|---|---|
| 40-pin header | 40-pin GPIO header | Push it straight on (I²C on GPIO2/3, 5V, 3V3, GND) |
| Board orientation | — | Lay it flat with the LEDs facing up, centred on the upper abdomen just below the ribs |
| Power | USB-C/micro-USB from the power bank | Never use a mains adapter while it is on a person |

## Topics and payloads (DEVICE = MQTT username)
| Topic | Rate | Payload |
|---|---|---|
| `resp/DEVICE/wave` | 5 Hz | `{"ts":ms,"v":deg}` |
| `resp/DEVICE/vitals` | every 2 s | `{"ts","rr_bpm"?,"since_breath_s"?,"amp_deg","quality","motion","breaths"}` |
| `resp/DEVICE/alert` | on change and every 30 s | `{"ts","apnea","tachypnea","bradypnea"}` (0/1) |
| `resp/DEVICE/status` | retained | `online` / `offline` (LWT) |

## Run it
### 1. Server stack
~~~bash
cd 2026-12-16-rpi-sensehat-respiration-apnea-mqtt-tls-influx-grafana
cp .env.example .env            # optional: setup.sh does this for you
nano .env                       # set BROKER_SANS to include your server's LAN IP
./setup.sh                      # random secrets, private CA + broker cert, Mosquitto users
docker compose up -d
docker compose ps               # mosquitto, influxdb, telegraf, grafana should all be "running"
~~~
Open Grafana at http://SERVER:3000 and log in as admin with GRAFANA_ADMIN_PASSWORD from .env. The dashboard is under **IoT → Respiration monitor (educational)**.

### 2. Pipeline test without hardware (on the server)
~~~bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r pi/requirements.txt
set -a; source .env; set +a
MQTT_HOST=localhost MQTT_USER="$MQTT_DEVICE_USER" MQTT_PASSWORD="$MQTT_DEVICE_PASSWORD" \
MQTT_CA=mosquitto/certs/ca.crt python3 pi/resp_monitor.py --simulate
~~~
The simulator runs a 180 s cycle: normal (14/min), tachypnea (30/min), normal, apnea (30 s), then bradypnea (6/min).
For an offline check of the algorithm alone: `python3 pi/resp_monitor.py --simulate --no-mqtt --fast --duration 400`

### 3. Raspberry Pi
~~~bash
sudo apt update && sudo apt install -y sense-hat python3-venv
mkdir -p ~/resp-monitor && cd ~/resp-monitor
# copy pi/resp_monitor.py, pi/requirements.txt, pi/resp.env.example and the server's mosquitto/certs/ca.crt here
python3 -m venv --system-site-packages .venv      # system site packages give access to sense_hat from apt
.venv/bin/pip install -r requirements.txt
cp resp.env.example resp.env && chmod 600 resp.env && nano resp.env   # MQTT_HOST, MQTT_USER, MQTT_PASSWORD, MQTT_CA
set -a; . ./resp.env; set +a; .venv/bin/python resp_monitor.py          # foreground test, Ctrl+C to stop
sudo cp resp-monitor.service /etc/systemd/system/   # copy pi/resp-monitor.service too; edit User/paths if not "pi"
sudo systemctl daemon-reload && sudo systemctl enable --now resp-monitor
journalctl -u resp-monitor -f
~~~

## Verify
1. **Broker and TLS**:
   ~~~bash
   set -a; source .env; set +a
   docker compose exec mosquitto mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt \
     -u telegraf -P "$MQTT_TELEGRAF_PASSWORD" -t 'resp/#' -v
   ~~~
   You should see wave messages at 5 Hz, vitals every 2 s, and retained `resp/resp01/status online`.
2. **ACL**: try publishing as the device to `resp/someone-else/vitals` and the broker drops it.
3. **InfluxDB**:
   ~~~bash
   docker compose exec influxdb influx query --org "$INFLUX_ORG" --token "$INFLUX_TOKEN" \
     'from(bucket:"respiration") |> range(start:-5m) |> filter(fn:(r)=>r._measurement=="vitals") |> last()'
   ~~~
4. **Grafana**: RR reads about 12 to 20 at rest. Hold your breath for more than 20 s: "Seconds since last breath" turns red, the alert timeline shows apnea, and the LED matrix turns red.
5. **Tuning**: with the Pi lying still on a table, `amp_deg` shows the noise floor. Set MIN_AMP_DEG to about 2 to 3 times that value.

## Security basics
- No hard-coded secrets. setup.sh generates random passwords and the token in `.env` (chmod 600), and the Pi reads `resp.env` (chmod 600). Both files are git-ignored, and only `.example` templates are committed.
- MQTT runs only over TLS 1.2 or later on port 8883, with a private CA, hostname verification on the client, no anonymous access, a password file, and ACLs. Each device can write only to `resp/<its-username>/#`, and Telegraf is read-only.
- InfluxDB is bound to 127.0.0.1, and Grafana sign-up is disabled. Put Grafana behind HTTPS (a reverse proxy) before exposing it beyond your LAN.
- To regenerate the certs or users: `docker compose down && sudo rm -rf pki mosquitto/certs mosquitto/auth && ./setup.sh`. The Mosquitto container takes ownership of those folders.

## Files
| Path | Purpose |
|---|---|
| `pi/resp_monitor.py` | Sense HAT sampler, DSP, breath detector, alerts, LED bar, MQTT TLS, simulator |
| `pi/resp.env.example` / `pi/resp-monitor.service` / `pi/requirements.txt` | Pi config template, systemd unit, deps |
| `docker-compose.yml` | Mosquitto 2.0.20, InfluxDB 2.7, Telegraf 1.32, Grafana 11.3.0 |
| `setup.sh` / `.env.example` | Secrets, CA and broker cert, Mosquitto users |
| `mosquitto/config/*` | TLS listener and ACL |
| `telegraf/telegraf.conf` | MQTT TLS consumer with topic parsing → measurement and `device` tag |
| `grafana/**` | Provisioned Flux data source and dashboard |
| `queries/respiration.flux` | Example Flux queries (latest vitals, longest apnea, hourly RR) |

## Extension idea
Fuse a second signal. Add the Sense HAT humidity sensor near the nose, or an NTC thermistor on an ADS1115 at the nostril, to detect airflow. Then you can tell **obstructive** events (chest moves but no airflow) from **central** ones (no movement and no airflow), and send Grafana alerts to Telegram or e-mail.
