# Today's project: Arduino UNO R4 WiFi distance monitor, scraped by Prometheus on Kubernetes


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

This uses the UNO R4 WiFi, HC-SR04 and SSD1306 OLED you already have on your breadboard. I haven't run it on hardware.

**Goal:** The UNO R4 WiFi measures distance with the HC-SR04 and shows it on the OLED. It also serves a Prometheus `/metrics` endpoint, protected with HTTP Basic auth. Prometheus (kube-prometheus-stack on any Kubernetes, such as k3s, kind or minikube) scrapes that endpoint. Grafana graphs the data, and Prometheus raises alerts when something is too close or the device goes offline. Real uses include a water tank level, a parking spot, or a door-occupancy sensor.

## Parts
- Arduino UNO R4 WiFi
- HC-SR04 ultrasonic sensor
- SSD1306 128×64 I2C OLED (address 0x3C)
- Breadboard and jumper wires
- A Kubernetes cluster on the same LAN with `kubectl` and `helm` (k3s on a Pi works well)

## Wiring
| Module | Pin | UNO R4 WiFi |
|---|---|---|
| HC-SR04 | VCC | 5V |
| HC-SR04 | GND | GND |
| HC-SR04 | TRIG | D9 |
| HC-SR04 | ECHO | D10 (the R4 uses 5V logic, so no level shifter is needed) |
| OLED | VCC | 3.3V or 5V (check your module) |
| OLED | GND | GND |
| OLED | SDA | SDA (A4) |
| OLED | SCL | SCL (A5) |

## 1) Firmware

Install these in the Arduino IDE Library Manager: **Adafruit SSD1306** and **Adafruit GFX**. `WiFiS3` comes with the UNO R4 board package.

Generate the Basic auth token on your computer. Use a long random password:

```bash
printf 'prom:CHANGE_ME_long_random' | base64
```

**arduino_secrets.h** goes in a separate tab. Keep it out of git by adding it to `.gitignore`.

Copy [`firmware/distance_metrics/arduino_secrets.h.example`](firmware/distance_metrics/arduino_secrets.h.example) to `firmware/distance_metrics/arduino_secrets.h` and fill in your values. Do not commit `firmware/distance_metrics/arduino_secrets.h`.

**distance_metrics.ino**

See [`firmware/distance_metrics/distance_metrics.ino`](firmware/distance_metrics/distance_metrics.ino).

**Before moving on, test it from your laptop:**

```bash
curl -u 'prom:CHANGE_ME_long_random' http://<ARDUINO_IP>:9100/metrics   # 200 + metrics
curl -i http://<ARDUINO_IP>:9100/metrics                                # 401
```

It helps to give the Arduino a DHCP reservation on your router so its IP stays the same.

## 2) Kubernetes: secrets first (nothing hard-coded)

```bash
kubectl create namespace monitoring
kubectl -n monitoring create secret generic arduino-scrape-auth \
  --from-literal=password='CHANGE_ME_long_random'
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$(openssl rand -base64 24)"
```

## 3) values.yaml (kube-prometheus-stack)

See [`values.yaml`](values.yaml).

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm install kps prometheus-community/kube-prometheus-stack -n monitoring -f values.yaml
kubectl -n monitoring get pods -w
```

## 4) Alert rules (PrometheusRule)

**arduino-rules.yaml**

See [`arduino-rules.yaml`](arduino-rules.yaml).

## 5) Grafana dashboard (auto-loaded by the sidecar)

**arduino-dashboard.yaml**

See [`arduino-dashboard.yaml`](arduino-dashboard.yaml).

```bash
kubectl apply -f arduino-rules.yaml -f arduino-dashboard.yaml
```

## Run steps
1. Wire the parts, add `arduino_secrets.h`, and flash the sketch. Open Serial Monitor at 115200 and note the IP.
2. Check the endpoint with both `curl` tests above (one should return 200, the other 401).
3. Create the two Kubernetes secrets, set the Arduino IP in `values.yaml`, and run `helm install`.
4. Apply the rules and dashboard manifests.
5. Port-forward and open the UIs. Run `kubectl -n monitoring get svc` if the names differ.

```bash
kubectl -n monitoring port-forward svc/kps-prometheus 9090:9090 &
kubectl -n monitoring port-forward svc/kps-grafana 3000:80 &
kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d; echo
```

## How to check it works
- **Prometheus → Status → Targets:** `arduino-r4-distance` shows **UP**. If you see `401`, the password in the Kubernetes secret doesn't match the base64 token. If you see `context deadline exceeded`, the cluster can't reach the Arduino's LAN IP.
- **Prometheus query:** `iot_distance_cm` changes as you move your hand in front of the sensor.
- **Grafana:** Open the "Arduino R4 Distance" dashboard (http://localhost:3000). It updates every 15 s.
- **Alerts:** Hold your hand within 10 cm for more than 30 s, and **Alerts** shows `ObjectTooClose` firing. Unplug the Arduino for 2 minutes and `ArduinoDistanceSensorDown` fires.

## Security notes
- The Wi-Fi and scrape credentials live only in `arduino_secrets.h` (gitignored) and in Kubernetes Secrets. None are in the YAML or the sketch.
- Basic auth over plain HTTP only discourages casual access, because the credentials aren't encrypted. Keep the Arduino on an isolated IoT VLAN or SSID, and allow port 9100 only from the cluster nodes on your firewall.
- Grafana's admin password comes from a Secret, so the chart's default isn't used.

## Extension idea
Turn it into a **water tank level gauge**: mount the sensor at the top of a tank and add a Prometheus recording rule such as `tank_fill_percent = 100 * (TANK_DEPTH_CM - iot_distance_cm) / TANK_DEPTH_CM`. Then route a "below 20%" alert through Alertmanager to Telegram or email. To add more sensors, switch `static_configs` to `file_sd_configs`.
