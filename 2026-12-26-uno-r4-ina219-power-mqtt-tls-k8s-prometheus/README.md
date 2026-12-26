# Arduino UNO R4 WiFi INA219 DC Power Monitor → MQTT TLS → Kubernetes, Prometheus, Grafana

> **Not tested on hardware or on a live cluster** in the environment where this was written. Review and test on your own bench.

## Goal

Measure a **low-voltage DC load** with an **Arduino UNO R4 WiFi** and an **INA219** high-side current/power sensor: bus voltage, load voltage, shunt voltage, current, power, and energy accumulated since boot. An **SSD1306 OLED** shows the live readings, the on-board **12×8 LED matrix** shows a power bar, and a buzzer sounds on overcurrent or undervoltage.

Every 5 seconds the node publishes JSON over **MQTT TLS 1.2** (port 8883, password auth, per-device ACL, retained Last Will). Mosquitto runs in Kubernetes. A Python exporter subscribes over TLS and exposes Prometheus gauges. kube-prometheus-stack scrapes the exporter through a ServiceMonitor, evaluates alert rules, and loads a Grafana dashboard from a ConfigMap. A Python simulator can drive the stack without the Arduino.

Use this only on low-voltage DC (USB 5 V, a 12 V bench supply, a small battery or solar circuit). Do not connect the INA219 to mains.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Arduino UNO R4 WiFi | 1 | Wi-Fi and `WiFiSSLClient` |
| INA219 breakout (Adafruit or compatible) | 1 | I2C address `0x40`, 0.1 Ω shunt, about ±3.2 A |
| SSD1306 128×64 I2C OLED | 1 | Address `0x3C` |
| Active buzzer | 1 | Optional local alarm on D8 |
| Low-voltage DC supply and load | 1 set | For example a 5 V USB supply and a resistor or small fan |
| Breadboard and jumper wires | 1 set | Shared I2C bus |
| USB-C cable | 1 | Power and serial |
| Kubernetes cluster (k3s, kind, or minikube) | 1 | `kubectl`, and Docker to build the exporter and hash passwords |
| kube-prometheus-stack | 1 | Helm release name assumed to be `kube-prometheus-stack` |

## Wiring

The INA219 is wired **in series on the high side**: supply positive goes into `VIN+`, and `VIN-` goes to the load positive. Load negative returns to supply negative, which is also tied to Arduino GND.

| From | To | Notes |
|---|---|---|
| UNO R4 WiFi `3.3V` | INA219 `VCC` and SSD1306 `VCC` | Both boards accept 3.3 V |
| UNO R4 WiFi `GND` | INA219 `GND`, SSD1306 `GND`, supply negative | Common ground |
| UNO R4 WiFi `SDA` | INA219 `SDA` and SSD1306 `SDA` | Shared I2C |
| UNO R4 WiFi `SCL` | INA219 `SCL` and SSD1306 `SCL` | Shared I2C |
| DC supply `+` | INA219 `VIN+` | High-side input |
| INA219 `VIN-` | Load `+` | Current flows through the shunt |
| Load `-` | DC supply `-` | Return |
| UNO R4 WiFi `D8` | Buzzer `+` | Buzzer `-` to GND; optional |

The Qwiic connector on the UNO R4 WiFi can replace the SDA/SCL/3.3V/GND jumpers if both breakouts are Qwiic.

## Files

| Path | Purpose |
|---|---|
| `firmware/power_node/power_node.ino` | UNO R4 WiFi firmware |
| `firmware/power_node/arduino_secrets.h.example` | Wi-Fi, broker, and CA template |
| `exporter/` | MQTT TLS → Prometheus exporter and Dockerfile |
| `simulator/simulate_power.py` | Synthetic telemetry publisher |
| `k8s/` | Namespace, Mosquitto TLS, exporter, ServiceMonitor, PrometheusRule, Grafana dashboard |
| `scripts/make-secrets.sh` | Lab CA, broker cert, password file, Kubernetes Secrets |

## Run it

