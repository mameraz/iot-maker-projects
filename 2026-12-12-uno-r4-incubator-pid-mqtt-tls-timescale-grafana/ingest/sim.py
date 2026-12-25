"""Simulated incubator (first-order thermal model + the firmware's PID) for testing without hardware."""
import json
import os
import random
import time

import paho.mqtt.client as mqtt

DEV = os.environ.get("SIM_DEVICE_ID", "sim01")
HOST = os.environ.get("MQTT_HOST", "mosquitto")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
SPEED = max(1, int(os.environ.get("SIM_SPEED", "20")))   # simulated seconds per real second
BASE = f"lab/incubator/{DEV}/"

AMBIENT, HEATER_W, C_J_PER_K, R_K_PER_W = 22.0, 10.0, 400.0, 2.0   # max ~42 C, tau ~13 min
kp, ki, kd = 18.0, 0.25, 40.0
sp = 37.0


def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe(BASE + "cmd/#", qos=1)
    client.publish(BASE + "status", "online", qos=1, retain=True)


def on_message(client, userdata, msg):
    global sp, kp, ki, kd
    text = msg.payload.decode(errors="ignore").strip()
    try:
        if msg.topic.endswith("/setpoint"):
            v = float(text)
            if 25.0 <= v <= 42.0:
                sp = v
        elif msg.topic.endswith("/tunings"):
            a, b, c = (float(x) for x in text.split(","))
            kp, ki, kd = a, b, c
    except ValueError:
        pass


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEV)
client.username_pw_set(DEV, os.environ["SIM_MQTT_PASSWORD"])
client.tls_set(ca_certs=os.environ.get("MQTT_CA", "/certs/ca.crt"))
client.will_set(BASE + "status", "offline", qos=1, retain=True)
client.on_connect = on_connect
client.on_message = on_message
client.connect(HOST, PORT, keepalive=30)
client.loop_start()

temp, last, d_filt, i_term, out = AMBIENT, None, 0.0, 0.0, 0.0
sim_s = 0
while True:
    for _ in range(SPEED):                       # 1 s physics + control steps
        temp += (HEATER_W * out / 100.0 - (temp - AMBIENT) / R_K_PER_W) / C_J_PER_K
        meas = round((temp + random.gauss(0, 0.03)) / 0.0625) * 0.0625   # DS18B20 resolution
        err = sp - meas
        p = kp * err
        d_raw = 0.0 if last is None else meas - last
        last = meas
        d_filt = 0.7 * d_filt + 0.3 * d_raw
        d = -kd * d_filt
        i_next = min(max(i_term + ki * err, 0.0), 100.0)
        u = p + i_next + d
        if not ((u > 100 and err > 0) or (u < 0 and err < 0)):
            i_term = i_next
        out = min(max(p + i_term + d, 0.0), 100.0)
        sim_s += 1
        if sim_s % 5 == 0:
            payload = {"t": round(meas, 2), "sp": sp, "out": round(out, 1), "p": round(p, 2),
                       "i": round(i_term, 2), "d": round(d, 2), "kp": kp, "ki": ki, "kd": kd,
                       "state": "run", "rssi": -55, "up": sim_s}
            client.publish(BASE + "telemetry", json.dumps(payload), qos=0)
    time.sleep(1)
