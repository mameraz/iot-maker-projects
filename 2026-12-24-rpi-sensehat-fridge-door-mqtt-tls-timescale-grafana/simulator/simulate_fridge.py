#!/usr/bin/env python3
"""Synthetic fridge publisher: same topics and JSON as pi/fridge_monitor.py.

Usage (from the project folder, after creating certs and users):
  MQTT_DEVICE_USER=fridge-01 MQTT_DEVICE_PASS=... python3 simulator/simulate_fridge.py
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
DEVICE_ID = os.environ.get("DEVICE_ID", "fridge-01")
INTERVAL = float(os.environ.get("INTERVAL_S", "10"))
SPEED = float(os.environ.get("SPEED", "6"))  # simulated seconds per real second

BASE = f"home/fridge/{DEVICE_ID}"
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


temp = 5.0
sim_t = 0.0
door_until = -1.0
next_door = 120.0
door_open = False
door_opened = 0.0
door_count = 0
prev_compressor = None
print(f"Publishing synthetic fridge telemetry to {HOST}:{PORT} as {DEVICE_ID} (Ctrl+C to stop)")
try:
    while True:
        if sim_t >= next_door:
            door_until = sim_t + random.choice([10, 20, 30, 90])
            next_door = sim_t + random.uniform(600, 1500)
        now_door = sim_t < door_until
        compressor = (sim_t % 900.0) < 360.0
        if now_door and not door_open:
            door_open, door_opened = True, sim_t
            door_count += 1
            event("door_open")
        elif door_open and not now_door:
            door_open = False
            event("door_closed", duration_s=round(sim_t - door_opened, 1))
        if compressor != prev_compressor:
            event("compressor_on" if compressor else "compressor_off")
            prev_compressor = compressor

        target = (3.2 if compressor else 6.8) + (4.0 if door_open else 0.0)
        temp += (target - temp) * 0.25 + random.uniform(-0.05, 0.05)
        door_s = sim_t - door_opened if door_open else 0.0
        alarms = []
        if door_s >= 60:
            alarms.append("door_left_open")
        if temp > 8:
            alarms.append("temp_high")
        hum = 55 + 10 * math.sin(sim_t / 3600.0) + random.uniform(-1, 1)
        a, b = 17.62, 243.12
        g = math.log(hum / 100.0) + a * temp / (b + temp)
        payload = {
            "device_id": DEVICE_ID,
            "temp_c": round(temp, 2),
            "temp_avg_c": round(temp, 2),
            "humidity_pct": round(hum, 1),
            "pressure_hpa": round(1013 + random.uniform(-0.5, 0.5), 1),
            "dew_point_c": round(b * g / (a - g), 2),
            "light_clear": round(random.uniform(80, 200) if door_open else random.uniform(0, 3), 1),
            "vibration_g": round(random.uniform(0.02, 0.05) if compressor else random.uniform(0, 0.004), 4),
            "door_open": door_open,
            "door_open_s": round(door_s, 1),
            "door_open_count": door_count,
            "compressor_on": compressor,
            "alarms": alarms,
            "alarm_active": bool(alarms),
            "acknowledged": False,
        }
        client.publish(f"{BASE}/telemetry", json.dumps(payload), qos=0)
        print(payload, flush=True)
        time.sleep(INTERVAL)
        sim_t += INTERVAL * SPEED
except KeyboardInterrupt:
    client.publish(f"{BASE}/status", json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
    client.loop_stop()
    client.disconnect()
