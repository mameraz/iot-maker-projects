# Arduino UNO R4 WiFi BH1750 Ambient Light Monitor → MQTT TLS → Kubernetes, Prometheus, Grafana

> **Not tested on hardware or on a live cluster** in the environment where this was written. Review and test on your own bench.

## Goal

Measure ambient illuminance with an **Arduino UNO R4 WiFi** and a **BH1750** light sensor. The node keeps a 5-sample median, classifies the level as dark, dim, indoor, bright, overcast, or daylight, and accumulates lux-hours since boot. An **SSD1306 OLED** shows the live reading, the on-board **12×8 LED matrix** shows a logarithmic lux bar, and an optional active buzzer sounds while the median stays below 50 lux.

Every 5 seconds the node publishes JSON over **MQTT TLS 1.2** (port 8883, password auth, per-device ACL, retained Last Will). Mosquitto runs in Kubernetes. A Python exporter subscribes over TLS and exposes Prometheus gauges. kube-prometheus-stack scrapes the exporter through a ServiceMonitor, evaluates alert rules, and loads a Grafana dashboard from a ConfigMap. A Python simulator can drive the stack without the Arduino.

This is a bench light logger, not a calibrated photometer. Use it to compare rooms, windows, and grow lights, not to certify lighting levels.

## Parts list

| Component | Qty | Notes |
|---|---:|---|
| Arduino UNO R4 WiFi | 1 | Wi-Fi and `WiFiSSLClient` |
| BH1750 (GY-302) ambient light module | 1 | I2C address `0x23` by default, `0x5C` if ADDR is tied HIGH |
| SSD1306 128×64 I2C OLED | 1 | Address `0x3C`. The small OLED already used with this board is fine |
| Active buzzer | 1 | Optional local low-light alarm on D8 |
| Breadboard and jumper wires | 1 set | Shared I2C bus |
| USB-C cable | 1 | Power and serial |
| Kubernetes cluster (k3s, kind, or minikube) | 1 | `kubectl`, and Docker to build the exporter and hash passwords |
| kube-prometheus-stack | 1 | Helm release name assumed to be `kube-prometheus-stack` |

## Wiring

| From | To | Notes |
|---|---|---|
| UNO R4 WiFi `3.3V` | BH1750 `VCC` and SSD1306 `VCC` | Power both modules from 3.3 V |
| UNO R4 WiFi `GND` | BH1750 `GND`, SSD1306 `GND`, buzzer `-` | Common ground |
| UNO R4 WiFi `SDA` | BH1750 `SDA` and SSD1306 `SDA` | Shared I2C |
| UNO R4 WiFi `SCL` | BH1750 `SCL` and SSD1306 `SCL` | Shared I2C |
| BH1750 `ADDR` | Leave open | Open selects `0x23`. Tie to 3.3 V only if you change `BH1750_ADDR` to `0x5C` |
| UNO R4 WiFi `D8` | Buzzer `+` | Optional. If the buzzer draws more than a GPIO should, drive it through a transistor |

Point the BH1750 window up or toward the light you care about, and keep fingers and the OLED off the sensor window. The Qwiic connector on the UNO R4 WiFi can replace the SDA/SCL/3.3V/GND jumpers if a breakout is Qwiic.

## Files

| Path | Purpose |
|---|---|
| `firmware/lux_node/lux_node.ino` | UNO R4 WiFi firmware |
| `firmware/lux_node/arduino_secrets.h.example` | Wi-Fi, broker, and CA template |
| `exporter/` | MQTT TLS → Prometheus exporter and Dockerfile |
| `simulator/simulate_lux.py` | Synthetic telemetry publisher |
| `k8s/` | Namespace, Mosquitto TLS, exporter, ServiceMonitor, PrometheusRule, Grafana dashboard |
| `scripts/make-secrets.sh` | Lab CA, broker cert, password file, Kubernetes Secrets |

## Run it

