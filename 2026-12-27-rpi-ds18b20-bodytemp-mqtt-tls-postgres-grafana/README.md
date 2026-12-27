# Body-Temperature Trend Logger (Raspberry Pi + DS18B20 + Sense HAT v2 → MQTT TLS → PostgreSQL → Grafana)

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.
>
> **Educational only — not a certified medical device.** Do not use it to diagnose, screen, or monitor anyone for real. A waterproof DS18B20 is accurate to about ±0.5 °C and is not a clinical thermometer.
>
> **Electrical safety:** the probe touches skin. Power the Raspberry Pi only from a certified, isolated USB supply or a battery pack, never from a mains-referenced bench supply, and do not connect the probe leads to any other circuit while it is on a person. Stop if the probe, cable, or enclosure is damaged.

## Goal

Log the **trend** of a skin-contact temperature from a waterproof **DS18B20** probe on a **Raspberry Pi**, with the **Sense HAT v2** as the local display and ambient reference:

- Probe temperature from the Linux 1-Wire driver, with CRC checking and rejection of the DS18B20 power-on default (85.000 °C).
- A rolling **median** of recent samples, and a **rate of change** in °C/h over a configurable window.
- **Ambient temperature** from the Sense HAT v2, and the difference between probe and ambient, used to notice a probe that has come off the skin.
- States: `normal`, `fever` (at or above an educational threshold, default 37.8 °C), `low` (at or below 35.0 °C), `probe_off`, and `probe_fault`. Threshold crossings must persist (default 60 s) before the state changes.
- The **8x8 LED matrix** shows a temperature bar (34–40 °C) coloured by state. The **joystick** middle button acknowledges an alarm; the other directions publish a timestamped `marker` event (for example, a note that the person changed position).

Telemetry goes over **MQTT over TLS 1.2** with per-device usernames and ACLs and a retained Last Will. A Python ingest service writes **PostgreSQL 16**, and **Grafana** is provisioned with a dashboard. A simulator drives the stack without hardware.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Raspberry Pi (3, 4 or 5) with Raspberry Pi OS | 1 | Wi-Fi or Ethernet |
| Sense HAT v2 | 1 | LED matrix, joystick, ambient temperature |
| 40-pin stacking header | 1 | Lets you reach GPIO4 while the Sense HAT is mounted |
| Waterproof DS18B20 probe (stainless tip, 3 wires) | 1 | Red = VDD, black = GND, yellow or white = data |
| 4.7 kΩ resistor | 1 | Pull-up from data to 3.3 V |
| Jumper wires and a small breadboard | 1 set | |
| Medical tape or a probe cover | 1 | Hold the probe; use a disposable cover |
| Certified USB power supply or battery pack | 1 | Isolated supply only |
| Reference thermometer | 1 | Calibrate `PROBE_OFFSET_C` in a warm water bath |
| Docker host (Linux / macOS / another Raspberry Pi) | 1 | Mosquitto TLS, PostgreSQL, ingest, Grafana |

## Wiring

| DS18B20 lead | Raspberry Pi pin | Notes |
|---|---|---|
| Red (VDD) | Pin 1 (3.3 V) | Do not use 5 V |
| Black (GND) | Pin 6 (GND) | |
| Yellow/white (DATA) | Pin 7 (GPIO4) | Default 1-Wire pin |
| 4.7 kΩ resistor | Between pin 7 (DATA) and pin 1 (3.3 V) | Required pull-up |

The Sense HAT v2 plugs onto the 40-pin header through the stacking header. GPIO4 is not used by the Sense HAT.

| Sense HAT v2 pin | Raspberry Pi pin | Function |
|---|---|---|
| 1, 17 | 3.3 V | Sensor power |
| 2, 4 | 5 V | LED matrix power |
| 3 | GPIO2 (SDA) | I2C data |
| 5 | GPIO3 (SCL) | I2C clock |
| 6, 9, 14, 20, 25, 30, 34, 39 | GND | Ground |

Enable the interfaces:

```bash
sudo raspi-config   # Interface Options → I2C → Yes
echo 'dtoverlay=w1-gpio,gpiopin=4' | sudo tee -a /boot/firmware/config.txt
sudo reboot
ls /sys/bus/w1/devices/    # expect a 28-xxxxxxxxxxxx directory
cat /sys/bus/w1/devices/28-*/w1_slave
```

On older Raspberry Pi OS releases the file is `/boot/config.txt`.

## Layout

```
.env.example
.gitignore
gen-certs.sh
make-passwd.sh
docker-compose.yml
db/init.sql
scripts/create-grafana-user.sh
mosquitto/config/mosquitto.conf
mosquitto/config/acl
mosquitto/certs/.gitkeep
ingest/Dockerfile
ingest/ingest.py
ingest/requirements.txt
grafana/provisioning/datasources/postgres.yml
grafana/provisioning/dashboards/dashboards.yml
grafana/provisioning/dashboards/json/bodytemp-dashboard.json
pi/bodytemp_monitor.py
pi/bodytemp-monitor.service
pi/pi.env.example
pi/requirements.txt
simulator/simulate_bodytemp.py
```

## Run it: backend (Docker host)

1. Copy the templates and set your own passwords:

   ```bash
   cp .env.example .env
   nano .env
   ```

2. Create the lab CA and broker certificate. Put the Docker host's LAN IP in `BROKER_IP`:

   ```bash
   chmod +x gen-certs.sh make-passwd.sh scripts/create-grafana-user.sh
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ```

