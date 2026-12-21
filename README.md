# IoT maker projects

Copy-and-paste IoT lab projects collected for Mario Meraz: Arduino, Raspberry Pi, and ESP32 sensor pipelines, plus Docker, Grafana, InfluxDB, MQTT, Kubernetes/Prometheus, and educational telemedicine examples.

**None of the firmware or stack projects below have been run on hardware in the environment where they were written.** Treat every sketch, compose file, and dashboard as a starting point to review and test on your own bench.

## Projects

| Date | Hardware | Stack | Folder |
|---|---|---|---|
| 2026-12-02 | ESP32 + DHT22 | MQTT (Mosquitto) → Telegraf → InfluxDB → Grafana, Docker Compose | [2026-12-02-esp32-dht22-mqtt-influx-grafana/](2026-12-02-esp32-dht22-mqtt-influx-grafana/) |
| 2026-12-03 | Raspberry Pi + Sense HAT v2 | Fall-detection monitor, TimescaleDB + Grafana *(telemedicine — educational only)* | [2026-12-03-rpi-sensehat-fall-detection-timescale-grafana/](2026-12-03-rpi-sensehat-fall-detection-timescale-grafana/) |
| 2026-12-03 | Arduino UNO R4 WiFi + SSD1306 OLED (0x3C) + HC-SR04 | Distance display sketch (TRIG D9, ECHO D10) | [2026-12-03-uno-r4-oled-hcsr04/](2026-12-03-uno-r4-oled-hcsr04/) |
| 2026-12-04 | Arduino UNO R4 WiFi + HC-SR04 + SSD1306 | Prometheus `/metrics`, kube-prometheus-stack, Grafana dashboard | [2026-12-04-uno-r4-distance-prometheus-k8s/](2026-12-04-uno-r4-distance-prometheus-k8s/) |
| 2026-12-05 | ESP32 + MAX30102 | MQTT over TLS, MongoDB time-series, Python ingest, Docker Compose *(telemedicine — educational only)* | [2026-12-05-esp32-max30102-mqtt-tls-mongodb/](2026-12-05-esp32-max30102-mqtt-tls-mongodb/) |
| 2026-12-06 | Raspberry Pi + Sense HAT v2 | MQTT over TLS, Node-RED alerts, InfluxDB, Grafana provisioning | [2026-12-06-rpi-sensehat-mqtt-tls-nodered-influx-grafana/](2026-12-06-rpi-sensehat-mqtt-tls-nodered-influx-grafana/) |
| 2026-12-07 | ESP32 + AD8232 ECG | Single-lead ECG at 250 Hz, MQTT over TLS, MongoDB time-series, heart-rate alerts, simulator *(telemedicine — educational only)* | [2026-12-07-esp32-ad8232-ecg-mqtt-tls-mongodb/](2026-12-07-esp32-ad8232-ecg-mqtt-tls-mongodb/) |
| 2026-12-08 | ESP32 + BME280 | Deep-sleep sensor node, MQTT over TLS, HTTPS OTA updates, TimescaleDB + Grafana, Docker Compose | [2026-12-08-esp32-deepsleep-ota-mqtt-tls-timescale-grafana/](2026-12-08-esp32-deepsleep-ota-mqtt-tls-timescale-grafana/) |
| 2026-12-09 | Arduino UNO R4 WiFi + MLX90614 + SSD1306 + HC-SR04 | Contactless fever-screening station, MQTT over TLS, Prometheus exporter and alerts, Grafana on k3s *(telemedicine — educational only)* | [2026-12-09-uno-r4-mlx90614-fever-k3s-prometheus-grafana/](2026-12-09-uno-r4-mlx90614-fever-k3s-prometheus-grafana/) |
| 2026-12-10 | Raspberry Pi + Sense HAT v2 + ADS1115 + Grove GSR | Skin-response (EDA/GSR) logger with SCR detection and joystick markers, PostgreSQL 16 over TLS, Grafana, Docker Compose *(biomedicine — educational only)* | [2026-12-10-rpi-sensehat-gsr-eda-postgres-grafana/](2026-12-10-rpi-sensehat-gsr-eda-postgres-grafana/) |
| 2026-12-11 | ESP32 + Sensirion SCD41 CO₂ + 3 LEDs | CO₂ ventilation monitor, MQTT over TLS with ACLs and LWT, Telegraf → InfluxDB 2, Grafana dashboard plus provisioned alert rules and Telegram contact point, Docker Compose | [2026-12-11-esp32-scd41-co2-mqtt-tls-influx-grafana-alerts/](2026-12-11-esp32-scd41-co2-mqtt-tls-influx-grafana-alerts/) |
| 2026-12-12 | Arduino UNO R4 WiFi + DS18B20 + SSD1306 + MOSFET heater | DIY 37 °C lab incubator: PID with anti-windup and safety states, MQTT over TLS with ACLs and remote setpoint/tunings, TimescaleDB hypertable + continuous aggregate, Grafana tuning dashboard, Python simulator, Docker Compose *(biomedicine — educational only)* | [2026-12-12-uno-r4-incubator-pid-mqtt-tls-timescale-grafana/](2026-12-12-uno-r4-incubator-pid-mqtt-tls-timescale-grafana/) |
| 2026-12-13 | Raspberry Pi + Sense HAT v2 | Environment + colour/light Prometheus exporter served over mutual TLS, scraped from kube-prometheus-stack on Kubernetes through a selector-less Service/Endpoints + ServiceMonitor, with PrometheusRule alerts and a ConfigMap-provisioned Grafana dashboard (not tested on hardware) | [2026-12-13-rpi-sensehat-colour-mtls-exporter-k8s-prometheus/](2026-12-13-rpi-sensehat-colour-mtls-exporter-k8s-prometheus/) |
| 2026-12-14 | ESP32 + MyoWare 2.0 EMG sensor | Surface-EMG muscle-activity monitor: 1 kHz sampling in a FreeRTOS task, %MVC calibration in NVS, contraction/rep detection, MQTT over TLS with ACLs and LWT, Telegraf → InfluxDB 2, provisioned Grafana dashboard, Python simulator, Docker Compose *(biomedicine — educational only)* | [2026-12-14-esp32-myoware-emg-mqtt-tls-influx-grafana/](2026-12-14-esp32-myoware-emg-mqtt-tls-influx-grafana/) |
| 2026-12-15 | Arduino UNO R4 WiFi + HC-SR04 + SSD1306 + on-board 12x8 LED matrix | Tank/bin fill-level monitor over MQTT TLS with ACLs, LWT and retained remote config, ingested by mqtt2prometheus into Prometheus with alert rules (low/high/no-echo/silent/leak) and a provisioned Grafana dashboard, plus simulator, Docker Compose (not tested on hardware) | [2026-12-15-uno-r4-tank-level-ledmatrix-mqtt2prometheus-grafana/](2026-12-15-uno-r4-tank-level-ledmatrix-mqtt2prometheus-grafana/) |
| 2026-12-16 | Raspberry Pi + Sense HAT v2 | Contact-free respiration-rate and apnea monitor (IMU tilt, biquad band-pass, PCA, hysteresis breath detector, LED-matrix breathing bar) over MQTT TLS with per-device ACLs and LWT, Telegraf → InfluxDB 2 → provisioned Grafana dashboard, plus built-in simulator (Docker Compose; educational only, not a medical device; not tested on hardware) | [2026-12-16-rpi-sensehat-respiration-apnea-mqtt-tls-influx-grafana/](2026-12-16-rpi-sensehat-respiration-apnea-mqtt-tls-influx-grafana/) |
| 2026-12-17 | ESP32 + capacitive soil-moisture sensor + float switch + MOSFET pump | Self-watering irrigation controller with on-device safety interlocks (float switch, per-pulse cap, soak time, daily pump budget), MQTT over TLS with per-device ACLs, LWT and retained remote config, Telegraf → InfluxDB 2 with an hourly Flux downsampling task, provisioned Grafana dashboard, Python simulator, Docker Compose (not tested on hardware) | [2026-12-17-esp32-soil-irrigation-mqtt-tls-influx-grafana/](2026-12-17-esp32-soil-irrigation-mqtt-tls-influx-grafana/) |
| 2026-12-18 | Arduino UNO R4 WiFi + A4988/TMC2209 stepper + HX711 load cell + SSD1306 OLED | Benchtop syringe/peristaltic dosing prototype with closed-loop gravimetric verification, NC fail-safe E-stop & endstop interlocks, MQTT over TLS with per-device ACLs and LWT, Python TLS ingest → TimescaleDB (hypertable + 1-min continuous aggregate + fault audit table) → provisioned Grafana dashboard & alert rules, plus Python simulator, Docker Compose (biomedicine — educational only, not a certified medical device; not tested on hardware) | [2026-12-18-uno-r4-syringe-dosing-gravimetric-timescale-grafana/](2026-12-18-uno-r4-syringe-dosing-gravimetric-timescale-grafana/) |
| 2026-12-19 | Raspberry Pi + Sense HAT v2 | Server-rack / home-lab environmental & physical tamper monitor (TCS34725 door-open light, IMU shock/tilt, 8x8 LED matrix, joystick ack), MQTT over TLS 1.2+ with per-device ACLs, LWT & HMAC-SHA256 payload envelopes, Node-RED HMAC verification & excursion alerting → MongoDB 7 native Time-Series (30-day TTL) + audit collections, plus Python simulator, Docker Compose (not tested on hardware) | [2026-12-19-rpi-sensehat-rack-tamper-nodered-mongodb/](2026-12-19-rpi-sensehat-rack-tamper-nodered-mongodb/) |
| 2026-12-20 | ESP32 + ADS1115 EDA/GSR | 1 Hz skin-conductance telemetry, MQTT over TLS, PostgreSQL, SCR detection, Grafana, Docker Compose *(biomedicine — educational only)* | [2026-12-20-esp32-eda-gsr-ads1115-mqtt-tls-postgres-grafana/](2026-12-20-esp32-eda-gsr-ads1115-mqtt-tls-postgres-grafana/) |
| 2026-12-21 | Raspberry Pi (optional Sense HAT v2 status LEDs) | Fleet health monitor (CPU temp, load, memory, disk, uptime, throttle flags) over MQTT TLS 1.2 with per-device ACLs, LWT and topic-derived identity, Telegraf → InfluxDB 2.7 (30-day retention) → provisioned Grafana dashboard, Docker Compose (not tested on hardware) | [2026-12-21-docker-pi-health-mqtt-tls-telegraf-influx-grafana/](2026-12-21-docker-pi-health-mqtt-tls-telegraf-influx-grafana/) |

