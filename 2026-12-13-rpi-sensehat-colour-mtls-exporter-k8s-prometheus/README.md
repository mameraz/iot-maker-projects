# Raspberry Pi Sense HAT v2 light & environment exporter → Prometheus on Kubernetes (mTLS)

> **Not tested on hardware.** The exporter was run in simulate mode with a real mTLS handshake (scrape with client cert succeeds, scrape without it is refused). The Sense HAT code paths, the systemd unit and the Kubernetes manifests were checked for syntax but not run on a Pi or a cluster.

**Category:** Raspberry Pi + Kubernetes/Prometheus (non-medical day, after the Dec 12 biomedicine incubator).

## Goal

Turn the Sense HAT v2 into a native Prometheus target, including its **colour/light sensor** (new on v2), and scrape it from **kube-prometheus-stack** running in Kubernetes (k3s, minikube or any cluster on your LAN). The Pi sits outside the cluster, so a selector-less Service plus manual Endpoints wire it into a **ServiceMonitor**. The scrape uses **mutual TLS**: only Prometheus, holding a client cert signed by your private lab CA, can read the metrics. **PrometheusRules** alert on exporter down, stale sensors, high humidity, fast pressure drops and colour-sensor saturation. A **Grafana dashboard** is provisioned automatically from a ConfigMap. The joystick counts presses (middle press toggles the status LED), and the status pixel turns off in a dark room so it doesn't light up a bedroom.

## Parts

| Qty | Part | Notes |
|---|---|---|
| 1 | Raspberry Pi 4/5 (or 3B+) running Raspberry Pi OS Bookworm | Your existing Pi |
| 1 | Raspberry Pi Sense HAT **v2** | The v1 has no colour sensor; the exporter exits on a v1 |
| 1 | Official PSU + microSD | |
| 1 | (Optional) 40-pin GPIO extension cable or standoffs | Moves the HAT away from CPU heat for truer temperature |
| — | Kubernetes cluster that can reach the Pi's LAN IP | k3s on a mini-PC, minikube on a LAN host, etc. |
| — | `kubectl`, `helm` 3, `openssl` on your workstation | |

## Wiring

The Sense HAT plugs straight onto the 40-pin header. No jumper wires.

| Sense HAT function | Pi pin(s) | Bus / address |
|---|---|---|
| Power | 3V3 (pin 1), 5V (pins 2/4), GND | — |
| HTS221 humidity + temperature | SDA GPIO2 (pin 3), SCL GPIO3 (pin 5) | I²C-1, 0x5F |
| LPS25H/LPS22HB pressure | GPIO2/3 | I²C-1, 0x5C |
| LSM9DS1 IMU (unused here) | GPIO2/3 | I²C-1, 0x1C / 0x6A |
| Colour sensor (v2) | GPIO2/3 | I²C-1 (0x29 or 0x39 depending on revision) |
| LED matrix + joystick (ATtiny88) | GPIO2/3 (+ joystick interrupt line) | I²C-1, 0x46 |
| ID EEPROM | ID_SD/ID_SC (pins 27/28) | auto-detected HAT overlay |

| Network flow | From → To | Port |
|---|---|---|
| Prometheus scrape (mTLS) | Cluster nodes / pod network → Pi | TCP 9105 |
| Grafana / Prometheus UI | Your laptop → cluster (port-forward) | 3000 / 9090 |

## Files

~~~text
pi/sensehat_exporter.py            exporter (prometheus_client, TLS + required client cert)
pi/requirements.txt
pi/sensehat-exporter.env.example   config template (paths and tuning only, no secrets)
pi/sensehat-exporter.service       hardened systemd unit
pi/install.sh                      installer for Raspberry Pi OS
scripts/gen-certs.sh               lab CA + server cert (Pi) + client cert (Prometheus)
helm/kube-prometheus-stack-values.yaml
k8s/sensehat-external-service.yaml selector-less Service + Endpoints → Pi
k8s/servicemonitor.yaml            https scrape with tlsConfig from a Secret
k8s/prometheusrule.yaml            recording rule + 6 alerts
k8s/grafana-dashboard-configmap.yaml
grafana/sensehat-dashboard.json    same dashboard for manual import
~~~

## Run it

### 1. Prepare the Pi

~~~bash
sudo raspi-config nonint do_i2c 0      # enable I2C
sudo apt-get install -y i2c-tools sense-hat
i2cdetect -y 1                          # expect 0x1c 0x46 0x5c 0x5f 0x6a + colour sensor
python3 -c "from sense_hat import SenseHat; s=SenseHat(); print(s.colour.colour_raw, s.get_pressure())"
~~~

