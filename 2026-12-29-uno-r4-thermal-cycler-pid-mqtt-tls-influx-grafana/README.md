# Educational Thermal-Cycler PID Controller (Arduino UNO R4 WiFi + MAX6675 → MQTT TLS → InfluxDB → Grafana)

> **Not tested on hardware** in the environment where this was written. Review and test on your own bench.
>
> **Educational only — not a certified medical device or a validated thermal cycler.** Do not use it for diagnostic PCR, sample preparation for clinical use, or any decision about a person.
>
> **Thermal and electrical safety:** the block reaches about 95 °C and can burn skin. Use a low-voltage DC heater and Peltier (12 V), never mains on the breadboard. Put a thermal fuse in series with the heater supply, heatsink the Peltier, and keep the fan running while the block is hot. The firmware cutoff at 100 °C is a backup, not a substitute for the fuse. Power the Arduino from USB or a certified isolated supply.

## Goal

Run a shortened, educational three-step temperature profile on a small aluminum block:

- Initial denaturation at 95 °C, hold 20 s after the block is within 1 °C.
- Then N cycles (default 3, 1–30) of denature 95 °C / 10 s, anneal 55 °C / 15 s, extend 72 °C / 20 s.
- Final extension at 72 °C for 30 s, then a cool hold at 15 °C for 60 s.

A **MAX6675** reads a K-type thermocouple. A PID loop drives a heater MOSFET when the output is positive and a Peltier MOSFET when it is negative, with derivative-on-measurement and conditional-integration anti-windup. The run starts only from the local START button. STOP or an MQTT `abort` turns both outputs off. Opening the lid pauses the run and turns the outputs off; closing it resumes. A missing thermocouple, a ramp that does not reach the band within 180 s, or a block at or above 100 °C stops the run.

The SSD1306 shows temperature, setpoint, step, cycle, state, and lid status. Telemetry and step events go over **MQTT over TLS 1.2** with per-device usernames, ACLs, and a retained Last Will. **Telegraf** writes **InfluxDB 2.7**, and **Grafana** is provisioned with a dashboard. A simulator exercises the stack without hardware.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Arduino UNO R4 WiFi | 1 | |
| SSD1306 OLED, I2C, 0x3C | 1 | 128x64 |
| MAX6675 module + K-type thermocouple | 1 | Thermocouple in the block |
| Small aluminum block | 1 | Drill for the thermocouple and heater |
| 12 V cartridge heater or resistor heater | 1 | Sized for the block; low voltage only |
| TEC1-12706 Peltier module | 1 | Cold side on the block, hot side on a heatsink |
| Logic-level N-MOSFETs (for example IRLZ44N) | 3 | Heater, Peltier, fan |
| 220 Ω gate resistors | 3 | |
| 10 kΩ gate pull-down resistors | 3 | Keep outputs off during reset |
| 12 V fan | 1 | On the Peltier heatsink |
| Thermal fuse, about 104–110 °C | 1 | In series with the heater supply |
| Momentary buttons | 2 | START and STOP |
| Lid switch, closed when the lid is shut | 1 | |
| Active buzzer | 1 | Optional |
| 12 V DC supply sized for the Peltier current | 1 | Common ground with the Arduino |
| Docker host | 1 | Mosquitto, Telegraf, InfluxDB, Grafana |

## Wiring

| From | To | Notes |
|---|---|---|
| MAX6675 VCC | 5 V | |
| MAX6675 GND | GND | |
| MAX6675 SCK | D13 | |
| MAX6675 CS | D10 | |
| MAX6675 SO | D12 | MISO |
| OLED VCC | 5 V | Use 3.3 V if your module requires it |
| OLED GND | GND | |
| OLED SDA | SDA | |
| OLED SCL | SCL | |
| Heater MOSFET gate | D5 through 220 Ω | 10 kΩ from gate to GND |
| Heater MOSFET drain | Heater negative | Heater positive to 12 V through the thermal fuse |
| Heater MOSFET source | GND | Common ground |
| Peltier MOSFET gate | D6 through 220 Ω | 10 kΩ from gate to GND |
| Peltier MOSFET drain | Peltier negative | Peltier positive to 12 V |
| Peltier MOSFET source | GND | |
| Fan MOSFET gate | D7 through 220 Ω | Or a logic-level fan input |
| START button | D2 and GND | INPUT_PULLUP |
| STOP button | D4 and GND | INPUT_PULLUP |
| Lid switch | D9 and GND | Closed (LOW) when the lid is shut |
| Buzzer | D8 and GND | Optional |

