# ESP32 + MyoWare 2.0 EMG muscle-activity monitor (MQTT/TLS → InfluxDB 2 → Grafana)

> **Educational only. This is not a certified medical device.** Don't use it to diagnose, treat or monitor anyone.
>
> **Electrical safety (body-contact electrodes):** while electrodes are on skin, power the ESP32 **only from a battery** (USB power bank or LiPo). Never power it from a mains-connected laptop, charger or bench supply. To use the serial monitor while connected to a person, the laptop must run on battery with its charger unplugged, or go through a USB isolator. Don't place electrodes across the chest, or on broken or irritated skin.
>
> **Not tested on hardware.** This was written and checked against the library APIs, but has not been run on a bench. Review it and test it yourself.

## Goal

Measure surface EMG from one muscle (biceps or forearm flexors) with a MyoWare 2.0 sensor and an ESP32:

- Sample the sensor's **ENV** (rectified, smoothed envelope) and **RAW** outputs at **1 kHz** in a dedicated FreeRTOS task.
- Every 100 ms, compute the envelope mean and peak, the RAW RMS, and **% of maximum voluntary contraction (MVC)**, using a rest/MVC calibration stored in NVS.
- Detect contractions (reps) with hysteresis: onset at 20% MVC, release at 10% MVC. Publish the duration and peak of each one.
- Send everything over **MQTT with TLS** to Mosquitto. Telegraf writes it to **InfluxDB 2**, and a provisioned **Grafana** dashboard shows the live %MVC trace, rep count, a gauge and a contraction table.
- A Python **simulator** lets you test the whole stack without hardware.

## Parts list

| Qty | Part | Notes |
|---|---|---|
| 1 | ESP32 dev board (ESP32-WROOM-32 DevKitC or similar) | Needs GPIO34/35 (ADC1). ADC1 still works while Wi-Fi is on. |
| 1 | MyoWare 2.0 Muscle Sensor | Plus a breakout or shield that exposes +, −, ENV, RAW, REF to jumper wires |
| 3+ | Disposable snap Ag/AgCl surface electrodes | Use fresh ones each session; clean the skin with an alcohol wipe first |
| 1 | MyoWare reference cable or a third electrode lead | Goes to a bony landmark (elbow) |
| 1 | USB power bank or 3.7 V LiPo with a 3.3 V/5 V regulator | **Battery only** while electrodes are on skin |
| – | Breadboard and jumper wires | |
| 1 | Docker host (Linux, macOS, Windows WSL2 or Raspberry Pi 4/5 64-bit) | Runs Mosquitto, Telegraf, InfluxDB and Grafana |

## Wiring

| MyoWare 2.0 | ESP32 | Notes |
|---|---|---|
| + (VIN) | 3V3 | Powering the sensor at 3.3 V keeps ENV/RAW inside the ADC range |
| − (GND) | GND | |
| ENV | GPIO34 (ADC1_CH6) | Envelope, 0 V to about Vs |
| RAW | GPIO35 (ADC1_CH7) | Raw EMG centred at about Vs/2 |
| REF | not connected | |
| Mid + End electrode snaps | — | On the muscle belly, in line with the fibres |
| Reference electrode | — | On a bony area (elbow or wrist) through the reference cable |
| ESP32 USB | USB power bank | **No mains-connected supply while electrodes are attached** |

If `env_mv` sits near about 3,100 mV during maximum effort, the ESP32 ADC is saturating. Calibrate with a slightly lighter "max" contraction, or check the sensor's gain options in its datasheet.

## Files

| Path | Purpose |
|---|---|
| `firmware/emg_node/emg_node.ino` | ESP32 firmware (Arduino core 3.x, PubSubClient) |
| `firmware/emg_node/secrets.h.example` | Template for Wi-Fi/MQTT credentials and the CA certificate. Copy it to `secrets.h` (gitignored). |
| `docker-compose.yml` | Mosquitto (TLS only), InfluxDB 2.7, Telegraf 1.32, Grafana 11.3 |
| `.env.example` | Template for stack secrets. Copy it to `.env` (gitignored). |
| `mosquitto/mosquitto.conf`, `mosquitto/acl` | TLS listener on 8883, no anonymous access, per-user ACLs |
| `scripts/gen-certs.sh` | Creates a private lab CA and broker certificate in `certs/` (gitignored) |
| `scripts/make-mqtt-users.sh` | Builds the hashed `mosquitto/passwd` from `.env` |
| `telegraf/telegraf.conf` | Reads MQTT topics into the measurements `emg` and `emg_event` |
| `grafana/...` | Provisioned InfluxDB (Flux) datasource and the "EMG Muscle Activity" dashboard |
| `simulator/emg_sim.py` | Synthetic data publisher (paho-mqtt 2.x) |

## MQTT topics

