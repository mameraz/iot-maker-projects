#!/usr/bin/env python3
"""Prometheus exporter for BH1750 lux telemetry received over MQTT TLS.

Subscribes to iot/lux/+/telemetry and iot/lux/+/status and exposes gauges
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
CATEGORIES = ("dark", "dim", "indoor", "bright", "overcast", "daylight", "fault", "unknown")

lux = Gauge("bh1750_lux", "Latest BH1750 illuminance in lux", LABELS)
lux_median = Gauge("bh1750_lux_median", "Median of the last five lux samples", LABELS)
lux_hours = Gauge("bh1750_lux_hours", "Lux-hours accumulated since the node booted", LABELS)
low_light = Gauge("bh1750_low_light", "1 when the node reports median lux below its low-light threshold", LABELS)
sensor_ok = Gauge("bh1750_sensor_ok", "1 when the BH1750 reading is valid", LABELS)
category = Gauge("bh1750_category", "1 for the category reported by the node", ["device", "category"])
rssi = Gauge("bh1750_wifi_rssi_dbm", "Wi-Fi RSSI reported by the node", LABELS)
online = Gauge("bh1750_node_online", "1 when the retained status is online", LABELS)
last_seen = Gauge("bh1750_last_message_timestamp_seconds", "Unix time of the last telemetry message", LABELS)
fresh = Gauge("bh1750_telemetry_fresh", "1 when telemetry arrived within STALE_SECONDS", LABELS)
broker_connected = Gauge("bh1750_exporter_broker_connected", "1 when the exporter has an MQTT session")
messages = Counter("bh1750_exporter_messages_total", "Telemetry messages accepted")
rejected = Counter("bh1750_exporter_messages_rejected_total", "Telemetry messages rejected as invalid")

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
    if len(parts) != 4 or parts[0] != "iot" or parts[1] != "lux":
        return None
    device = parts[2]
    if not device or len(device) > 64:
        return None
    return device


def on_connect(client, userdata, flags, reason_code, properties=None):
    failed = getattr(reason_code, "is_failure", None)
    ok = (failed is False) if failed is not None else int(reason_code) == 0
    if ok:
        broker_connected.set(1)
        client.subscribe([("iot/lux/+/telemetry", 1), ("iot/lux/+/status", 1)])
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
        "lux": lux,
        "lux_median": lux_median,
        "lux_hours": lux_hours,
        "rssi_dbm": rssi,
    }
    values = {}
    for key, gauge in mapping.items():
        number = _num(payload, key)
        if number is None:
            rejected.inc()
            return
        values[gauge] = number

    cat = payload.get("category")
    if cat not in CATEGORIES:
        rejected.inc()
        return
    if not isinstance(payload.get("low_light"), bool) or not isinstance(payload.get("sensor_ok"), bool):
        rejected.inc()
        return

    for gauge, number in values.items():
        gauge.labels(device).set(number)
    for name in CATEGORIES:
        category.labels(device, name).set(1 if name == cat else 0)
    low_light.labels(device).set(1 if payload["low_light"] else 0)
    sensor_ok.labels(device).set(1 if payload["sensor_ok"] else 0)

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

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="bh1750-lux-exporter")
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
