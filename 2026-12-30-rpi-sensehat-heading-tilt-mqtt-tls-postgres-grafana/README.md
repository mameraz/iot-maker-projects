# Sense HAT v2 Heading and Tilt Alignment Monitor (Raspberry Pi → MQTT TLS → PostgreSQL → Grafana)

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.

## Goal

Turn a **Raspberry Pi** with a **Sense HAT v2** into a bench alignment aid for a turntable, antenna rotator, or camera pan head:

- Read the magnetometer **compass heading** (0–360°) and smooth it with a circular mean, so the average does not jump across the 0/360° boundary.
- Read **pitch** and **roll**, and compute **tilt from level** from the accelerometer: `tilt = acos(az / |a|)`. A flat board reads about 0°.
- Let the **joystick** set the target heading. The middle press stores the current smoothed heading as the target. Left and right nudge the target by `NUDGE_DEG` (default 1°). Up resets the magnetic baseline. Down clears the target.
- Show the correction on the **8x8 LED matrix**. Green square: within `ALIGN_TOL_DEG` (default 3°). Amber arrow: within 15°. Red arrow: farther away. The arrow points the way to turn. Blue corners: the magnetic-field magnitude moved by at least `DISTURB_FRAC` (default 25%) from the baseline captured at startup, which usually means a nearby magnet, speaker, or steel object.
- Publish telemetry, joystick events, and a retained Last Will over **MQTT over TLS 1.2**, with a username per device and topic ACLs.
- Store readings in **PostgreSQL 16** and show them on a provisioned **Grafana** dashboard. A Python simulator exercises the stack without a Pi.

States: `no_target`, `off_target`, `aligned`, `aligned_tilted` (heading is inside tolerance but tilt is above `LEVEL_TOL_DEG`), and `disturbed`.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Raspberry Pi (3, 4, or 5) with Raspberry Pi OS | 1 | Wi-Fi or Ethernet |
| Sense HAT v2 | 1 | 8x8 LED matrix, joystick, accelerometer, gyroscope, magnetometer |
| Non-magnetic standoffs or a plastic mount | 4 | Keep steel screws and brackets away from the magnetometer if you can |
| USB power supply for the Pi | 1 | |
| Optional phone compass or known landmark | 1 | Check the heading after calibration |
| Docker host (Linux, macOS, or another Raspberry Pi) | 1 | Mosquitto TLS, PostgreSQL, ingest, Grafana |

## Wiring

The Sense HAT plugs straight onto the 40-pin GPIO header. No extra wiring is required.

| Sense HAT v2 | Raspberry Pi | Notes |
|---|---|---|
| 40-pin socket | 40-pin GPIO header | Seat it fully. Pin 1 is the 3.3 V corner. |
| I2C (on-board) | GPIO2 (SDA) and GPIO3 (SCL) | Enable I2C with `sudo raspi-config` → Interface Options → I2C |
| LED matrix, joystick, IMU | Same header | Used by the `sense-hat` library |

Mount the Pi so the Sense HAT is level and its top edge (the edge opposite the GPIO header, toward the LEDs) points along the direction you want to call "forward". Keep it away from speakers, motors, magnets, and large steel parts.

## Joystick

| Direction | Action |
|---|---|
| Middle | Set the target to the current smoothed heading |
| Left | Decrease the target by `NUDGE_DEG` |
| Right | Increase the target by `NUDGE_DEG` |
| Up | Replace the magnetic-field baseline with the current magnitude |
| Down | Clear the target |

## Run it

1. On the Docker host, copy the templates and create lab credentials:

   ```bash
   cp .env.example .env
   # Edit .env and replace every change-me value.
   chmod +x gen-certs.sh make-passwd.sh scripts/create-grafana-user.sh pi/heading_monitor.py simulator/simulate_heading.py
   BROKER_IP=192.168.1.50 ./gen-certs.sh
   ./make-passwd.sh
   ```

   Put the Docker host's LAN address in `BROKER_IP` so the certificate matches the name the Pi uses. The CA key, server key, password file, and `.env` are gitignored.

