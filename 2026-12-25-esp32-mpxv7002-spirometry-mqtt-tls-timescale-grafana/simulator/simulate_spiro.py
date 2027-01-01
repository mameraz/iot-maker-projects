#!/usr/bin/env python3
"""Publish simulated spirometry telemetry and occasional forced maneuvers over MQTT TLS.

Environment (same names as .env, plus host overrides):
  MQTT_HOST, MQTT_PORT, MQTT_DEVICE_USER, MQTT_DEVICE_PASS, MQTT_CA_CERT, DEVICE_ID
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
PASSWORD = os.environ["MQTT_DEVICE_PASS"]
CA = os.environ.get("MQTT_CA_CERT", "mosquitto/certs/ca.crt")
DEVICE_ID = os.environ.get("DEVICE_ID", USER)

BASE = f"telemed/spiro/{DEVICE_ID}"


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID + "-sim")
    client.username_pw_set(USER, PASSWORD)
    client.tls_set(ca_certs=CA, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(BASE + "/status", json.dumps({"status": "offline"}), qos=1, retain=True)
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    client.publish(BASE + "/status", json.dumps({"status": "online"}), qos=1, retain=True)

    t0 = time.time()
    last_pef = None
    next_maneuver = t0 + 20
    print(f"simulating {DEVICE_ID} on {HOST}:{PORT}", flush=True)
    try:
        while True:
            now = time.time()
            elapsed = now - t0
            # Tidal breathing around 15 breaths/min, expiration positive.
            phase = 2 * math.pi * elapsed / 4.0
            flow_lps = 0.55 * math.sin(phase) + random.uniform(-0.03, 0.03)
            pressure = math.copysign((abs(flow_lps) / 4.0) ** 2, flow_lps)
            resp = 15.0 + 0.6 * math.sin(elapsed / 40.0)
            payload = {
                "device_id": DEVICE_ID,
                "pressure_kpa": round(pressure, 4),
                "flow_lps": round(flow_lps, 3),
                "flow_l_min": round(flow_lps * 60.0, 1),
                "resp_bpm": round(resp, 1),
                "maneuver_active": False,
                "armed": False,
                "last_pef_l_min": None if last_pef is None else round(last_pef, 1),
            }
            client.publish(BASE + "/telemetry", json.dumps(payload), qos=0)

            if now >= next_maneuver:
                pef = random.uniform(320, 520)
                fvc = random.uniform(2.8, 4.6)
                fev1 = fvc * random.uniform(0.70, 0.86)
                duration = random.uniform(4.5, 7.5)
                event = {
                    "device_id": DEVICE_ID,
                    "event": "maneuver",
                    "pef_l_min": round(pef, 1),
                    "fev1_l": round(fev1, 3),
                    "fvc_l": round(fvc, 3),
                    "fev1_fvc": round(fev1 / fvc, 3),
                    "duration_s": round(duration, 2),
                }
                client.publish(BASE + "/event", json.dumps(event), qos=1)
                last_pef = pef
                next_maneuver = now + 45
                print("published maneuver", event, flush=True)

            time.sleep(1.0)
    except KeyboardInterrupt:
        client.publish(BASE + "/status", json.dumps({"status": "offline"}), qos=1, retain=True)
        time.sleep(0.3)
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
