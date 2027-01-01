#!/usr/bin/env python3
"""Publish synthetic PMS5003 telemetry over MQTT TLS, without the sensor.

Environment:
  MQTT_HOST, MQTT_PORT, MQTT_DEVICE_USER, MQTT_DEVICE_PASS, MQTT_CA_CERT
  SIM_DEVICE (default pms-01), SIM_INTERVAL_S (default 10), SIM_COUNT (default 0 = forever)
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
CA = os.environ.get("MQTT_CA_CERT", "mosquitto/certs/ca.crt")
DEVICE = os.environ.get("SIM_DEVICE", USER)
INTERVAL = float(os.environ.get("SIM_INTERVAL_S", "10"))
COUNT = int(os.environ.get("SIM_COUNT", "0"))


def band_for(pm25):
    if pm25 <= 15.0:
        return "good"
    if pm25 <= 35.0:
        return "moderate"
    return "high"


def sample(i):
    # Slow daily-style wave plus a cooking spike around sample 12.
    base = 8.0 + 6.0 * (0.5 + 0.5 * math.sin(i / 8.0))
    if 10 <= (i % 30) <= 14:
        base += 28.0
    pm25 = max(0.0, base + random.uniform(-1.5, 1.5))
    pm1 = max(0.0, pm25 * 0.7 + random.uniform(-0.5, 0.5))
    pm10 = pm25 * 1.25 + random.uniform(0.0, 2.0)
    return {
        "pm1_0": round(pm1, 1),
        "pm2_5": round(pm25, 1),
        "pm10": round(pm10, 1),
        "n0_3": round(800 + pm25 * 40, 0),
        "n0_5": round(220 + pm25 * 12, 0),
        "n1_0": round(40 + pm25 * 3, 0),
        "n2_5": round(6 + pm25 * 0.6, 0),
        "n5_0": round(1 + pm25 * 0.1, 0),
        "n10": round(pm25 * 0.02, 0),
        "samples": 9,
        "bad_frames": 0,
        "band": band_for(pm25),
        "rssi": -58,
        "uptime_s": i * int(INTERVAL),
    }


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE)
    client.username_pw_set(USER, PASS)
    client.tls_set(ca_certs=CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    status = f"air/pms5003/{DEVICE}/status"
    client.will_set(status, json.dumps({"state": "offline"}), qos=1, retain=True)
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    client.publish(status, json.dumps({"state": "online"}), qos=1, retain=True)

    i = 0
    last_band = None
    try:
        while COUNT == 0 or i < COUNT:
            payload = sample(i)
            client.publish(f"air/pms5003/{DEVICE}/telemetry", json.dumps(payload), qos=1)
            print(json.dumps(payload), flush=True)
            if last_band is not None and payload["band"] != last_band:
                event = {"event": "band_change", "detail": f"{last_band}_to_{payload['band']}", "uptime_s": payload["uptime_s"]}
                client.publish(f"air/pms5003/{DEVICE}/event", json.dumps(event), qos=1)
            last_band = payload["band"]
            i += 1
            time.sleep(INTERVAL)
    finally:
        client.publish(status, json.dumps({"state": "offline"}), qos=1, retain=True)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