### 2. Generate certificates (on your workstation)

~~~bash
./scripts/gen-certs.sh 192.168.1.50     # your Pi's LAN IP; output goes to ./certs (gitignored)
~~~

### 3. Install the exporter on the Pi

~~~bash
scp -r pi certs/ca.crt certs/server.crt certs/server.key pi@192.168.1.50:~/sensehat/
ssh pi@192.168.1.50
cd ~/sensehat/pi && sudo ./install.sh
sudo install -m 0644 -g sensehat ../ca.crt ../server.crt /etc/sensehat-exporter/tls/
sudo install -m 0640 -g sensehat ../server.key /etc/sensehat-exporter/tls/
rm ../server.key                                           # don't leave key copies around
sudo systemctl enable --now sensehat-exporter
journalctl -u sensehat-exporter -f                          # expect "mTLS" and "Listening on 0.0.0.0:9105"
# Allow only your cluster subnet to reach the port (example with ufw):
sudo ufw allow from 192.168.1.0/24 to any port 9105 proto tcp
~~~

No Pi handy? Test on any laptop in simulate mode:

~~~bash
python3 -m venv .venv && .venv/bin/pip install -r pi/requirements.txt
SENSEHAT_SIMULATE=1 ALLOW_PLAINTEXT=1 EXPORTER_ADDR=127.0.0.1 .venv/bin/python pi/sensehat_exporter.py
curl -s localhost:9105/metrics | grep ^sensehat_
~~~

### 4. Install kube-prometheus-stack

~~~bash
kubectl create namespace monitoring
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$(openssl rand -base64 24)"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring -f helm/kube-prometheus-stack-values.yaml
~~~

### 5. Give Prometheus its client cert and point it at the Pi

~~~bash
kubectl -n monitoring create secret generic sensehat-scrape-tls \
  --from-file=ca.crt=certs/ca.crt \
  --from-file=tls.crt=certs/client.crt \
  --from-file=tls.key=certs/client.key
# edit the Pi IP in k8s/sensehat-external-service.yaml, then:
kubectl apply -f k8s/
~~~

## Verify it works

1. **mTLS on the Pi:** with the client cert the scrape works, without it the TLS handshake fails:
   ~~~bash
   curl --cacert certs/ca.crt --cert certs/client.crt --key certs/client.key \
     --resolve sensehat-exporter:9105:192.168.1.50 https://sensehat-exporter:9105/metrics | grep ^sensehat_
   curl --cacert certs/ca.crt --resolve sensehat-exporter:9105:192.168.1.50 https://sensehat-exporter:9105/metrics   # must fail
   ~~~
2. **Prometheus target:** `kubectl -n monitoring port-forward svc/kps-kube-prometheus-stack-prometheus 9090`, open http://localhost:9090/targets and look for `serviceMonitor/monitoring/sensehat-exporter/0` = UP. Query `sensehat_colour_ratio` and cover the sensor with your hand: all four channels should drop.
3. **Grafana:** `kubectl -n monitoring port-forward svc/kps-grafana 3000:80`, sign in with the `grafana-admin` secret (`kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d`), and open **Sense HAT v2 - Environment & Light**.
4. **Alerts:** `sudo systemctl stop sensehat-exporter` → `SenseHatExporterDown` goes Pending, then Firing after 2 min (Prometheus → Alerts). Breathe on the HAT for a while to push humidity up. Shine a phone torch into the colour sensor at gain 60 to trip `SenseHatColourSaturated`.
5. **Joystick:** press a few directions, then check `sensehat_joystick_presses_total`. A middle press toggles the status pixel.

Service names depend on your Helm release name (`kps` here); `kubectl -n monitoring get svc` shows them.

## Security notes

- No secrets in the repo: `certs/`, `*.key`, `*.crt` and real `*.env` files are gitignored. The Grafana admin password lives only in a Kubernetes Secret.
- The exporter refuses to start without TLS unless `ALLOW_PLAINTEXT=1` is set for local tests. With `TLS_CLIENT_CA_FILE` set, it requires a client certificate.
- It runs under a dedicated system user with a hardened unit (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`). Only the device groups it needs are added.
- Firewall port 9105 to the cluster subnet. Keep `ca.key` offline and rotate the server/client certs before their 397 days run out.

## Extension idea

Estimate **correlated colour temperature (CCT)** from the RGB ratios (McCamy's approximation via CIE xy) and export `sensehat_cct_kelvin`. Then add a "circadian lighting" alert that fires when the room is lit with cold (> 5000 K) light after 21:00 local time. Use `hour()` with a timezone offset in PromQL, or the time-window settings in Alertmanager.
