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

Telemedicine projects (the Sense HAT fall-detection monitor and the ESP32 pulse/SpO2 stack) are **for learning only**. They are not certified medical devices and must not be used to diagnose or monitor anyone for real.

## Extras

| Item | Folder |
|---|---|
| WhatsApp Group Member Exporter (Chrome extension) | [extras/whatsapp-group-exporter/](extras/whatsapp-group-exporter/) |

## Secrets

Secret files are shipped only as templates (`.env.example`, `secrets.h.example`, `arduino_secrets.h.example`, `pi.env.example`) with placeholder values. Copy them to the real names (which are gitignored), then fill in your own Wi-Fi, broker, and database credentials. Never commit `.env`, `secrets.h`, `arduino_secrets.h`, `pi.env`, `certs/`, `*.key`, or Mosquitto `passwd` files.

Keep lab devices on an isolated IoT VLAN or SSID where you can. Plain HTTP Basic auth and MQTT without TLS are only for a closed lab network.

## License

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 Mario Meraz.
