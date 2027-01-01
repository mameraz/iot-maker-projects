"""Publish synthetic EDA data (no hardware needed).
Usage: MQTT_PASSWORD=... python simulate.py   (needs: pip install paho-mqtt)"""
import json, math, os, random, time
import paho.mqtt.client as mqtt

c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="eda-sim")
c.username_pw_set(os.environ.get("MQTT_USER", "device_eda"), os.environ["MQTT_PASSWORD"])
c.tls_set(ca_certs=os.environ.get("MQTT_CA", "../mosquitto/certs/ca.crt"))
c.connect(os.environ.get("MQTT_HOST", "localhost"), 8883)
c.loop_start()
t0 = time.time()
while True:
    now = time.time()
    scl = 3.0 + 0.3 * math.sin((now - t0) / 60)
    if int(now - t0) % 25 < 3:  # synthetic arousal burst every ~25 s
        scl += 0.25 * math.sin(math.pi * ((now - t0) % 25) / 3)
    scl += random.gauss(0, 0.01)
    msg = {"device": "eda-01", "ts": int(now), "scl_us": round(scl, 4),
           "min_us": round(scl - 0.01, 4), "max_us": round(scl + 0.01, 4), "n": 8, "rssi": -55}
    c.publish("eda/eda-01/telemetry", json.dumps(msg), qos=1)
    time.sleep(1)