2. Start the stack, then create the read-only Grafana role:

   ```bash
   docker compose up -d --build
   ./scripts/create-grafana-user.sh
   docker compose restart grafana
   ```

3. On the Raspberry Pi, enable I2C, install the library, and calibrate the magnetometer before trusting the heading:

   ```bash
   sudo apt update
   sudo apt install -y python3-sense-hat i2c-tools
   sudo raspi-config nonint do_i2c 0
   i2cdetect -y 1
   ```

   The Sense HAT IMU should appear on the I2C bus. Calibrate the compass with the RTIMULib calibration tool that ships with the Sense HAT examples (rotate the board slowly through all orientations until the calibration is saved). Then set `DECLINATION_DEG` in the Pi environment file to your local magnetic declination if you want true north instead of magnetic north.

4. Install the monitor as a service:

   ```bash
   sudo useradd --system --home /opt/heading --shell /usr/sbin/nologin heading || true
   sudo usermod -aG i2c heading
   sudo mkdir -p /opt/heading /etc/heading
   sudo python3 -m venv /opt/heading/venv
   sudo /opt/heading/venv/bin/pip install -r pi/requirements.txt
   sudo cp pi/heading_monitor.py /opt/heading/
   sudo cp pi/pi.env.example /etc/heading/pi.env
   sudo cp mosquitto/certs/ca.crt /etc/heading/ca.crt
   sudo nano /etc/heading/pi.env   # set MQTT_HOST and MQTT_PASS; never commit this file
   sudo chown -R heading:heading /opt/heading
   sudo chown root:heading /etc/heading/pi.env /etc/heading/ca.crt
   sudo chmod 640 /etc/heading/pi.env
   sudo cp pi/heading-monitor.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now heading-monitor.service
   journalctl -u heading-monitor.service -f
   ```

5. Without hardware, run the simulator from the project folder on the Docker host:

   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   pip install paho-mqtt==2.1.0
   set -a; . ./.env; set +a
   MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_heading.py
   ```

## How to verify it works

- `docker compose ps` shows mosquitto, postgres, ingest, and grafana running.
- The simulator, or the Pi journal, prints one JSON telemetry object every publish interval.
- Grafana at `http://<docker-host>:3000` has the dashboard **Sense HAT v2 Heading and Tilt Alignment**. Sign in with `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD`.
- With the simulator, the state moves from `no_target` to `off_target`, then `aligned`, then `disturbed` while the magnetic magnitude jumps, then `aligned_tilted` while the pitch is raised.
- On the Pi, press the joystick middle button while the board is still. The matrix should turn green if the board is level. Rotate the platform: an arrow should point the way back toward the target. Bring a magnet or a steel tool near the Sense HAT: the corners should turn blue and the state should become `disturbed`.
- Check the database:

  ```bash
  docker compose exec postgres psql -U heading_app -d heading \
    -c "SELECT time, heading_avg_deg, target_deg, error_deg, tilt_deg, state FROM heading_readings ORDER BY time DESC LIMIT 5;"
  ```

- A plaintext client on port 1883 should fail, because only TLS on 8883 is enabled. A client with the wrong password should be refused. The device user cannot subscribe, and the ingest user cannot publish.

## Security basics

- No passwords, keys, or certificates are stored in the repository. Use `.env.example` and `pi/pi.env.example`, and keep the generated files out of git.
- Mosquitto listens only on 8883 with TLS 1.2, rejects anonymous clients, and applies per-user ACLs. The device may publish only its own `maker/heading/<id>/` topics.
- Grafana sign-up is disabled. Grafana reads PostgreSQL through a separate read-only role.
- PostgreSQL and the broker data stay on the Docker network, except MQTT 8883 and Grafana 3000. Do not expose Grafana to the internet without HTTPS and a strong admin password.

## Extension idea

Add a small pan servo or a stepper on the turntable and close the loop: when the state is `off_target` and the field is not disturbed, drive the motor in the direction of the arrow until the heading error is inside tolerance, and stop immediately if the state becomes `disturbed`.
