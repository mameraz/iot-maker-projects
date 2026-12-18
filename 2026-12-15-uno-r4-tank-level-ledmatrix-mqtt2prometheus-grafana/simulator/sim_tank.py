#!/usr/bin/env python3
"""Fake tank01 publisher for testing the stack without hardware (paho-mqtt 2.x)."""
import json
import os
import random
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ.get("MQTT_USER", "tank01")
PASS = os.environ["MQTT_PASS"]                      # never hard-code; export it
CA = os.environ.get("MQTT_CA", "certs/ca.crt")
TANK = os.environ.get("TANK_ID", "tank01")
EMPTY_CM, FULL_CM, LOW, HIGH = 120.0, 20.0, 20.0, 90.0

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{TANK}")
client.username_pw_set(USER, PASS)
client.tls_set(ca_certs=CA)                         # verifies cert chain and hostname
client.will_set(f"tanks/{TANK}/status", "offline", qos=1, retain=True)
client.connect(HOST, PORT, keepalive=30)
client.loop_start()
client.publish(f"tanks/{TANK}/status", "online", qos=1, retain=True)

level, rate, start = 60.0, -0.8, time.time()
try:
    while True:
        level = min(100.0, max(0.0, level + rate + random.uniform(-0.2, 0.2)))
        if level < 10:
            rate = 1.5          # pump refills
        elif level > 95:
            rate = -0.8         # consumption
        dist = EMPTY_CM - level / 100.0 * (EMPTY_CM - FULL_CM)
        payload = {
            "valid": 1,
            "distance_cm": round(dist, 1),
            "level_pct": round(level, 1),
            "alarm_low": int(level < LOW),
            "alarm_high": int(level > HIGH),
            "empty_cm": EMPTY_CM,
            "full_cm": FULL_CM,
            "rssi": random.randint(-70, -50),
            "uptime_s": int(time.time() - start),
        }
        client.publish(f"tanks/{TANK}/state", json.dumps(payload), qos=0)
        print(payload)
        time.sleep(10)
except KeyboardInterrupt:
    pass
finally:
    client.publish(f"tanks/{TANK}/status", "offline", qos=1, retain=True).wait_for_publish(2)
    client.loop_stop()
    client.disconnect()
