#!/usr/bin/env python3
"""Synthetic body-temperature publisher: same topics and JSON as pi/bodytemp_monitor.py.

Usage (from the project folder, after creating certs and users):
  set -a; . ./.env; set +a
  MQTT_HOST=127.0.0.1 MQTT_CA_CERT=mosquitto/certs/ca.crt python3 simulator/simulate_bodytemp.py
"""
import json
import math
import os
import random
import ssl
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ["MQTT_DEVICE_USER"]
PASS = os.environ["MQTT_DEVICE_PASS"]
CA_CERT = os.environ.get("MQTT_CA_CERT", "mosquitto/certs/ca.crt")
DEVICE_ID = os.environ.get("DEVICE_ID", os.environ.get("MQTT_DEVICE_USER", "bodytemp-01"))
INTERVAL = float(os.environ.get("INTERVAL_S", "15"))
SPEED = float(os.environ.get("SPEED", "8"))

BASE = f"telemed/bodytemp/{DEVICE_ID}"
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{DEVICE_ID}")
client.username_pw_set(USER, PASS)
client.tls_set(ca_certs=CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
client.will_set(f"{BASE}/status", json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
client.connect(HOST, PORT, keepalive=60)
client.loop_start()
client.publish(f"{BASE}/status", json.dumps({"device_id": DEVICE_ID, "status": "online"}), qos=1, retain=True)


def event(kind, **fields):
    payload = {"device_id": DEVICE_ID, "event": kind, "ts": time.time()}
    payload.update(fields)
    client.publish(f"{BASE}/event", json.dumps(payload), qos=1)
    print("[event]", payload, flush=True)


sim_t = 0.0
prev_state = "normal"
history = []
print("Publishing simulated body-temperature telemetry. Ctrl+C to stop.", flush=True)
try:
    while True:
        ambient = 22.0 + random.uniform(-0.1, 0.1)
        if 1500 <= sim_t < 1700:
            probe = ambient + 0.4
            state = "probe_off"
        elif 3200 <= sim_t < 3260:
            probe = None
            state = "probe_fault"
        else:
            warm = 33.0 + 3.6 * (1 - math.exp(-sim_t / 240.0))
            drift = 1.6 * max(0.0, min(1.0, (sim_t - 2400.0) / 900.0))
            probe = warm + drift + random.uniform(-0.04, 0.04)
            state = "fever" if probe >= 37.8 else ("low" if probe <= 35.0 else "normal")
        if probe is not None:
            history.append((sim_t, probe))
        history = [h for h in history if sim_t - h[0] <= 600]
        rate = None
        if probe is not None and len(history) >= 2 and history[-1][0] - history[0][0] >= 300:
            rate = (history[-1][1] - history[0][1]) / ((history[-1][0] - history[0][0]) / 3600.0)
        if state != prev_state:
            event(f"state_{state}", previous=prev_state)
            prev_state = state
        avg = None if probe is None else probe
        payload = {
            "device_id": DEVICE_ID,
            "ts": time.time(),
            "probe_c": None if probe is None else round(probe, 3),
            "probe_avg_c": None if avg is None else round(avg, 3),
            "ambient_c": round(ambient, 2),
            "delta_c": None if avg is None else round(avg - ambient, 2),
            "rate_c_per_h": None if rate is None else round(rate, 3),
            "probe_ok": probe is not None,
            "state": state,
            "alarm_active": state != "normal",
            "acknowledged": False,
            "alarms": [] if state == "normal" else [state],
        }
        client.publish(f"{BASE}/telemetry", json.dumps(payload))
        print(json.dumps(payload), flush=True)
        time.sleep(INTERVAL)
        sim_t += INTERVAL * SPEED
except KeyboardInterrupt:
    pass
finally:
    client.publish(f"{BASE}/status", json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True).wait_for_publish(5)
    client.loop_stop()
    client.disconnect()