Telemedicine and biomedicine projects (the Sense HAT fall-detection monitor, the ESP32 pulse/SpO2 stack, the ESP32 AD8232 ECG monitor, the UNO R4 fever-screening station, the Raspberry Pi EDA/GSR logger, the UNO R4 lab incubator controller, the ESP32 MyoWare EMG monitor, the Raspberry Pi Sense HAT respiration/apnea monitor, the UNO R4 benchtop syringe dosing prototype and the ESP32 ADS1115 EDA/GSR monitor) are **for learning only**. They are not certified medical devices and must not be used to diagnose or monitor anyone for real.

## Extras

| Item | Folder |
|---|---|
| WhatsApp Group Member Exporter (Chrome extension) | [extras/whatsapp-group-exporter/](extras/whatsapp-group-exporter/) |

## Secrets

Secret files are shipped only as templates (`.env.example`, `secrets.h.example`, `arduino_secrets.h.example`, `pi.env.example`, `eda.env.example`) with placeholder values. Copy them to the real names (which are gitignored), then fill in your own Wi-Fi, broker, and database credentials. Never commit `.env`, `secrets.h`, `arduino_secrets.h`, `pi.env`, `eda.env`, `certs/`, `*.key`, or Mosquitto `passwd` files.

Keep lab devices on an isolated IoT VLAN or SSID where you can. Plain HTTP Basic auth and MQTT without TLS are only for a closed lab network.

## License

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 Mario Meraz.
