#!/usr/bin/env python3
"""Sense HAT -> MQTT over TLS, with a remote alert LED."""
import json
import os
import signal
import ssl
import time

import paho.mqtt.client as mqtt
from sense_hat import SenseHat, ACTION_PRESSED

HOST = os.environ["MQTT_HOST"]
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER = os.environ["MQTT_USER"]
PASSWORD = os.environ["MQTT_PASS"]
CA_FILE = os.environ.get("MQTT_CA", os.path.expanduser("~/iot/ca.crt"))
DEVICE = os.environ.get("DEVICE_ID", "pi1")
INTERVAL = float(os.environ.get("INTERVAL_S", "10"))

T_ENV = f"home/{DEVICE}/env"
T_STATUS = f"home/{DEVICE}/status"
T_CMD = f"home/{DEVICE}/cmd"
GREEN, RED, BLUE = (0, 60, 0), (120, 0, 0), (0, 0, 80)

sense = SenseHat()
sense.low_light = True
state = {"alert": False, "running": True}


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"connect failed: {reason_code}")
        return
    print("connected to broker")
    client.publish(T_STATUS, "online", qos=1, retain=True)
    client.subscribe(T_CMD, qos=1)


def on_message(client, userdata, msg):
    cmd = msg.payload.decode("utf-8", "replace").strip().lower()
    state["alert"] = cmd == "alert"
    print(f"cmd received: {cmd}")


def read_env():
    data = {
        "device": DEVICE,
        "ts": int(time.time()),
        # Humidity-sensor temperature is less affected by CPU heat, but still reads warm
        "temperature_c": round(sense.get_temperature_from_humidity(), 2),
        "humidity": round(sense.get_humidity(), 2),
    }
    pressure = sense.get_pressure()
    if pressure > 0:  # the first read after boot can be 0
        data["pressure_hpa"] = round(pressure, 2)
    return data


def stop(*_):
    state["running"] = False


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE)
    client.username_pw_set(USER, PASSWORD)
    client.tls_set(ca_certs=CA_FILE, tls_version=ssl.PROTOCOL_TLS_CLIENT)  # checks the cert and hostname
    client.will_set(T_STATUS, "offline", qos=1, retain=True)
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(HOST, PORT, keepalive=60)
    client.loop_start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    next_send, last_color = 0.0, None
    while state["running"]:
        force = any(e.action == ACTION_PRESSED and e.direction == "middle"
                    for e in sense.stick.get_events())
        if force or time.monotonic() >= next_send:
            payload = read_env()
            info = client.publish(T_ENV, json.dumps(payload), qos=1)
            print(f"publish rc={info.rc} {payload}")
            next_send = time.monotonic() + INTERVAL
            if force:
                sense.clear(BLUE)
                time.sleep(0.2)
                last_color = None
        color = RED if state["alert"] else GREEN
        if color != last_color:
            sense.clear(color)
            last_color = color
        time.sleep(0.1)

    try:
        client.publish(T_STATUS, "offline", qos=1, retain=True).wait_for_publish(timeout=5)
    except (RuntimeError, ValueError):
        pass
    client.disconnect()
    client.loop_stop()
    sense.clear()


if __name__ == "__main__":
    main()
