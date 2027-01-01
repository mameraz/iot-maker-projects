#!/usr/bin/env python3
"""Synthetic PPG & HRV publisher for testing the MQTTS -> TimescaleDB -> Grafana stack."""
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
DEVICE_ID = os.environ.get("DEVICE_ID", "uno-r4-01")

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{DEVICE_ID}")
client.username_pw_set(USER, PASS)
client.tls_set(ca_certs=CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
client.will_set(f"biomed/ppg/{DEVICE_ID}/status", "offline", qos=1, retain=True)
client.connect(HOST, PORT, keepalive=60)
client.loop_start()
client.publish(f"biomed/ppg/{DEVICE_ID}/status", "online", qos=1, retain=True)

print(f"Publishing synthetic PPG/HRV telemetry to {HOST}:{PORT} (Ctrl+C to stop)")
t = 0.0
try:
    while True:
        # Simulate mild respiratory sinus arrhythmia (0.2 Hz breathing modulation)
        bpm = 68.0 + 4.5 * math.sin(2 * math.pi * 0.2 * t) + random.uniform(-0.8, 0.8)
        ibi_ms = 60000.0 / bpm
        rmssd = max(12.0, 44.0 + 6.0 * math.sin(t * 0.08) + random.uniform(-3.0, 3.0))
        sdnn = max(18.0, rmssd * 1.28 + random.uniform(-2.5, 2.5))
        pnn50 = max(0.0, min(100.0, 22.0 + 8.0 * math.sin(t * 0.08) + random.uniform(-2.0, 2.0)))
        pi_pct = max(0.4, 2.8 + 0.35 * math.sin(t * 0.05) + random.uniform(-0.15, 0.15))

        payload = {
            "device_id": DEVICE_ID,
            "finger": True,
            "bpm": round(bpm, 1),
            "ibi_ms": round(ibi_ms, 1),
            "rmssd_ms": round(rmssd, 1),
            "sdnn_ms": round(sdnn, 1),
            "pnn50_pct": round(pnn50, 1),
            "perfusion_index_pct": round(pi_pct, 2),
            "beats_in_window": 30,
            "rssi_dbm": random.randint(-64, -56),
        }
        client.publish(f"biomed/ppg/{DEVICE_ID}/summary", json.dumps(payload), qos=1)
        print(payload)
        time.sleep(2.0)
        t += 2.0
except KeyboardInterrupt:
    client.publish(f"biomed/ppg/{DEVICE_ID}/status", "offline", qos=1, retain=True)
    client.loop_stop()
    client.disconnect()
