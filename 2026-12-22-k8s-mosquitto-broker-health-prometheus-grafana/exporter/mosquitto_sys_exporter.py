#!/usr/bin/env python3
"""Prometheus exporter for Mosquitto broker health, built from the $SYS topic tree.

Config (environment variables):
  MQTT_HOST      broker host            (default: mosquitto)
  MQTT_PORT      broker port            (default: 1883)
  MQTT_USERNAME  broker username        (required)
  MQTT_PASSWORD  broker password        (required)
  LISTEN_PORT    metrics port           (default: 9344)
"""
import os
import re
import sys
import threading
import time

import paho.mqtt.client as mqtt
from prometheus_client import start_http_server, REGISTRY
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

# $SYS/broker/<key> -> (metric name, help). Counters are cumulative since broker start.
COUNTERS = {
    "messages/received": ("mosquitto_messages_received", "MQTT messages received by the broker (all types)."),
    "messages/sent": ("mosquitto_messages_sent", "MQTT messages sent by the broker (all types)."),
    "publish/messages/received": ("mosquitto_publish_messages_received", "PUBLISH messages received."),
    "publish/messages/sent": ("mosquitto_publish_messages_sent", "PUBLISH messages sent."),
    "publish/messages/dropped": ("mosquitto_publish_messages_dropped", "PUBLISH messages dropped (queues full, etc.)."),
    "bytes/received": ("mosquitto_bytes_received", "Bytes received by the broker."),
    "bytes/sent": ("mosquitto_bytes_sent", "Bytes sent by the broker."),
    "connections/count": ("mosquitto_connections", "Connection attempts since broker start (Mosquitto 2.x)."),
}
GAUGES = {
    "clients/connected": ("mosquitto_clients_connected", "Currently connected clients."),
    "clients/disconnected": ("mosquitto_clients_disconnected", "Persistent clients currently disconnected."),
    "clients/total": ("mosquitto_clients_total", "Connected plus disconnected persistent clients."),
    "subscriptions/count": ("mosquitto_subscriptions", "Active subscriptions."),
    "retained messages/count": ("mosquitto_retained_messages", "Retained messages stored."),
    "messages/stored": ("mosquitto_stored_messages", "Messages held in the message store."),
    "heap/current": ("mosquitto_heap_bytes", "Current heap size in bytes."),
    "heap/maximum": ("mosquitto_heap_max_bytes", "Peak heap size in bytes."),
}
UPTIME_KEY = "uptime"
VERSION_KEY = "version"
PREFIX = "$SYS/broker/"

_lock = threading.Lock()
_values = {}      # key -> float
_version = ""
_connected = 0
_last_sys = 0.0
_NUM = re.compile(r"^\s*(-?\d+(?:\.\d+)?)")


def parse_number(payload: bytes):
    m = _NUM.match(payload.decode("utf-8", "replace"))
    return float(m.group(1)) if m else None


def on_connect(client, userdata, flags, reason_code, properties):
    global _connected
    if reason_code.is_failure:
        print("connect failed: %s" % reason_code, file=sys.stderr)
        return
    with _lock:
        _connected = 1
    client.subscribe(PREFIX + "#", qos=0)
    print("connected, subscribed to %s#" % PREFIX)


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    global _connected
    with _lock:
        _connected = 0
    print("disconnected: %s" % reason_code, file=sys.stderr)


def on_message(client, userdata, msg):
    global _version, _last_sys
    if not msg.topic.startswith(PREFIX):
        return
    key = msg.topic[len(PREFIX):]
    with _lock:
        if key == VERSION_KEY:
            _version = msg.payload.decode("utf-8", "replace")
            _last_sys = time.time()
            return
        wanted = key in COUNTERS or key in GAUGES or key == UPTIME_KEY
        if not wanted:
            return
        val = parse_number(msg.payload)
        if val is not None:
            _values[key] = val
            _last_sys = time.time()


class BrokerCollector:
    def collect(self):
        with _lock:
            values = dict(_values)
            version, connected, last_sys = _version, _connected, _last_sys

        up = GaugeMetricFamily("mosquitto_exporter_broker_connected",
                               "1 if the exporter currently has an MQTT session with the broker.")
        up.add_metric([], connected)
        yield up

        last = GaugeMetricFamily("mosquitto_exporter_last_sys_message_timestamp_seconds",
                                 "Unix time of the last $SYS message received (0 if none yet).")
        last.add_metric([], last_sys)
        yield last

        info = GaugeMetricFamily("mosquitto_build_info", "Broker version string from $SYS/broker/version.", labels=["version"])
        info.add_metric([version or "unknown"], 1)
        yield info

        if UPTIME_KEY in values:
            g = GaugeMetricFamily("mosquitto_uptime_seconds", "Broker uptime in seconds.")
            g.add_metric([], values[UPTIME_KEY])
            yield g

        for key, (name, doc) in COUNTERS.items():
            if key in values:
                c = CounterMetricFamily(name, doc)
                c.add_metric([], values[key])
                yield c
        for key, (name, doc) in GAUGES.items():
            if key in values:
                g = GaugeMetricFamily(name, doc)
                g.add_metric([], values[key])
                yield g


def main():
    host = os.environ.get("MQTT_HOST", "mosquitto")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    user = os.environ.get("MQTT_USERNAME")
    password = os.environ.get("MQTT_PASSWORD")
    listen = int(os.environ.get("LISTEN_PORT", "9344"))
    if not user or not password:
        sys.exit("MQTT_USERNAME and MQTT_PASSWORD must be set")

    REGISTRY.register(BrokerCollector())
    start_http_server(listen)
    print("metrics on :%d/metrics" % listen)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="sys-exporter-%d" % os.getpid())
    client.username_pw_set(user, password)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect_async(host, port, keepalive=30)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
