import json, logging, os, time
from collections import defaultdict, deque
from datetime import datetime, timezone
from urllib.parse import quote_plus

import paho.mqtt.client as mqtt
from pymongo import MongoClient
from pymongo.errors import CollectionInvalid

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
env = os.environ
SPO2_LOW = float(env.get("SPO2_LOW", 92))
HR_LOW, HR_HIGH = float(env.get("HR_LOW", 50)), float(env.get("HR_HIGH", 120))
WINDOW, COOLDOWN_S = 3, 60

uri = (f"mongodb://{quote_plus(env['MONGO_USER'])}:{quote_plus(env['MONGO_PASS'])}"
       "@mongo:27017/telemed?authSource=telemed")
db = MongoClient(uri).telemed
try:
    db.create_collection(
        "vitals",
        timeseries={"timeField": "ts", "metaField": "meta", "granularity": "seconds"},
        expireAfterSeconds=60 * 60 * 24 * 30,  # keep 30 days
    )
except CollectionInvalid:
    pass  # already exists

windows = defaultdict(lambda: deque(maxlen=WINDOW))
last_alert = defaultdict(float)


def check_alert(client, pid, doc):
    if doc["hr"] is None or doc["spo2"] is None:
        return
    win = windows[pid]
    win.append(doc)
    if len(win) < WINDOW:
        return
    reasons = []
    if all(d["spo2"] < SPO2_LOW for d in win):
        reasons.append(f"SpO2 < {SPO2_LOW:g}% for {WINDOW} readings")
    if all(not (HR_LOW <= d["hr"] <= HR_HIGH) for d in win):
        reasons.append(f"HR outside {HR_LOW:g}-{HR_HIGH:g} bpm for {WINDOW} readings")
    now = time.time()
    if reasons and now - last_alert[pid] > COOLDOWN_S:
        last_alert[pid] = now
        payload = {"patient": pid, "reasons": reasons, "hr": doc["hr"], "spo2": doc["spo2"],
                   "ts": doc["ts"].isoformat()}
        db.alerts.insert_one({**payload, "ts": doc["ts"]})
        client.publish(f"clinic/alerts/{pid}", json.dumps(payload), qos=1)
        logging.warning("ALERT %s", payload)


def on_connect(client, userdata, flags, reason_code, properties):
    logging.info("MQTT connected: %s", reason_code)
    client.subscribe("clinic/vitals/+", qos=1)


def on_message(client, userdata, msg):
    try:
        d = json.loads(msg.payload)
    except ValueError:
        logging.warning("bad JSON on %s", msg.topic)
        return
    pid = msg.topic.rsplit("/", 1)[-1]
    doc = {
        "ts": datetime.now(timezone.utc),
        "meta": {"patient": pid, "device": str(d.get("device", "?"))},
        "hr": float(d["hr"]) if d.get("hr_valid") else None,
        "spo2": float(d["spo2"]) if d.get("spo2_valid") else None,
        "ir": d.get("ir"),
    }
    db.vitals.insert_one(dict(doc))
    check_alert(client, pid, doc)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="telemed-ingest")
client.username_pw_set(env["MQTT_USER"], env["MQTT_PASS"])
client.tls_set(ca_certs="/certs/ca.crt")  # verifies the broker cert and the hostname "mosquitto"
client.on_connect, client.on_message = on_connect, on_message
while True:
    try:
        client.connect(env.get("MQTT_HOST", "mosquitto"), int(env.get("MQTT_PORT", 8883)))
        break
    except OSError as e:
        logging.info("broker not ready (%s), retrying", e)
        time.sleep(3)
client.loop_forever()
