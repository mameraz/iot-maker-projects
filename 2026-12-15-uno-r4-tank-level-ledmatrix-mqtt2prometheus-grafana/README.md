# UNO R4 WiFi tank-level monitor: LED-matrix gauge, MQTT/TLS, mqtt2prometheus, Prometheus alerts, Grafana

> **Not tested on hardware.** The firmware, Compose stack and dashboard were checked against the library and tool docs but have not been run on a bench. Review and test before relying on them.

## Goal

Turn the Arduino UNO R4 WiFi, HC-SR04 and SSD1306 you already have into a **water-tank / rain-barrel / bin fill-level monitor**:

- The median of 7 HC-SR04 pings every 2 s is converted to **fill %** using the empty and full distances.
- The **on-board 12x8 LED matrix** shows a little tank that fills up. The fill blinks when the low or high alarm is on, and a blinking X means there is no echo.
- The OLED shows the level, the distance, the MQTT link state and the alarms.
- The device publishes JSON to tanks/tank01/state over **MQTT with TLS** (private CA, username and password, per-user ACLs). It also sets a retained **LWT** on tanks/tank01/status.
- **Remote config** comes over a retained MQTT message (tanks/tank01/config). You can change the empty and full distances or the alarm thresholds without reflashing.
- Messages go into Prometheus with **mqtt2prometheus**, so there's no custom ingest code. Prometheus **alert rules** cover low, high, no echo, node silent and fast-drain (leak). The **Grafana** dashboard is provisioned automatically and includes the fill rate and "hours to empty" from deriv().

## Parts

| Qty | Part |
|---|---|
| 1 | Arduino UNO R4 WiFi |
| 1 | HC-SR04 ultrasonic sensor (use a waterproof JSN-SR04T for a real tank) |
| 1 | SSD1306 128x64 I2C OLED (0x3C) |
| 1 | Breadboard + jumpers, USB-C cable |
| 1 | Docker host on the same LAN (laptop, Raspberry Pi 4/5, NAS) |

## Wiring

| HC-SR04 / OLED pin | UNO R4 WiFi pin | Note |
|---|---|---|
| HC-SR04 VCC | 5V | |
| HC-SR04 GND | GND | |
| HC-SR04 TRIG | D9 | |
| HC-SR04 ECHO | D10 | R4 I/O is 5 V tolerant, so no divider is needed |
| OLED VCC | 3.3V (or 5V if your module has a regulator) | |
| OLED GND | GND | |
| OLED SDA | SDA (A4) | |
| OLED SCL | SCL (A5) | |

Mount the sensor at the top of the tank, pointing straight down at the surface. Keep it at least 20 cm above the full level, because the HC-SR04 has a dead zone of about 2 to 20 cm.

## Files

~~~
.
├── .env.example                      # copy to .env (git-ignored)
├── .gitignore
├── setup.sh                          # private CA + broker cert, passwd, ACL
├── docker-compose.yml                # mosquitto, mqtt2prometheus, prometheus, grafana
├── mosquitto/{mosquitto.conf,acl}
├── mqtt2prometheus/config.yaml
├── prometheus/{prometheus.yml,alerts.yml}
├── grafana/provisioning/{datasources,dashboards}/  +  grafana/dashboards/tank-level.json
├── firmware/tank_level_r4/{tank_level_r4.ino,arduino_secrets.h.example}
└── simulator/{sim_tank.py,requirements.txt}
~~~

## Run it

1. **Server**
   ~~~bash
   cp .env.example .env      # set BROKER_IP to the Docker host's LAN IP, change all passwords
   ./setup.sh                # creates certs/ and mosquitto/auth/ (both git-ignored)
   docker compose up -d
   docker compose ps
   ~~~
