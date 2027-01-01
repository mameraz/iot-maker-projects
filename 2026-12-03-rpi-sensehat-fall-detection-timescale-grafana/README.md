Here's today's project, ready to copy and paste. It's a Raspberry Pi fall-detection monitor using the Sense HAT v2 you already have, with TimescaleDB and Grafana alerts. This is educational only, not a certified medical device, and must not replace real monitoring or emergency services. I haven't run it on hardware.

> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.


**Goal:** The Sense HAT accelerometer looks for free-fall, then impact, then stillness. When it sees a fall, the LED matrix flashes and the person has 10 seconds to press the joystick for "I'm OK." The Pi then logs the event (confirmed or cancelled) and room conditions to TimescaleDB. Grafana shows the timeline and alerts on confirmed falls or a silent device.

**Parts:** Raspberry Pi 4 or 5 on Raspberry Pi OS Bookworm 64-bit, Sense HAT v2, a USB-C power bank for drop tests, and optionally a second Docker host (by default everything runs on the Pi).

The Sense HAT sits on the 40-pin header. I²C uses SDA on GPIO 2 and SCL on GPIO 3. You should see the IMU at 0x6A/0x1C, HTS221 at 0x5F, LPS25H at 0x5C, the colour sensor at 0x29, and the LED matrix/joystick (ATtiny88) at 0x46.

**1. Pi prep and secrets**
Copy [`.env.example`](.env.example) to `.env` and fill in the values (or generate them with the commands below). Never commit `.env`.

```bash
sudo apt update && sudo apt install -y sense-hat python3-psycopg i2c-tools
sudo raspi-config nonint do_i2c 0
curl -fsSL https://get.docker.com | sh && sudo usermod -aG docker $USER   # log out/in after this

mkdir -p ~/fall-monitor/{db,grafana/provisioning/datasources} && cd ~/fall-monitor
cat > .env <<EOF
PG_SUPERUSER=postgres
PG_SUPERPASS=$(openssl rand -hex 16)
WRITER_PASS=$(openssl rand -hex 16)
READER_PASS=$(openssl rand -hex 16)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 12)
EOF
chmod 600 .env && echo ".env" > .gitignore
```

**2. `docker-compose.yml`**
See [`docker-compose.yml`](docker-compose.yml).

**3. `db/init.sh`** (schema plus least-privilege roles)
See [`db/init.sh`](db/init.sh).
```bash
chmod +x db/init.sh
```

**4. `grafana/provisioning/datasources/timescale.yml`**
See [`grafana/provisioning/datasources/timescale.yml`](grafana/provisioning/datasources/timescale.yml).

**5. `fall_monitor.py`**
See [`fall_monitor.py`](fall_monitor.py).

**6. Run it as a service**
Install the service with the commands below (they write `/etc/fall-monitor.env` and `/etc/systemd/system/fall-monitor.service`). Templates: [`fall-monitor.env.example`](fall-monitor.env.example) and [`systemd/fall-monitor.service`](systemd/fall-monitor.service).

```bash
sudo install -m 755 fall_monitor.py /usr/local/bin/fall_monitor.py
sudo tee /etc/fall-monitor.env >/dev/null <<EOF
PGHOST=127.0.0.1
PGPORT=5432
PGDATABASE=vitals
PGUSER=vitals_writer
PGPASSWORD=$(grep WRITER_PASS ~/fall-monitor/.env | cut -d= -f2)
DEVICE_ID=pi-bedroom-01
EOF
sudo chmod 600 /etc/fall-monitor.env

sudo tee /etc/systemd/system/fall-monitor.service >/dev/null <<EOF
[Unit]
Description=Sense HAT fall monitor
After=network-online.target docker.service
Wants=network-online.target

[Service]
User=$USER
EnvironmentFile=/etc/fall-monitor.env
ExecStart=/usr/bin/python3 /usr/local/bin/fall_monitor.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
```
Your user needs to be in the `i2c`, `input`, `video` and `gpio` groups; the default user already is.

