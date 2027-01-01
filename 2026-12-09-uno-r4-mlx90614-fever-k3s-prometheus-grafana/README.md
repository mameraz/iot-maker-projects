# Today's project: Contactless fever-screening station on your Arduino UNO R4 WiFi → MQTT over TLS → Prometheus fever alerts and Grafana on Kubernetes (k3s)


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

> Educational project only. This is not a certified medical device and must not be used for diagnosis or clinical screening.

This uses the UNO R4 WiFi, HC-SR04 and SSD1306 OLED you already have, plus one new part, an MLX90614 IR thermometer. I haven't run it on hardware.

**Goal:** You hold your forehead 2–6 cm from the station. The HC-SR04 notices you and the MLX90614 takes 10 IR samples. The OLED shows the estimated temperature, and the UNO publishes it over **MQTT on TLS** with a username and password. Mosquitto runs inside **k3s**. A small Python exporter turns the MQTT messages into **Prometheus** metrics. **PrometheusRules** fire `FeverDetected`, `HypothermiaSuspected` and `VitalsStationOffline` in Alertmanager, and a **Grafana** dashboard loads automatically through the sidecar. Compared with the Dec 4 Kubernetes project, this one adds MQTT, an exporter, alert rules, ServiceMonitors and provisioned dashboards.

## Parts
- Arduino UNO R4 WiFi. Update the WiFi module firmware to the latest version in Arduino IDE 2 (**Tools → Firmware Updater**).
- MLX90614 IR sensor, the GY-906 module (I²C address 0x5A, onboard pull-ups and regulator)
- SSD1306 OLED, I²C at 0x3C. The code assumes 128×64; for 128×32, set `OLED_H 32`.
- HC-SR04 ultrasonic sensor
- Breadboard and jumpers
- A Linux host or Raspberry Pi 4/5 running **k3s**, plus `helm`, `docker` (to build the exporter image) and `openssl`

## Wiring

| Part | Pin | UNO R4 WiFi |
|---|---|---|
| MLX90614 | VIN / GND | 5V / GND |
| MLX90614 | SDA / SCL | SDA (A4) / SCL (A5) |
| SSD1306 | VCC / GND | 5V (or 3V3) / GND |
| SSD1306 | SDA / SCL | SDA (A4) / SCL (A5), the same I²C bus |
| HC-SR04 | VCC / GND | 5V / GND |
| HC-SR04 | TRIG | D9 |
| HC-SR04 | ECHO | D10 (the UNO R4 is 5 V tolerant) |

Point the MLX90614 and the HC-SR04 the same way, mounted side by side.

## Layout
```
fever-k8s/
├── firmware/fever_station/{fever_station.ino, arduino_secrets.h}   # secrets file is gitignored
├── gen-certs.sh
├── exporter/{Dockerfile, exporter.py}
├── k8s/{mosquitto.yaml, exporter.yaml, rules.yaml, dashboard.yaml}
└── kps-values.yaml
```
`.gitignore`: `certs/`, `passwd`, `arduino_secrets.h`

## 1. Certificates (`gen-certs.sh`)
The ESP32-S3 TLS stack on the R4 may only match the hostname against **DNS** SAN entries. So the node IP goes into the certificate as both `IP:` and `DNS:`.
See [`gen-certs.sh`](gen-certs.sh).

## 2. Mosquitto on k3s (`k8s/mosquitto.yaml`)
See [`k8s/mosquitto.yaml`](k8s/mosquitto.yaml).

## 3. Exporter (`exporter/exporter.py`)
See [`exporter/exporter.py`](exporter/exporter.py).
`exporter/Dockerfile`:
See [`exporter/Dockerfile`](exporter/Dockerfile).

## 4. Exporter Deployment and ServiceMonitor (`k8s/exporter.yaml`)
See [`k8s/exporter.yaml`](k8s/exporter.yaml).

## 5. Alert rules (`k8s/rules.yaml`)
The gauges keep their last value, so each temperature alert only fires on a reading from the last 10 minutes.
See [`k8s/rules.yaml`](k8s/rules.yaml).

## 6. Grafana dashboard (`k8s/dashboard.yaml`)
See [`k8s/dashboard.yaml`](k8s/dashboard.yaml).

## 7. kube-prometheus-stack values (`kps-values.yaml`)
See [`kps-values.yaml`](kps-values.yaml).

## 8. Firmware
`firmware/fever_station/arduino_secrets.h` (gitignored; paste the whole text of `certs/ca.crt` into it):
Copy [`firmware/fever_station/arduino_secrets.h.example`](firmware/fever_station/arduino_secrets.h.example) to `firmware/fever_station/arduino_secrets.h` and fill in your values. Do not commit `firmware/fever_station/arduino_secrets.h`.
`firmware/fever_station/fever_station.ino`. Libraries from Library Manager: **ArduinoMqttClient**, **Adafruit MLX90614**, **Adafruit SSD1306**, **Adafruit GFX**. WiFiS3 ships with the board package.
See [`firmware/fever_station/fever_station.ino`](firmware/fever_station/fever_station.ino).