2. **Arduino IDE / arduino-cli**
   - Install the board package "Arduino UNO R4 Boards". Update the WiFi module firmware to the latest version with the Firmware Updater, because setCACert needs a recent version.
   - Install the libraries **ArduinoMqttClient**, **ArduinoJson** (7.x), **Adafruit SSD1306** and **Adafruit GFX**. WiFiS3 and Arduino_LED_Matrix ship with the core.
   - Copy firmware/tank_level_r4/arduino_secrets.h.example to arduino_secrets.h. Fill in your Wi-Fi, BROKER_IP and MQTT_DEVICE_PASS, and paste **certs/ca.crt** into it. That's the public CA certificate only, never ca.key.
   - Upload, then open the Serial Monitor at 115200 baud.
3. **Calibrate remotely.** Measure the distance with the tank empty and full, and publish a retained config:
   ~~~bash
   set -a; . ./.env; set +a
   docker compose exec mosquitto mosquitto_pub -h localhost -p 8883 \
     --cafile /mosquitto/certs/ca.crt -u ops -P "$MQTT_OPS_PASS" \
     -t tanks/tank01/config -r -q 1 \
     -m '{"empty_cm":110,"full_cm":22,"low_pct":25,"high_pct":88}'
   ~~~
4. **No hardware yet?** Run the simulator:
   ~~~bash
   python3 -m venv .venv && . .venv/bin/activate && pip install -r simulator/requirements.txt
   set -a; . ./.env; set +a
   MQTT_PASS="$MQTT_DEVICE_PASS" python3 simulator/sim_tank.py
   ~~~

## Verify

- The Serial Monitor shows "MQTT connected", a "config: empty=… full=…" line after step 3, and a JSON line every 10 s.
- Watch the broker traffic:
  ~~~bash
  docker compose exec mosquitto mosquitto_sub -h localhost -p 8883 --cafile /mosquitto/certs/ca.crt \
    -u ops -P "$MQTT_OPS_PASS" -t 'tanks/#' -v
  ~~~
- Check the exporter: docker compose exec prometheus wget -qO- http://mqtt2prometheus:9641/metrics | grep tank_
- In Prometheus (http://127.0.0.1:9090), check Status → Targets (mqtt2prometheus should be UP) and the Alerts page. Try these queries:
  ~~~promql
  tank_level_percent
  deriv(tank_level_percent[15m]) * 3600                                   # %/hour
  tank_level_percent / (-deriv(tank_level_percent[30m]) > 0) / 3600       # hours to empty
  ~~~
- In Grafana (http://BROKER_IP:3000, admin / GRAFANA_ADMIN_PASSWORD), open IoT → "Tank level (UNO R4 WiFi)".
- **Security checks**:
  - mosquitto_pub without -u/-P is refused.
  - Publishing as tank01 to tanks/tank02/state is dropped by the ACL.
  - openssl s_client -connect BROKER_IP:8883 -CAfile certs/ca.crt returns "Verify return code: 0".
- **Alarm test**: hold your hand about 10 cm from the sensor. The level jumps toward 100 %, the matrix blinks, the OLED shows HIGH and TankLevelHigh fires after 30 s. Unplug the board and TankNodeSilent fires after about 5 minutes.

## Security notes

- There are no secrets in git: .env, certs/, mosquitto/auth/ and arduino_secrets.h are git-ignored, and only .example templates are committed.
- The broker is TLS-only on 8883 with anonymous access off. Each client has its own user, and the ACLs allow least privilege (the device can't read other tanks or write its own config).
- The device pins **your private CA** with setCACert instead of trusting any public CA. The broker certificate SAN includes BROKER_IP, so hostname verification passes.
- Prometheus is bound to 127.0.0.1. If you expose Grafana beyond your LAN, put it behind a reverse proxy with TLS.

## Extension idea

Add **Alertmanager** with an ntfy or Telegram receiver, plus a **relay or MOSFET-driven pump** on the R4. Have Node-RED (or a small rule) publish to tanks/tank01/cmd when TankLevelLow fires, so the tank refills automatically. Keep a hardware float switch as an independent overflow cut-off.