**Step by step**
1. `cd ~/fall-monitor && docker compose up -d`, then `docker compose logs timescaledb | grep -i error` should return nothing.
2. `i2cdetect -y 1` should show 0x1c, 0x29, 0x46 (often shown as UU), 0x5c, 0x5f and 0x6a.
3. Test the pipeline first: `set -a; . /etc/fall-monitor.env; set +a; python3 /usr/local/bin/fall_monitor.py --simulate-fall` (run it with sudo -E, or read the env file as root). Either leave it so it logs `confirmed`, or press the joystick to log `cancelled`.
4. `sudo systemctl daemon-reload && sudo systemctl enable --now fall-monitor`, then `journalctl -u fall-monitor -f`.
5. Open Grafana at `http://<pi-ip>:3000` and log in as admin with `GRAFANA_ADMIN_PASSWORD` from `.env`. The datasource is already set up.

**Grafana panels (SQL)**

Room temperature (time series):
See [`grafana/queries/room-temperature.sql`](grafana/queries/room-temperature.sql).

Fall events (table):
See [`grafana/queries/fall-events.sql`](grafana/queries/fall-events.sql).

Device heartbeat (stat, seconds):
See [`grafana/queries/device-heartbeat.sql`](grafana/queries/device-heartbeat.sql).

**Alert rules** (Alerting → New alert rule, datasource Vitals-TimescaleDB):
See [`grafana/queries/alert-confirmed-fall.sql`](grafana/queries/alert-confirmed-fall.sql).
See [`grafana/queries/alert-device-silent.sql`](grafana/queries/alert-device-silent.sql).
Send both to a contact point such as email, Telegram or Slack.

**How to check it works**
- **Data flowing:** `docker compose exec timescaledb psql -U vitals_writer -d vitals -c "select 1"` will be denied, which is expected because the writer has no SELECT. Instead run `docker compose exec timescaledb psql -U postgres -d vitals -c "SELECT * FROM env_readings ORDER BY time DESC LIMIT 3;"` and you should see a new row every 10 s. The top-left LED pixel is green when writes succeed and amber when the DB can't be reached.
- **Least privilege:** `docker compose exec timescaledb psql -U grafana_reader -d vitals -c "DELETE FROM fall_events;"` should fail with `permission denied`.
- **Real fall test:** with the Pi on the power bank, drop it in a padded box about 30–50 cm onto a pillow and leave it still. It should flash red. Then test both a joystick cancel and a run with no press, check the rows in `fall_events`, and see whether Alert Rule A fires.
- **False-positive test:** walk, sit down hard and shake the Pi. None of these should log events. If you get false alarms, lower `FREEFALL_G` (for example to 0.4) or raise `IMPACT_G` in the env file. The Sense HAT accelerometer range is set by `LSM9DS1AccelFsr` in `~/.config/sense_hat/RTIMULib.ini`. If impacts top out around 2 g, raise that range.

**Security:** Secrets stay in `.env` and `/etc/fall-monitor.env` (both chmod 600 and gitignored). The script reads standard libpq env vars and has no hard-coded credentials. Postgres listens on localhost only. The writer can only INSERT and Grafana can only SELECT, and Grafana has sign-ups turned off. If you move the DB to another host, publish 5432 on the LAN only, and switch to `sslmode=require` with server certificates and `hostssl` rules in `pg_hba.conf`. Put Grafana behind a reverse proxy with HTTPS (for example Caddy) before anyone reaches it from outside your LAN.

**Caveat:** The Sense HAT reads warm because the Pi's CPU heats it. Treat `temp_c` as a room-trend figure, not a body or clinical temperature.

**Next-step idea:** Add an MLX90614 infrared thermometer at I²C 0x5A, which doesn't clash with the Sense HAT, for a non-contact skin-temperature reading. Add a `skin_temp_c` column and a Grafana alert for readings of 38.0 °C or higher held for 10 minutes. Or reuse yesterday's MQTT stack so the Pi publishes `fall/confirmed` to Mosquitto over TLS, and a phone gets a push notification through Node-RED.

Tomorrow's project arrives around 8:00 AM Central.