## Run it
1. **Install k3s and Helm** (skip if you already have them): `curl -sfL https://get.k3s.io | sh -`, then `export KUBECONFIG=/etc/rancher/k3s/k3s.yaml` (or copy it to `~/.kube/config`).
2. **Make the certificates:** `chmod +x gen-certs.sh && ./gen-certs.sh 192.168.1.50`, using your node's IP.
3. **Create the passwords and the password file:**
   ```bash
   DEVICE_PW=$(openssl rand -base64 24); EXPORTER_PW=$(openssl rand -base64 24)
   echo "Device password (put in arduino_secrets.h): $DEVICE_PW"
   docker run --rm -v "$PWD:/w" eclipse-mosquitto:2.0.20 mosquitto_passwd -c -b /w/passwd uno-r4-01 "$DEVICE_PW"
   docker run --rm -v "$PWD:/w" eclipse-mosquitto:2.0.20 mosquitto_passwd -b /w/passwd exporter "$EXPORTER_PW"
   ```
4. **Create the namespaces and secrets:**
   ```bash
   kubectl create ns vitals; kubectl create ns monitoring
   kubectl -n vitals create secret generic mosquitto-tls --from-file=certs/ca.crt --from-file=certs/server.crt --from-file=certs/server.key
   kubectl -n vitals create secret generic mosquitto-passwd --from-file=passwd=./passwd
   kubectl -n vitals create secret generic exporter-mqtt --from-literal=MQTT_USER=exporter --from-literal=MQTT_PASS="$EXPORTER_PW"
   kubectl -n monitoring create secret generic grafana-admin --from-literal=admin-user=admin --from-literal=admin-password="$(openssl rand -base64 18)"
   ```
5. **Install the monitoring stack:**
   ```bash
   helm repo add prometheus-community https://prometheus-community.github.io/helm-charts && helm repo update
   helm install kps prometheus-community/kube-prometheus-stack -n monitoring -f kps-values.yaml
   ```
6. **Build the exporter and load it into k3s:**
   ```bash
   docker build -t vitals-exporter:0.1 exporter/
   docker save vitals-exporter:0.1 | sudo k3s ctr images import -
   ```
7. **Deploy:** `kubectl apply -f k8s/mosquitto.yaml -f k8s/exporter.yaml -f k8s/rules.yaml -f k8s/dashboard.yaml`
8. **Flash the board:** fill in `arduino_secrets.h`, select **Arduino UNO R4 WiFi**, upload, and open Serial at 115200.

## Verify
- `kubectl -n vitals get pods`: both pods should be `Running`. `kubectl -n vitals logs deploy/vitals-exporter` should show `MQTT connected`.
- **Broker security checks** (run on your PC with `mosquitto-clients`):
  - This should **succeed**: `mosquitto_pub --cafile certs/ca.crt -h 192.168.1.50 -p 30883 -u uno-r4-01 -P "$DEVICE_PW" -t vitals/patient-demo/temp -m '{"device":"uno-r4-01","skin_c":36.0,"est_core_c":38.6,"dist_cm":4}'`
  - The same command without `-u`/`-P` should be **refused**.
  - Without `--cafile`, it should fail certificate verification.
  - Publishing to `vitals/other/temp` is silently dropped by the ACL, so nothing shows up for it.
- **Metrics:** `kubectl -n vitals port-forward svc/vitals-exporter 9105` then `curl -s localhost:9105/metrics | grep vitals_`
- **Prometheus:** `kubectl -n monitoring port-forward svc/kps-prometheus 9090`. Open http://localhost:9090:
  - **Status → Targets** should show `vitals-exporter` UP.
  - `vitals_est_core_temp_celsius` should return the value.
  - The fake 38.6 °C test publish should put **FeverDetected** into the firing state.
- **Alertmanager:** `kubectl -n monitoring port-forward svc/kps-alertmanager 9093`. The alert should be listed there. Unplug the UNO for about 3 minutes and **VitalsStationOffline** should fire.
- **Grafana:** go to http://<node-ip>:30300. Get the password with `kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d`. The "Fever Station (educational)" dashboard should already be there.
- **Hardware:** hold your forehead about 4 cm from the sensors. The OLED should show "Hold still..." and then a temperature. Serial prints the JSON, and a new point appears in Grafana within about 15 s.
- **Calibration:** compare 5 readings with a clinical thermometer and adjust `CORE_OFFSET_C`. Forehead IR readings vary a lot with sweat, ambient temperature and angle. That's a useful lesson on its own about why certified devices need validated algorithms.

## Security notes
- No secrets in code or git: Wi-Fi and MQTT credentials live in the gitignored `arduino_secrets.h`, and every cluster credential is a Kubernetes Secret generated with `openssl rand`.
- MQTT is TLS-only, with a private CA pinned on both the UNO and the exporter. Anonymous access is off. A per-user ACL lets the device only write to its own patient topic and the exporter only read.
- Pods run as non-root with read-only root filesystems and all Linux capabilities dropped. Secrets are mounted `0440`.
- Remaining gaps:
  - Kubernetes Secrets are only base64-encoded unless you turn on k3s `--secrets-encryption`.
  - Anyone holding the UNO can read its flash.
  - Patient identifiers in topics and labels are health data, so stick to pseudonyms like `patient-demo`. That ties into HIPAA, which your fintech frameworks book covers.

## Extension idea
**Route the alerts to your phone with an on-call style escalation.** Add an Alertmanager `receivers` entry in `kps-values.yaml` (`alertmanager.config`), using a webhook to ntfy.sh, Telegram or a Webex bot (fitting for a Cisco PM). Group by `patient`, set `repeat_interval: 30m`, and add an inhibit rule so `VitalsStationOffline` mutes `FeverDetected` for the same device. Then add a `NetworkPolicy` that only lets the exporter pod reach Mosquitto on 8883 inside the cluster, which is good material for the CISSP network-security domain.
