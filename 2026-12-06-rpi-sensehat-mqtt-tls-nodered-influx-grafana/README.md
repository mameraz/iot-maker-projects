# Today's project: Raspberry Pi Sense HAT environment station with MQTT over TLS, Node-RED alerts, InfluxDB and Grafana in Docker Compose


> **Not tested on hardware.** This write-up was delivered as a copy-and-paste lab project and has not been run on the author's hardware.

This uses the Raspberry Pi and Sense HAT v2 you already have. I haven't run it on hardware.

**Goal:** The Pi reads temperature, humidity and pressure from the Sense HAT. It publishes them every 10 s to Mosquitto over TLS, with a username, password and per-topic rules. Node-RED writes each reading to InfluxDB and watches humidity. When humidity goes over a threshold, Node-RED sends an `alert` back to the Pi, which turns the LED matrix red. Grafana shows a dashboard that is set up automatically. Pressing the joystick in the middle sends a reading right away.

## Parts
- Raspberry Pi (3B+, 4 or 5) with Raspberry Pi OS Bookworm
- Sense HAT v2
- A Docker host on the same network. This can be a laptop, a server, or the Pi itself if it has 4 GB or more.

## Wiring
| Sense HAT | Raspberry Pi | Purpose |
|---|---|---|
| 40-pin header | Plugs straight onto GPIO 1–40 | Power and all signals |
| SDA / SCL | GPIO2 (pin 3) / GPIO3 (pin 5) | I2C sensors and LED controller |
| 5V / 3V3 / GND | Pins 2, 1, 6 | Power |

Turn on I2C first: `sudo raspi-config` → Interface Options → I2C → Enable.

## 1. Stack folder on the Docker host
```
iot-stack/
├─ .env
├─ docker-compose.yml
├─ make-certs.sh
├─ mosquitto/config/{mosquitto.conf, acl, passwd, certs/}
├─ nodered/flow.json
└─ grafana/{provisioning/datasources/influx.yml, provisioning/dashboards/provider.yml, dashboards/sensehat.json}
```

### `.env` (keep it secret: `chmod 600 .env` and add it to `.gitignore`)
Copy [`.env.example`](.env.example) to `.env` and fill in your values. Do not commit `.env`.
Fill in random values with one command:
```bash
sed -i "s/^INFLUX_PASSWORD=.*/INFLUX_PASSWORD=$(openssl rand -hex 16)/; s/^INFLUX_TOKEN=.*/INFLUX_TOKEN=$(openssl rand -hex 32)/; s/^GRAFANA_ADMIN_PASSWORD=.*/GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 12)/" .env
```

### `docker-compose.yml`
See [`docker-compose.yml`](docker-compose.yml).

### `mosquitto/config/mosquitto.conf`
See [`mosquitto/config/mosquitto.conf`](mosquitto/config/mosquitto.conf).

### `mosquitto/config/acl`
See [`mosquitto/config/acl`](mosquitto/config/acl).

### `make-certs.sh` (creates a private CA and a server certificate for the broker's IP or DNS name)
See [`make-certs.sh`](make-certs.sh).

### `nodered/flow.json` (import it in Node-RED)
See [`nodered/flow.json`](nodered/flow.json).

### `grafana/provisioning/datasources/influx.yml`
See [`grafana/provisioning/datasources/influx.yml`](grafana/provisioning/datasources/influx.yml).

### `grafana/provisioning/dashboards/provider.yml`
See [`grafana/provisioning/dashboards/provider.yml`](grafana/provisioning/dashboards/provider.yml).

### `grafana/dashboards/sensehat.json` (the bucket name `iot` is written into the queries)
See [`grafana/dashboards/sensehat.json`](grafana/dashboards/sensehat.json).

## 2. Raspberry Pi publisher

### `~/iot/sensehat_mqtt.py`
See [`pi/sensehat_mqtt.py`](pi/sensehat_mqtt.py).

### `~/iot/pi.env` (`chmod 600`)
Copy [`pi/pi.env.example`](pi/pi.env.example) to `pi/pi.env` and fill in your values. Do not commit `pi/pi.env`.