1. Create certificates and cluster secrets. Pass the DNS name and the node IP that the Arduino will use, so they are in the certificate SAN:

   ```bash
   chmod +x scripts/make-secrets.sh exporter/bh1750_lux_exporter.py simulator/simulate_lux.py
   ./scripts/make-secrets.sh mosquitto 192.168.1.50
   ```

   Generated keys, the password file, and `certs/credentials.env` stay under `certs/`, which is gitignored.

2. Build the exporter image and make it available to the cluster:

   ```bash
   docker build -t bh1750-lux-exporter:1.0.0 exporter
   # kind:
   kind load docker-image bh1750-lux-exporter:1.0.0
   # k3s:
   docker save bh1750-lux-exporter:1.0.0 | sudo k3s ctr images import -
   ```

3. Apply the manifests:

   ```bash
   kubectl apply -f k8s/00-namespace.yaml
   kubectl apply -f k8s/
   kubectl -n iot-lux rollout status deploy/mosquitto
   kubectl -n iot-lux rollout status deploy/bh1750-lux-exporter
   ```

4. Copy `firmware/lux_node/arduino_secrets.h.example` to `arduino_secrets.h`. Set Wi-Fi, set `MQTT_HOST` to the node IP, keep `MQTT_PORT` at `30884`, and copy the device password from `certs/credentials.env`. Paste `certs/ca.crt` into `MQTT_CA_CERT`.

5. In Arduino IDE, select **Arduino UNO R4 WiFi**, install the libraries listed at the top of the sketch, and upload `lux_node.ino`.

6. Optional simulator, from a machine that can reach the NodePort:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install paho-mqtt
   set -a && . ./certs/credentials.env && set +a
   MQTT_HOST=192.168.1.50 MQTT_PORT=30884 \
     MQTT_USERNAME="$device_username" MQTT_PASSWORD="$device_password" \
     MQTT_CA_CERT=./certs/ca.crt DEVICE_ID=lux-uno-r4-01 \
     python3 simulator/simulate_lux.py
   ```

## How to verify

- Serial Monitor at 115200 prints one JSON line about every 5 seconds, and `MQTT TLS connected` after the broker accepts the session.
- The OLED shows lux, the median, the category, and lux-hours. The LED matrix fills from the left on a log scale toward 100000 lux.
- Cover the sensor. Within a few seconds the median should fall below 50 lux, the OLED should show `LOW LIGHT`, and the optional buzzer should sound.
- Check the exporter:

  ```bash
  kubectl -n iot-lux port-forward svc/bh1750-lux-exporter 9108:9108
  curl -s localhost:9108/metrics | grep bh1750_
  ```

  You should see `bh1750_lux`, `bh1750_lux_median`, and `bh1750_lux_hours` with `device="lux-uno-r4-01"`.
- In Prometheus, `bh1750_exporter_broker_connected` should be 1. In Grafana, the dashboard **BH1750 ambient light monitor** should appear if the sidecar watches ConfigMaps labeled `grafana_dashboard: "1"`.
- Stop the publisher. Within about a minute, `LuxNodeSilent` should fire, and the retained status should become `offline` if the broker delivers the Last Will.
- Leave the sensor covered for about two minutes and confirm `LuxLowLight`.

Useful PromQL:

```promql
bh1750_lux_median
bh1750_lux_hours
time() - bh1750_last_message_timestamp_seconds
bh1750_category == 1
```

## Security basics

- No real credentials or certificates are in the repository. Use `arduino_secrets.h.example` and generate secrets with the script.
- MQTT uses TLS 1.2, username/password authentication, and an ACL so the device can publish only to `iot/lux/lux-uno-r4-01/#`, while the exporter can only read `iot/lux/#`.
- Anonymous broker access is disabled. Broker and exporter containers drop capabilities and use a read-only root filesystem.
- Keep the NodePort on a lab network or IoT VLAN. Do not expose 30884 to the internet.

## Extension idea

Add a second BH1750 at address `0x5C` (ADDR tied HIGH) so one sensor faces a window and the other faces the room, then alert when the indoor sensor stays dark while the window sensor reports daylight.