3. Create the broker password file (device user `bodytemp-01` and `ingest`):

   ```bash
   ./make-passwd.sh
   ```

4. Start the stack and create the read-only Grafana database role:

   ```bash
   docker compose up -d --build
   ./scripts/create-grafana-user.sh
   docker compose restart grafana
   ```

5. Optional, without hardware:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt==2.1.0
   set -a; . ./.env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_bodytemp.py
   ```

## Run it: Raspberry Pi

1. Install dependencies:

   ```bash
   sudo apt update && sudo apt install -y python3-venv python3-sense-hat i2c-tools
   sudo useradd --system --create-home --shell /usr/sbin/nologin bodytemp || true
   sudo mkdir -p /opt/bodytemp /etc/bodytemp
   sudo cp pi/bodytemp_monitor.py pi/requirements.txt /opt/bodytemp/
   sudo python3 -m venv --system-site-packages /opt/bodytemp/venv
   sudo /opt/bodytemp/venv/bin/pip install -r /opt/bodytemp/requirements.txt
   ```

2. Copy `mosquitto/certs/ca.crt` to `/etc/bodytemp/ca.crt`. Copy `pi/pi.env.example` to `/etc/bodytemp/pi.env`, fill in the broker address and device password, then lock it down:

   ```bash
   sudo cp pi/pi.env.example /etc/bodytemp/pi.env
   sudo nano /etc/bodytemp/pi.env
   sudo chown -R bodytemp:bodytemp /etc/bodytemp /opt/bodytemp
   sudo chmod 600 /etc/bodytemp/pi.env
   ```

3. Run it in the foreground first:

   ```bash
   sudo -u bodytemp sh -c 'set -a; . /etc/bodytemp/pi.env; exec /opt/bodytemp/venv/bin/python /opt/bodytemp/bodytemp_monitor.py'
   ```

   To exercise the logic without a probe or Sense HAT, prefix the command with `SIMULATE=1`.

4. Install the service:

   ```bash
   sudo cp pi/bodytemp-monitor.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now bodytemp-monitor
   journalctl -u bodytemp-monitor -f
   ```

## Calibration

- Put the probe and a reference thermometer in a stirred warm water bath (about 35–38 °C) for several minutes. Set `PROBE_OFFSET_C` to reference minus measured.
- Skin temperature is lower than core temperature and depends on the site and on room temperature. Treat `FEVER_C` and `LOW_C` as demonstration thresholds, not clinical cut-offs.
- If lifting the probe off is not detected, watch `delta_c` and adjust `PROBE_OFF_DELTA_C`.

## How to verify it works

- `docker compose ps` shows all four services up, and `docker compose logs ingest` prints `connected and subscribed`.
- `cat /sys/bus/w1/devices/28-*/w1_slave` ends its first line with `YES` and shows `t=` in thousandths of a degree.
- On the Pi, the log prints one JSON telemetry line every 15 s. Holding the probe in a hand should raise `probe_avg_c` over a minute or two.
- Unplug the data lead: the state becomes `probe_fault`, the right column of the matrix turns red, and a `probe_fault` event is published. Reconnect it and check `probe_recovered`.
- Lift a warm probe into room air: after it cools below 32 °C and close to ambient, the state becomes `probe_off`.
- Press a joystick direction: a `marker` event is stored. Press the middle button during an alarm: `alarm_acknowledged`.
- Check that plaintext and anonymous clients are rejected:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 1883 -t '#' -v        # should fail: nothing listens on 1883
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt -t '#' -v   # should fail: no credentials
  ```

- Watch traffic with credentials:

  ```bash
  mosquitto_sub -h 127.0.0.1 -p 8883 --cafile mosquitto/certs/ca.crt -u ingest -P "$MQTT_INGEST_PASS" -t 'telemed/bodytemp/#' -v
  ```

- Check the database:

  ```bash
  docker compose exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c "SELECT time, device_id, probe_avg_c, ambient_c, rate_c_per_h, state FROM bodytemp_readings ORDER BY time DESC LIMIT 5;" \
    -c "SELECT time, event, detail FROM bodytemp_events ORDER BY time DESC LIMIT 10;" \
    -c "SELECT * FROM bodytemp_1min ORDER BY bucket DESC LIMIT 5;"
  ```

- Open Grafana at `http://<docker-host>:3000`, sign in with the admin credentials from `.env`, and open **Body-Temperature Trend Logger (Raspberry Pi + DS18B20)**. Pick the device in the dropdown.

## Security and privacy basics

- No secrets are committed: credentials live in `.env` and `/etc/bodytemp/pi.env` (gitignored / chmod 600). Only `.example` templates are in the repo.
- MQTT is TLS 1.2 only on port 8883, with a private CA, hostname/IP checks on clients, passwords, `allow_anonymous false`, and ACLs so the device can only write its own `telemed/bodytemp/<device>/...` topics. The device username must equal `DEVICE_ID`.
- The ingest service takes the device identity from the topic, not from the payload, and range-checks numeric fields.
- Grafana uses a read-only database role, sign-up is disabled, and PostgreSQL is not published to the host.
- Temperature logs tied to a person are health data. Use a pseudonymous `DEVICE_ID`, keep the stack on an isolated lab network, and delete data you no longer need.
- The Pi service runs as an unprivileged user with systemd hardening.

## Extension idea

Add a second DS18B20 on the same 1-Wire bus (each has a unique 28-* ID) and log left/right or skin/ambient probes side by side, then add a Grafana alert when `rate_c_per_h` stays above a chosen slope, clearly labelled as educational.
