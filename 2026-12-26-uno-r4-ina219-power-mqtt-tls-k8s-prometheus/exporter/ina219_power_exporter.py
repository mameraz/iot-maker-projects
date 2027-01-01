#!/usr/bin/env python3
"""Prometheus exporter for INA219 DC power telemetry received over MQTT TLS.

Subscribes to iot/power/+/telemetry and iot/power/+/status and exposes gauges
on :9108/metrics. Credentials and the CA path come from the environment.
"""
import json
import os
import ssl
import threading
import time

import paho.mqtt.client as mqtt
from prometheus_client import Counter, Gauge, start_http_server

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USERNAME = os.environ["MQTT_USERNAME"]
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]
MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "/certs/ca.crt")
METRICS_PORT = int(os.environ.get("METRICS_PORT", "9108"))
STALE_SECONDS = float(os.environ.get("STALE_SECONDS", "30"))

LABELS = ["device"]

bus_v = Gauge("ina219_bus_voltage_volts", "INA219 bus voltage", LABELS)
load_v = Gauge("ina219_load_voltage_volts", "Load voltage (bus + shunt)", LABELS)
shunt_mv = Gauge("ina219_shunt_voltage_millivolts", "Shunt voltage", LABELS)
current_ma = Gauge("ina219_current_milliamps", "Load current", LABELS)
power_mw = Gauge("ina219_power_milliwatts", "Load power", LABELS)
energy_wh = Gauge("ina219_energy_watt_hours", "Energy accumulated since the node booted", LABELS)
overload = Gauge("ina219_overload", "1 when the node reports overcurrent", LABELS)
undervoltage = Gauge("ina219_undervoltage", "1 when the node reports undervoltage", LABELS)
rssi = Gauge("ina219_wifi_rssi_dbm", "Wi-Fi RSSI reported by the node", LABELS)
online = Gauge("ina219_node_online", "1 when the retained status is online", LABELS)
last_seen = Gauge("ina219_last_message_timestamp_seconds", "Unix time of the last telemetry message", LABELS)
fresh = Gauge("ina219_telemetry_fresh", "1 when telemetry arrived within STALE_SECONDS", LABELS)
broker_connected = Gauge("ina219_exporter_broker_connected", "1 when the exporter has an MQTT session")
messages = Counter("ina219_exporter_messages_total", "Telemetry messages accepted")
rejected = Counter("ina219_exporter_messages_rejected_total", "Telemetry messages rejected as invalid")

_seen_lock = threading.Lock()
_seen: dict[str, float] = {}


def _num(payload: dict, key: str):
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _device_from_topic(topic: str) -> str | None:
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != "iot" or parts[1] != "power":
        return None
    device = parts[2]
    if not device or len(device) > 64:
        return None
    return device


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0 or getattr(reason_code, "is_failure", False) is False and int(reason_code) == 0:
        broker_connected.set(1)
        client.subscribe([("iot/power/+/telemetry", 1), ("iot/power/+/status", 1)])
        print("subscribed", flush=True)
    else:
        broker_connected.set(0)
        print(f"connect failed: {reason_code}", flush=True)


def on_disconnect(client, userdata, flags, reason_code, properties=None):
    broker_connected.set(0)
    print(f"disconnected: {reason_code}", flush=True)


def on_message(client, userdata, msg):
    device = _device_from_topic(msg.topic)
    if device is None:
        rejected.inc()
        return
    if msg.topic.endswith("/status"):
        text = msg.payload.decode("utf-8", "replace").strip().lower()
        online.labels(device).set(1 if text == "online" else 0)
        return
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        rejected.inc()
        return
    if not isinstance(payload, dict):
        rejected.inc()
        return

    mapping = {
        "bus_v": bus_v,
        "load_v": load_v,
        "shunt_mv": shunt_mv,
        "current_ma": current_ma,
        "power_mw": power_mw,
        "energy_wh": energy_wh,
        "rssi_dbm": rssi,
    }
    values = {}
    for key, gauge in mapping.items():
        number = _num(payload, key)
        if number is None:
            rejected.inc()
            return
        values[gauge] = number
    for gauge, number in values.items():
        gauge.labels(device).set(number)

    overload.labels(device).set(1 if payload.get("overload") is True else 0)
    undervoltage.labels(device).set(1 if payload.get("undervoltage") is True else 0)
    now = time.time()
    last_seen.labels(device).set(now)
    fresh.labels(device).set(1)
    with _seen_lock:
        _seen[device] = now
    messages.inc()


def stale_loop():
    while True:
        cutoff = time.time() - STALE_SECONDS
        with _seen_lock:
            snapshot = dict(_seen)
        for device, seen in snapshot.items():
            fresh.labels(device).set(1 if seen >= cutoff else 0)
        time.sleep(5)


def main():
    start_http_server(METRICS_PORT)
    threading.Thread(target=stale_loop, daemon=True).start()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ina219-power-exporter")
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.tls_set(ca_certs=MQTT_CA_CERT, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            print(f"broker not reachable yet: {exc}", flush=True)
            time.sleep(3)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