| Topic | Direction | Payload |
|---|---|---|
| `emg/<id>/metrics` | device → broker, 10 Hz | `{"env_mv","env_peak_mv","raw_rms_mv","active","reps","rssi","pct_mvc"}` (`pct_mvc` appears only after calibration) |
| `emg/<id>/events` | device → broker | `{"rep","duration_ms","peak_pct"}`, one per contraction |
| `emg/<id>/status` | device → broker, retained, with LWT | `{"state","calibrated","baseline_mv","mvc_mv"}` |
| `emg/<id>/cmd` | operator → device | `calibrate` or `reset_reps` |

## Run it

1. **Secrets.** Copy the template and replace every value. Use `openssl rand -hex 32` for the Influx token.
   ~~~bash
   cp .env.example .env && nano .env
   ~~~
2. **Certificates.** Pick a hostname that resolves to your Docker host on the LAN, through a router DNS entry or a hosts record. Then run:
   ~~~bash
   ./scripts/gen-certs.sh mqtt.lab.lan
   ~~~
3. **MQTT users.**
   ~~~bash
   ./scripts/make-mqtt-users.sh
   ~~~
4. **Start the stack.**
   ~~~bash
   docker compose up -d
   docker compose logs -f mosquitto telegraf
   ~~~
5. **Test without hardware (optional).**
   ~~~bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install -r simulator/requirements.txt
   set -a; . ./.env; set +a
   MQTT_HOST=localhost python3 simulator/emg_sim.py
   ~~~
6. **Firmware.** In Arduino IDE 2, install "esp32 by Espressif Systems" (3.x) and the library **PubSubClient** by Nick O'Leary. Copy `secrets.h.example` to `secrets.h`, fill it in, and paste the contents of `certs/ca.crt` into it. `DEVICE_ID` and `MQTT_USER` must equal `MQTT_DEVICE_USER`. Select "ESP32 Dev Module" and upload **with no electrodes attached**.
7. **Switch to battery.** Unplug USB from the computer, power the board from the power bank, then attach the electrodes.
8. **Calibrate.** Press **BOOT**, or publish `calibrate` (see below). **Relax for 3 s**, then **contract as hard as is comfortable for 3 s**. The status topic changes to `calibrated`, and the values are saved to NVS so they survive a reboot.
9. Open **Grafana** at `http://<docker-host>:3000` and log in with `GRAFANA_ADMIN_*`. Go to the EMG folder and open the "EMG Muscle Activity" dashboard.

## Verify it works

~~~bash
set -a; . ./.env; set +a
# 1) Live data (about 10 messages/s on metrics):
docker compose exec mosquitto mosquitto_sub -h mosquitto -p 8883 \
  --cafile /mosquitto/certs/ca.crt -u "$MQTT_OPERATOR_USER" -P "$MQTT_OPERATOR_PASS" -t 'emg/#' -v

# 2) Trigger calibration remotely:
docker compose exec mosquitto mosquitto_pub -h mosquitto -p 8883 \
  --cafile /mosquitto/certs/ca.crt -u "$MQTT_OPERATOR_USER" -P "$MQTT_OPERATOR_PASS" \
  -t "emg/$MQTT_DEVICE_USER/cmd" -m calibrate

# 3) Data reached InfluxDB:
docker compose exec influxdb influx query --org "$INFLUX_ORG" --token "$INFLUX_TOKEN" \
  'from(bucket:"emg") |> range(start:-5m) |> filter(fn:(r)=> r._measurement=="emg" and r._field=="pct_mvc") |> last()'

# 4) Security negative test: anonymous access must be refused ("not authorised"):
docker compose exec mosquitto mosquitto_sub -h mosquitto -p 8883 --cafile /mosquitto/certs/ca.crt -t 'emg/#' -C 1
~~~

What you should see:

- The %MVC trace rises with each contraction and falls back to about 0 at rest.
- The on-board LED lights during a contraction.
- **Repetitions** increases by one each time you relax, and a row with duration and peak appears in **Contractions**.

## Security notes

- No secrets are in code. Wi-Fi, MQTT and CA settings live in `secrets.h`, and stack secrets in `.env`. Both are gitignored, and only `.example` templates are committed.
- MQTT listens on **TLS port 8883 only**. The firmware and simulator verify the broker certificate against your private CA and hostname. Anonymous access is disabled, passwords are hashed, and the ACLs restrict each device to `emg/<its-username>/...`.
- InfluxDB is published only on 127.0.0.1. Put Grafana behind HTTPS (a reverse proxy) before exposing it beyond your lab network.
- Keep lab devices on an isolated IoT VLAN or SSID. EMG data is health-related, so treat it as personal data.

## Extension idea

**Muscle-fatigue tracking.** During each contraction, buffer 256 RAW samples (1 kHz), apply a Hann window and an FFT (for example with the `arduinoFFT` library), and compute the **median frequency (MDF)**. Publish MDF with each event. Then add a Grafana panel of MDF against rep number: a falling MDF trend across sustained reps is the classic surface-EMG sign of fatigue.
