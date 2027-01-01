#!/usr/bin/env python3
"""Synthetic heading/tilt publisher: same topics and JSON as pi/heading_monitor.py.

Usage (from the project folder, after creating certs and users):
  set -a; . ./.env; set +a
  MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_heading.py
"""
import json
import math
import os
import random
import ssl
import time
from collections import deque

HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ["MQTT_DEVICE_USER"]
PASS = os.environ["MQTT_DEVICE_PASS"]
CA_CERT = os.environ.get("MQTT_CA_CERT", "mosquitto/certs/ca.crt")
DEVICE_ID = os.environ.get("DEVICE_ID", os.environ.get("MQTT_DEVICE_USER", "heading-01"))
INTERVAL = float(os.environ.get("INTERVAL_S", "2"))
SPEED = float(os.environ.get("SPEED", "4"))
ALIGN_TOL = float(os.environ.get("ALIGN_TOL_DEG", "3"))
LEVEL_TOL = float(os.environ.get("LEVEL_TOL_DEG", "5"))

import paho.mqtt.client as mqtt

BASE = f"maker/heading/{DEVICE_ID}"
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{DEVICE_ID}")
client.username_pw_set(USER, PASS)
client.tls_set(ca_certs=CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
client.will_set(
    f"{BASE}/status",
    json.dumps({"device_id": DEVICE_ID, "status": "offline"}),
    qos=1,
    retain=True,
)
client.connect(HOST, PORT, keepalive=60)
client.loop_start()
client.publish(
    f"{BASE}/status",
    json.dumps({"device_id": DEVICE_ID, "status": "online"}),
    qos=1,
    retain=True,
)


def wrap360(deg):
    return deg % 360.0


def heading_error(heading, target):
    return (heading - target + 180.0) % 360.0 - 180.0


def circular_mean(samples):
    s = sum(math.sin(math.radians(v)) for v in samples)
    c = sum(math.cos(math.radians(v)) for v in samples)
    return wrap360(math.degrees(math.atan2(s, c)))


def event(kind, **fields):
    payload = {"device_id": DEVICE_ID, "event": kind, "ts": time.time()}
    payload.update(fields)
    client.publish(f"{BASE}/event", json.dumps(payload), qos=1)
    print("[event]", payload, flush=True)


def scenario(sim_t):
    """Return heading, pitch, roll, tilt, magnetic magnitude, and target."""
    # Slow sweep, then settle on a target, then a magnetic disturbance, then a tilt.
    if sim_t < 40:
        heading = wrap360(20 + sim_t * 4.0)
        target = None
    elif sim_t < 160:
        # Approach target 90 from below, with a little noise.
        frac = (sim_t - 40) / 120.0
        heading = 40 + 50 * frac
        target = 90.0
    elif sim_t < 240:
        heading = 90.0
        target = 90.0
    elif sim_t < 300:
        heading = 90.0 + 18.0 * math.sin((sim_t - 240) / 8.0)
        target = 90.0
    else:
        heading = 90.0
        target = 90.0

    heading = wrap360(heading + random.uniform(-0.4, 0.4))
    pitch = 1.2 * math.sin(sim_t / 30.0) + random.uniform(-0.15, 0.15)
    roll = 0.8 * math.cos(sim_t / 25.0) + random.uniform(-0.15, 0.15)
    if 260 <= sim_t < 290:
        pitch = 9.0 + random.uniform(-0.3, 0.3)
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, math.cos(math.radians(pitch)) * math.cos(math.radians(roll))))))

    mag = 48.0 + random.uniform(-0.4, 0.4)
    if 200 <= sim_t < 220:
        mag = 72.0 + random.uniform(-1.0, 1.0)
    return heading, pitch, roll, tilt, mag, target


sim_t = 0.0
prev_state = None
window = deque(maxlen=10)
baseline = 48.0
target_announced = False
print("Publishing simulated heading telemetry. Ctrl+C to stop.", flush=True)
try:
    while True:
        heading, pitch, roll, tilt, mag, target = scenario(sim_t)
        if target is not None and not target_announced:
            event("target_set", target_deg=target)
            target_announced = True
        window.append(heading)
        heading_avg = circular_mean(list(window))
        disturbed = abs(mag - baseline) / baseline >= 0.25
        error = None if target is None else heading_error(heading_avg, target)
        aligned = error is not None and abs(error) <= ALIGN_TOL and not disturbed
        level = tilt <= LEVEL_TOL
        if disturbed:
            state = "disturbed"
        elif target is None:
            state = "no_target"
        elif aligned and level:
            state = "aligned"
        elif aligned:
            state = "aligned_tilted"
        else:
            state = "off_target"
        if state != prev_state:
            if prev_state is not None:
                event("state_" + state, previous=prev_state)
            prev_state = state
        payload = {
            "device_id": DEVICE_ID,
            "ts": time.time(),
            "heading_deg": round(heading, 2),
            "heading_avg_deg": round(heading_avg, 2),
            "target_deg": None if target is None else round(target, 2),
            "error_deg": None if error is None else round(error, 2),
            "pitch_deg": round(pitch, 2),
            "roll_deg": round(roll, 2),
            "tilt_deg": round(tilt, 2),
            "mag_ut": round(mag, 2),
            "mag_baseline_ut": round(baseline, 2),
            "aligned": bool(aligned),
            "disturbed": bool(disturbed),
            "level": bool(level),
            "state": state,
        }
        client.publish(f"{BASE}/telemetry", json.dumps(payload))
        print(json.dumps(payload), flush=True)
        time.sleep(INTERVAL)
        sim_t += INTERVAL * SPEED
        if sim_t > 340:
            sim_t = 0.0
            target_announced = False
            window.clear()
            prev_state = None
except KeyboardInterrupt:
    pass
finally:
    client.publish(
        f"{BASE}/status",
        json.dumps({"device_id": DEVICE_ID, "status": "offline"}),
        qos=1,
        retain=True,
    ).wait_for_publish(5)
    client.loop_stop()
    client.disconnect()
