#!/usr/bin/env python3
"""Publish Raspberry Pi health metrics to an MQTT broker over TLS.

Config comes from environment variables (see pi.env.example). No secrets in code.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

import paho.mqtt.client as mqtt

HOST = os.environ["MQTT_HOST"]
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ["MQTT_USER"]
PASSWORD = os.environ["MQTT_PASSWORD"]
CA = os.environ["MQTT_CA"]
INTERVAL = float(os.environ.get("INTERVAL_S", "10"))
USE_SENSE = os.environ.get("SENSE_HAT", "0") == "1"

BASE = f"pihealth/{USER}"
TOPIC_TELEMETRY = f"{BASE}/telemetry"
TOPIC_STATUS = f"{BASE}/status"

sense = None
if USE_SENSE:
    try:
        from sense_hat import SenseHat

        sense = SenseHat()
        sense.low_light = True
    except Exception as exc:  # library missing or HAT not attached
        print(f"Sense HAT disabled: {exc}", file=sys.stderr)


def cpu_temp_c():
    with open("/sys/class/thermal/thermal_zone0/temp") as fh:
        return int(fh.read().strip()) / 1000.0


def mem_used_pct():
    info = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            key, val = line.split(":", 1)
            info[key] = int(val.split()[0])
    return round(100.0 * (1 - info["MemAvailable"] / info["MemTotal"]), 1)


def disk_used_pct():
    usage = shutil.disk_usage("/")
    return round(100.0 * usage.used / usage.total, 1)


def uptime_s():
    with open("/proc/uptime") as fh:
        return float(fh.read().split()[0])


def throttled():
    """Bitmask from vcgencmd get_throttled (0 = healthy). Returns 0 if vcgencmd is absent."""
    try:
        out = subprocess.run(
            ["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
        return int(out.split("=")[1], 16)
    except Exception:
        return 0


def show_status(temp):
    if sense is None:
        return
    colour = (0, 120, 0) if temp < 60 else (160, 80, 0) if temp < 75 else (160, 0, 0)
    try:
        sense.clear(*colour)
    except Exception as exc:
        print(f"Sense HAT error: {exc}", file=sys.stderr)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"pihealth-{USER}")
client.username_pw_set(USER, PASSWORD)
client.tls_set(ca_certs=CA)  # verifies the broker certificate and hostname
client.will_set(TOPIC_STATUS, "offline", qos=1, retain=True)
client.reconnect_delay_set(min_delay=1, max_delay=60)


def on_connect(cl, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"MQTT connect failed: {reason_code}", file=sys.stderr)
        return
    print("MQTT connected", flush=True)
    cl.publish(TOPIC_STATUS, "online", qos=1, retain=True)


def on_disconnect(cl, userdata, flags, reason_code, properties):
    print(f"MQTT disconnected: {reason_code}", file=sys.stderr, flush=True)


client.on_connect = on_connect
client.on_disconnect = on_disconnect

stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
signal.signal(signal.SIGINT, lambda *_: stop.set())

client.connect_async(HOST, PORT, keepalive=30)
client.loop_start()

while not stop.is_set():
    temp = cpu_temp_c()
    payload = {
        "ts": int(time.time()),
        "cpu_temp_c": round(temp, 1),
        "load1": round(os.getloadavg()[0], 2),
        "mem_used_pct": mem_used_pct(),
        "disk_used_pct": disk_used_pct(),
        "uptime_s": round(uptime_s()),
        "throttled": throttled(),
    }
    client.publish(TOPIC_TELEMETRY, json.dumps(payload), qos=1)
    print(json.dumps(payload), flush=True)
    show_status(temp)
    stop.wait(INTERVAL)

# Clean shutdown: publish "offline" ourselves (the Last Will only fires on unclean exits)
info = client.publish(TOPIC_STATUS, "offline", qos=1, retain=True)
info.wait_for_publish(timeout=5)
client.disconnect()
client.loop_stop()
