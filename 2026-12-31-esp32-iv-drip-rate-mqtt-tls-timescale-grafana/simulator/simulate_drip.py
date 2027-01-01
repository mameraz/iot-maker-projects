#!/usr/bin/env python3
"""Publish a simulated IV drip-rate trace over MQTT TLS.

The trace starts near 20 drops/min, slows, stops (no flow), then runs fast.
Environment: MQTT_HOST, MQTT_PORT, MQTT_DEVICE_USER, MQTT_DEVICE_PASS, MQTT_CA_CERT, DEVICE_ID
"""
import json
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
DROPS_PER_ML = 20.0
BASE = f"telemed/drip/{DEVICE_ID}"


def phase_for(elapsed):
    # 40 s normal, 25 s slow, 20 s stopped, 25 s fast, then repeat.
    t = elapsed % 110.0
    if t < 40:
        return 20.0 + random.uniform(-1.2, 1.2), "flowing"
    if t < 65:
        return 6.0 + random.uniform(-0.6, 0.6), "slow"
    if t < 85:
        return 0.0, "no_flow"
    return 55.0 + random.uniform(-3.0, 3.0), "fast"


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID + "-sim")
    client.username_pw_set(USER, PASSWORD)
    client.tls_set(ca_certs=CA, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(BASE + "/status", json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    client.publish(BASE + "/status", json.dumps({"device_id": DEVICE_ID, "status": "online"}), qos=1, retain=True)

    t0 = time.time()
    total = 0.0
    last_state = None
    print(f"simulating {DEVICE_ID} on {HOST}:{PORT}", flush=True)
    try:
        while True:
            now = time.time()
            dpm, state = phase_for(now - t0)
            total += dpm * 5.0 / 60.0
            alarm = state in ("slow", "fast", "no_flow")
            payload = {
                "device_id": DEVICE_ID,
                "drops_per_min": round(dpm, 1),
                "ml_per_h": round(dpm * 60.0 / DROPS_PER_ML, 1),
                "total_drops": int(total),
                "volume_ml": round(total / DROPS_PER_ML, 2),
                "state": state,
                "alarm": alarm,
                "acked": False,
                "drops_per_ml": DROPS_PER_ML,
                "rssi": random.randint(-68, -52),
            }
            client.publish(BASE + "/telemetry", json.dumps(payload), qos=0)
            if state != last_state:
                if last_state is not None:
                    event = "alarm" if alarm else "clear"
                    client.publish(
                        BASE + "/event",
                        json.dumps({
                            "device_id": DEVICE_ID,
                            "event": event,
                            "state": state,
                            "drops_per_min": payload["drops_per_min"],
                            "ml_per_h": payload["ml_per_h"],
                            "total_drops": payload["total_drops"],
                        }),
                        qos=1,
                    )
                last_state = state
            print(payload["state"], payload["drops_per_min"], flush=True)
            time.sleep(5.0)
    except KeyboardInterrupt:
        client.publish(BASE + "/status", json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
        time.sleep(0.3)
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