1. Create certificates and cluster secrets. Pass the DNS name and the node IP that the Arduino will use, so they are in the certificate SAN:

   ```bash
   chmod +x scripts/make-secrets.sh exporter/ina219_power_exporter.py simulator/simulate_power.py
   ./scripts/make-secrets.sh mosquitto 192.168.1.50
   ```

   Generated keys, the password file, and `certs/credentials.env` stay under `certs/`, which is gitignored.

2. Build the exporter image and make it available to the cluster:

   ```bash
   docker build -t ina219-power-exporter:1.0.0 exporter
   # kind:
   kind load docker-image ina219-power-exporter:1.0.0
   # k3s:
   docker save ina219-power-exporter:1.0.0 | sudo k3s ctr images import -
   ```

3. Apply the manifests:

   ```bash
   kubectl apply -f k8s/00-namespace.yaml
   kubectl apply -f k8s/
   kubectl -n iot-power rollout status deploy/mosquitto
   kubectl -n iot-power rollout status deploy/ina219-power-exporter
   ```

4. Copy `firmware/power_node/arduino_secrets.h.example` to `arduino_secrets.h`. Set Wi-Fi, set `MQTT_HOST` to the node IP, keep `MQTT_PORT` at `30883`, and copy the device password from `certs/credentials.env`. Paste `certs/ca.crt` into `MQTT_CA_CERT`.

5. In Arduino IDE, select **Arduino UNO R4 WiFi**, install the libraries listed at the top of the sketch, and upload `power_node.ino`.

6. Optional simulator, from a machine that can reach the NodePort:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt
   set -a && . ./certs/credentials.env && set +a
   MQTT_HOST=192.168.1.50 MQTT_PORT=30883 \
     MQTT_USERNAME="$device_username" MQTT_PASSWORD="$device_password" \
     MQTT_CA_CERT=./certs/ca.crt DEVICE_ID=power-uno-r4-01 \
     python3 simulator/simulate_power.py
   ```

## How to verify

- Serial Monitor at 115200 prints one JSON line about every 5 seconds, and `MQTT TLS connected` after the broker accepts the session.
- The OLED shows load voltage, current, power, and watt-hours. The LED matrix fills from the left as power rises toward 15 W.
- Put a load that draws more than 2 A, or lower `OVERCURRENT_MA`, and confirm the buzzer and the alarm border on the matrix.
- Check the exporter:

  ```bash
  kubectl -n iot-power port-forward svc/ina219-power-exporter 9108:9108
  curl -s localhost:9108/metrics | grep ina219_
  ```

  You should see `ina219_load_voltage_volts`, `ina219_current_milliamps`, `ina219_power_milliwatts`, and `ina219_energy_watt_hours` with `device="power-uno-r4-01"`.
- In Prometheus, `ina219_exporter_broker_connected` should be 1. In Grafana, the dashboard **INA219 DC power monitor** should appear if the sidecar watches ConfigMaps labeled `grafana_dashboard: "1"`.
- Stop the publisher. Within about a minute, `PowerNodeSilent` should fire, and the retained status should become `offline` if the broker delivers the Last Will.

Useful PromQL:

```promql
ina219_power_milliwatts / 1000
rate(ina219_energy_watt_hours[15m]) * 60
time() - ina219_last_message_timestamp_seconds
```

## Security basics

- No real credentials or certificates are in the repository. Use `arduino_secrets.h.example` and generate secrets with the script.
- MQTT uses TLS 1.2, username/password authentication, and an ACL so the device can publish only to `iot/power/power-uno-r4-01/#`, while the exporter can only read `iot/power/#`.
- Anonymous broker access is disabled. Broker and exporter containers drop capabilities and use a read-only root filesystem.
- Keep the NodePort on a lab network or IoT VLAN. Do not expose 30883 to the internet.

## Extension idea

Add a second INA219 on address `0x41` (solder the A0 jumper) to compare input and output power of a DC-DC converter, and publish efficiency as `power_out / power_in`.
