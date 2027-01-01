#!/usr/bin/env python3
"""Publish synthetic BH1750 telemetry over MQTT TLS.

Environment:
  MQTT_HOST, MQTT_PORT, MQTT_USERNAME, MQTT_PASSWORD, MQTT_CA_CERT, DEVICE_ID
Optional:
  SIM_SECONDS     run duration (default 0 = forever)
  SIM_DARK_AT     seconds after start to drop into low light (default 40)
  SIM_FAULT_AT    seconds after start to report a sensor fault (default 80)
"""
import json
import math
import os
import random
import ssl
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MQTT_PORT", "30884"))
USER = os.environ["MQTT_USERNAME"]
PASSWORD = os.environ["MQTT_PASSWORD"]
CA = os.environ.get("MQTT_CA_CERT", "./certs/ca.crt")
DEVICE = os.environ.get("DEVICE_ID", "lux-uno-r4-01")
DURATION = float(os.environ.get("SIM_SECONDS", "0"))
DARK_AT = float(os.environ.get("SIM_DARK_AT", "40"))
FAULT_AT = float(os.environ.get("SIM_FAULT_AT", "80"))

TOPIC_TELEMETRY = f"iot/lux/{DEVICE}/telemetry"
TOPIC_STATUS = f"iot/lux/{DEVICE}/status"


def classify(value: float) -> str:
    if value < 10.0:
        return "dark"
    if value < 50.0:
        return "dim"
    if value < 300.0:
        return "indoor"
    if value < 1000.0:
        return "bright"
    if value < 10000.0:
        return "overcast"
    return "daylight"


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{DEVICE}")
    client.username_pw_set(USER, PASSWORD)
    client.tls_set(ca_certs=CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(TOPIC_STATUS, "offline", qos=1, retain=True)
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    client.publish(TOPIC_STATUS, "online", qos=1, retain=True)

    start = time.time()
    lux_hours = 0.0
    last = start
    window: list[float] = []
    try:
        while True:
            now = time.time()
            elapsed = now - start
            if DURATION > 0 and elapsed >= DURATION:
                break
            dt = now - last
            last = now

            # Daylight curve plus a short covered-sensor interval and a fault.
            lux = 800.0 + 18000.0 * max(0.0, math.sin(elapsed / 25.0))
            lux += random.uniform(-30.0, 30.0)
            sensor_ok = True
            if DARK_AT <= elapsed < DARK_AT + 20:
                lux = 12.0 + random.uniform(-2.0, 2.0)
            if FAULT_AT <= elapsed < FAULT_AT + 15:
                sensor_ok = False

            if sensor_ok:
                window.append(lux)
                if len(window) > 5:
                    window.pop(0)
                ordered = sorted(window)
                mid = len(ordered) // 2
                if len(ordered) % 2:
                    median = ordered[mid]
                else:
                    median = 0.5 * (ordered[mid - 1] + ordered[mid])
                lux_hours += lux * (dt / 3600.0)
                category = classify(median)
                low = median < 50.0
            else:
                lux = 0.0
                median = 0.0
                category = "fault"
                low = False

            payload = {
                "device_id": DEVICE,
                "lux": round(lux, 2),
                "lux_median": round(median, 2),
                "category": category,
                "lux_hours": round(lux_hours, 4),
                "low_light": low,
                "sensor_ok": sensor_ok,
                "rssi_dbm": int(-55 + random.uniform(-4, 4)),
            }
            client.publish(TOPIC_TELEMETRY, json.dumps(payload), qos=0)
            print(json.dumps(payload), flush=True)
            time.sleep(5)
    finally:
        client.publish(TOPIC_STATUS, "offline", qos=1, retain=True).wait_for_publish(timeout=5)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
