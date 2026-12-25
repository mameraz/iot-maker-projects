#!/usr/bin/env python3
"""Publish synthetic MyoWare-like EMG metrics over MQTT/TLS so you can test the
stack without hardware. Uses the device credentials from .env.

    set -a; . ./.env; set +a
    MQTT_HOST=localhost python3 simulator/emg_sim.py
"""
import json
import math
import os
import random
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ["MQTT_DEVICE_USER"]
PASS = os.environ["MQTT_DEVICE_PASS"]
DEVICE = os.environ.get("DEVICE_ID", USER)  # ACL: must equal the MQTT username
CA = os.environ.get("MQTT_CA", "certs/ca.crt")

BASE_MV, MVC_MV = 120.0, 2400.0
ON_PCT, OFF_PCT = 20.0, 10.0

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{DEVICE}-sim")
client.username_pw_set(USER, PASS)
client.tls_set(ca_certs=CA)  # verifies the broker certificate and hostname
client.will_set(f"emg/{DEVICE}/status", json.dumps({"state": "offline"}), qos=1, retain=True)
client.connect(HOST, PORT, keepalive=30)
client.loop_start()
client.publish(
    f"emg/{DEVICE}/status",
    json.dumps({"state": "sim_online", "calibrated": True, "baseline_mv": BASE_MV, "mvc_mv": MVC_MV}),
    qos=1,
    retain=True,
)

reps, active, onset, peak = 0, False, 0.0, 0.0
t0 = time.time()
print(f"Publishing to emg/{DEVICE}/metrics at 10 Hz. Ctrl+C to stop.")
try:
    while True:
        now = time.time()
        phase = (now - t0) % 5.0  # 2 s contraction every 5 s
        effort = 0.6 * math.sin(math.pi * phase / 2.0) if phase < 2.0 else 0.0
        pct = max(0.0, 100.0 * effort + random.gauss(0, 2))
        env = BASE_MV + pct / 100.0 * (MVC_MV - BASE_MV)
        if not active and pct >= ON_PCT:
            active, onset, peak = True, now, pct
        elif active:
            peak = max(peak, pct)
            if pct <= OFF_PCT:
                active = False
                reps += 1
                client.publish(
                    f"emg/{DEVICE}/events",
                    json.dumps({"rep": reps, "duration_ms": int((now - onset) * 1000), "peak_pct": round(peak, 1)}),
                )
        client.publish(
            f"emg/{DEVICE}/metrics",
            json.dumps({
                "env_mv": round(env, 1),
                "env_peak_mv": round(env * 1.1, 1),
                "raw_rms_mv": round(20 + pct * 3 + random.gauss(0, 3), 1),
                "active": int(active),
                "reps": reps,
                "rssi": -55,
                "pct_mvc": round(pct, 1),
            }),
        )
        time.sleep(0.1)
except KeyboardInterrupt:
    pass
finally:
    client.publish(f"emg/{DEVICE}/status", json.dumps({"state": "offline"}), qos=1, retain=True)
    client.loop_stop()
    client.disconnect()