### `/etc/systemd/system/sensehat-mqtt.service`
See [`pi/sensehat-mqtt.service`](pi/sensehat-mqtt.service).
(If your username isn't `pi`, change `User=` and the paths.)

## 3. Run it step by step
1. **Certificates (Docker host):** `chmod +x make-certs.sh && ./make-certs.sh 192.168.1.50`. Use your host's real IP or DNS name.
2. **MQTT users (Docker host):** create both. You'll be asked for each password.
   ```bash
   docker run --rm -it -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 mosquitto_passwd -c /mosquitto/config/passwd pi1
   docker run --rm -it -v "$PWD/mosquitto/config:/mosquitto/config" eclipse-mosquitto:2 mosquitto_passwd /mosquitto/config/passwd nodered
   sudo chown -R 1883:1883 mosquitto/config
   sudo chmod 600 mosquitto/config/passwd mosquitto/config/acl
```
3. **Start the stack:** `docker compose up -d && docker compose logs -f mosquitto`. You should see `Opening ipv4 listen socket on port 8883`.
4. **Node-RED:** open http://localhost:1880 → menu → Import → paste `flow.json`. Double-click the **mosquitto** broker node → Security tab → enter the `nodered` user and password → Deploy. (Node-RED only listens on localhost. If the stack is on another machine, use `ssh -L 1880:localhost:1880 host`, and set `adminAuth` in `/data/settings.js` before you open it up any further.)
5. **Pi setup:**
   ```bash
   sudo apt update && sudo apt install -y sense-hat python3-venv
   mkdir -p ~/iot && cd ~/iot
   python3 -m venv --system-site-packages venv      # keeps the apt sense_hat module
   ./venv/bin/pip install "paho-mqtt>=2,<3"          # Bookworm's apt paho is 1.6 and doesn't support VERSION2
   scp user@192.168.1.50:~/iot-stack/mosquitto/config/certs/ca.crt ~/iot/ca.crt
```
   Then save `sensehat_mqtt.py` and `pi.env`, and run `chmod 600 pi.env`.
6. **Test it in the foreground:** `set -a; . ~/iot/pi.env; set +a; ~/iot/venv/bin/python ~/iot/sensehat_mqtt.py`
7. **Run it as a service:** `sudo systemctl daemon-reload && sudo systemctl enable --now sensehat-mqtt && journalctl -u sensehat-mqtt -f`

## 4. Check that it works
- **Pi log:** shows `connected to broker`, then `publish rc=0 {...}` every 10 s, and the LED matrix is green.
- **TLS and rules (from a laptop with mosquitto-clients):**
  `mosquitto_sub -h 192.168.1.50 -p 8883 --cafile ca.crt -u nodered -P '<pw>' -t 'home/#' -v` should show readings. With no `-u`/`-P` it should be refused, and the `pi1` user should get nothing on `home/#` because the rules only allow its own topics.
- **Node-RED debug sidebar:** shows `204` for each write. A 401 means the token is wrong.
- **InfluxDB:**
  ```bash
  docker compose exec influxdb influx query --org lab --token "$(grep ^INFLUX_TOKEN .env | cut -d= -f2)" \
    'from(bucket:"iot") |> range(start:-5m) |> filter(fn:(r)=>r._measurement=="env") |> last()'
```
- **Grafana:** open http://localhost:3000 (user `admin`, password from `.env`) → Dashboards → IoT → *Sense HAT Environment*. All three panels should be filling in.
- **Alert loop:** breathe gently on the Sense HAT, or set `HUMIDITY_MAX=30` and run `docker compose up -d nodered`. Node-RED logs `pi1 humidity …% -> ALERT` and the matrix turns red. It goes back to green 2 points below the threshold.
- **Joystick:** press the middle. The matrix flashes blue and a reading goes out right away.

## Security notes
- No secrets are written into the code. Everything comes from `.env` or `pi.env`, both `chmod 600`.
- MQTT from the network only works over TLS on port 8883, with users and per-topic rules. Anonymous access is off.
- InfluxDB, Node-RED and Grafana only listen on 127.0.0.1. Use an SSH tunnel or a reverse proxy with TLS to reach them from elsewhere.
- Keep `ca.key` offline after you've made the certificates. Make a separate user and rules line for each extra device.

## Extension idea
Turn on two-way certificate checks (mTLS): add `require_certificate true` and `use_identity_as_username true` to the 8883 listener, issue each Pi its own client certificate from your CA, and pass `certfile` and `keyfile` to `tls_set()`. Then the device passwords aren't needed, and you can block one device by revoking its certificate. That's a nice zero-trust demo for your Cisco and IAM work.