## Profile and commands

| Command topic | Who may publish | Payload | Effect |
|---|---|---|---|
| `lab/cycler/<id>/cmd/abort` | operator | any | Stop the run and turn outputs off |
| `lab/cycler/<id>/cmd/cycles` | operator | integer 1–30 | Set cycle count while idle |
| `lab/cycler/<id>/cmd/tunings` | operator | `kp,ki,kd` | Update PID gains |

There is no remote start. The firmware ignores a start command. The simulator accepts `cmd/start` only so the Docker demo can run by itself.

## Run it

1. Copy the templates and generate lab credentials:

```bash
cp .env.example .env
cp firmware/thermal_cycler/arduino_secrets.h.example firmware/thermal_cycler/arduino_secrets.h
# edit both files and replace every change-me value
chmod +x gen-certs.sh make-passwd.sh
./gen-certs.sh broker.lab.local 192.168.1.10
./make-passwd.sh
```

2. Paste `mosquitto/certs/ca.crt` into `arduino_secrets.h`. Set `SECRET_MQTT_HOST` to the broker hostname or IP that is in the certificate SAN.

3. Start the stack:

```bash
docker compose up -d --build
docker compose --profile sim up -d sim
```

4. Open Grafana at http://localhost:3000 and sign in with the admin user from `.env`. The dashboard **UNO R4 thermal cycler (educational)** is in the folder **Thermal cycler**.

5. Install Arduino libraries: **Adafruit MAX6675**, **Adafruit SSD1306**, **Adafruit GFX**, **ArduinoMqttClient**. Select board **Arduino UNO R4 WiFi**. Upload `firmware/thermal_cycler/thermal_cycler.ino`.

6. Close the lid and press START. Press STOP to abort.

Operator examples, from a host that trusts the lab CA:

```bash
mosquitto_pub -h broker.lab.local -p 8883 --cafile mosquitto/certs/ca.crt \
  -u operator -P "$OPERATOR_MQTT_PASSWORD" -t lab/cycler/cycler01/cmd/cycles -m 5

mosquitto_pub -h broker.lab.local -p 8883 --cafile mosquitto/certs/ca.crt \
  -u operator -P "$OPERATOR_MQTT_PASSWORD" -t lab/cycler/cycler01/cmd/abort -m 1
```

## Verify

- The simulator log prints JSON with `step`, `state`, `t`, and `sp`, and the temperature climbs toward 95 °C, then steps through 55 °C and 72 °C.
- InfluxDB has measurements `cycler` and `cycler_event`:

```bash
docker compose exec influxdb influx query --org "$INFLUX_ORG" --token "$INFLUX_TOKEN" \
  'from(bucket: "cycler") |> range(start: -1h) |> filter(fn: (r) => r._measurement == "cycler") |> last()'
```

- Grafana shows block temperature against the setpoint, heater and cooler percentages, state, cycle, and events.
- A plain MQTT connection to port 1883 fails because that listener is not enabled. An anonymous TLS connection is refused.
- On hardware: with the lid open, START does not begin a run. During a run, opening the lid sets `lid_open` and both outputs go to 0. Unplugging the thermocouple leads to `sensor_fault` after three bad reads and outputs off.
- STOP aborts a run. After an over-temperature stop, let the block cool to 90 °C or below, then press STOP to clear the latch before starting again.

## Extension idea

Add a second thermocouple on the heatsink and refuse to cool if the hot side is above a limit, then log ramp rate (°C/s) for each step so you can compare heater power settings in Grafana.

## Security notes

- No secrets are committed. Only `.env.example` and `arduino_secrets.h.example` are templates. `.env`, `arduino_secrets.h`, certificates, and the Mosquitto password file are gitignored.
- MQTT is TLS 1.2 only, with passwords and ACLs. A device can publish only its own telemetry, status, and events, and can subscribe only to its own commands. Only `operator` can publish commands.
- InfluxDB is bound to localhost. Grafana sign-up is disabled. Put Grafana behind TLS if it leaves the lab LAN.
