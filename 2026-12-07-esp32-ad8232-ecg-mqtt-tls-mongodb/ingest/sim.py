import json, math, os, random, time
import paho.mqtt.client as mqtt

E = os.environ
FS, BPM = 250, float(E.get("SIM_BPM", 72))
dev = E["MQTT_DEV_USER"]
c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ecg-sim")
c.username_pw_set(dev, E["MQTT_DEV_PASS"])
c.tls_set(ca_certs="/certs/ca.crt")
c.connect(E.get("MQTT_HOST", "mosquitto"), 8883)
c.loop_start()
rr, n = 60.0 / BPM, 0
while True:
    t0 = time.time()
    s = []
    for i in range(FS):
        ph = ((n + i) / FS) % rr
        v = (2048 + 900 * math.exp(-((ph - 0.20) / 0.012) ** 2)    # R
             - 150 * math.exp(-((ph - 0.23) / 0.010) ** 2)         # S
             + 120 * math.exp(-((ph - 0.45) / 0.040) ** 2)         # T
             + random.gauss(0, 15))
        s.append(int(v))
    n += FS
    c.publish(f"ecg/{dev}/raw", json.dumps({"t0": int(t0 * 1000), "fs": FS, "lo": 0, "s": s}))
    time.sleep(max(0.0, 1.0 - (time.time() - t0)))
