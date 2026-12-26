#!/usr/bin/env python3
"""Publish synthetic INA219 telemetry over MQTT TLS.

Environment:
  MQTT_HOST, MQTT_PORT, MQTT_USERNAME, MQTT_PASSWORD, MQTT_CA_CERT, DEVICE_ID
Optional:
  SIM_SECONDS  run duration (default 0 = forever)
  SIM_OVERLOAD_AT  seconds after start to inject a current spike (default 40)
"""
import json
import math
import os
import random
import ssl
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
PORT = int(os.environ.get("MQTT_PORT", "30883"))
USER = os.environ["MQTT_USERNAME"]
PASSWORD = os.environ["MQTT_PASSWORD"]
CA = os.environ.get("MQTT_CA_CERT", "./certs/ca.crt")
DEVICE = os.environ.get("DEVICE_ID", "power-uno-r4-01")
DURATION = float(os.environ.get("SIM_SECONDS", "0"))
OVERLOAD_AT = float(os.environ.get("SIM_OVERLOAD_AT", "40"))

TOPIC_TELEMETRY = f"iot/power/{DEVICE}/telemetry"
TOPIC_STATUS = f"iot/power/{DEVICE}/status"


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{DEVICE}")
    client.username_pw_set(USER, PASSWORD)
    client.tls_set(ca_certs=CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(TOPIC_STATUS, "offline", qos=1, retain=True)
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    client.publish(TOPIC_STATUS, "online", qos=1, retain=True)

    start = time.time()
    energy_mwh = 0.0
    last = start
    try:
        while True:
            now = time.time()
            elapsed = now - start
            if DURATION > 0 and elapsed >= DURATION:
                break
            dt = now - last
            last = now

            # 5 V USB rail feeding a varying load, with an occasional spike.
            load_v = 5.05 + 0.02 * math.sin(elapsed / 9.0) + random.uniform(-0.005, 0.005)
            current_ma = 420 + 180 * math.sin(elapsed / 6.0) + random.uniform(-8, 8)
            if OVERLOAD_AT <= elapsed < OVERLOAD_AT + 15:
                current_ma = 2300 + random.uniform(-20, 20)
                load_v -= 0.18
            shunt_mv = current_ma * 0.1  # 0.1 ohm shunt
            bus_v = load_v - shunt_mv / 1000.0
            power_mw = load_v * current_ma
            if current_ma > 0:
                energy_mwh += power_mw * (dt / 3600.0)
            payload = {
                "device_id": DEVICE,
                "bus_v": round(bus_v, 3),
                "load_v": round(load_v, 3),
                "shunt_mv": round(shunt_mv, 2),
                "current_ma": round(current_ma, 2),
                "power_mw": round(power_mw, 2),
                "energy_wh": round(energy_mwh / 1000.0, 5),
                "overload": current_ma > 2000.0,
                "undervoltage": load_v < 4.50,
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
