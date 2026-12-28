#!/usr/bin/env python3
"""Subscribe to PMS5003 MQTT topics over TLS and store documents in MongoDB.

The device identity is taken from the topic, never from the payload.
Numeric fields are range-checked before insert.
"""
import json
import os
import re
import ssl
import sys
import time
from urllib.parse import quote_plus
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from pymongo import MongoClient
from pymongo.errors import PyMongoError

DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
TOPIC_RE = re.compile(r"^air/pms5003/([^/]+)/(telemetry|event|status)$")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_INGEST_USER"]
MQTT_PASS = os.environ["MQTT_INGEST_PASS"]
MQTT_CA = os.environ.get("MQTT_CA_CERT", "/certs/ca.crt")

MONGO_HOST = os.environ.get("MONGO_HOST", "mongo")
MONGO_DB = os.environ.get("MONGO_DB", "airquality")
MONGO_USER = os.environ["MONGO_APP_USER"]
MONGO_PASS = os.environ["MONGO_APP_PASSWORD"]

# Educational PM2.5 bands, ug/m3.
PM25_MODERATE = 15.0
PM25_HIGH = 35.0

NUMERIC_LIMITS = {
    "pm1_0": (0.0, 2000.0),
    "pm2_5": (0.0, 2000.0),
    "pm10": (0.0, 2000.0),
    "n0_3": (0.0, 100000.0),
    "n0_5": (0.0, 100000.0),
    "n1_0": (0.0, 100000.0),
    "n2_5": (0.0, 100000.0),
    "n5_0": (0.0, 100000.0),
    "n10": (0.0, 100000.0),
    "samples": (0.0, 10000.0),
    "bad_frames": (0.0, 100000.0),
    "rssi": (-120.0, 0.0),
    "uptime_s": (0.0, 10**10),
}


def aqi_pm25(conc):
    """US EPA PM2.5 AQI using the May 2024 breakpoints. Educational only."""
    if conc is None or conc < 0:
        return None
    c = int(conc * 10) / 10.0  # truncate to 0.1 ug/m3
    bands = [
        (0.0, 9.0, 0, 50),
        (9.1, 35.4, 51, 100),
        (35.5, 55.4, 101, 150),
        (55.5, 125.4, 151, 200),
        (125.5, 225.4, 201, 300),
        (225.5, 325.4, 301, 500),
    ]
    for clo, chi, ilo, ihi in bands:
        if c <= chi:
            if chi == clo:
                return ilo
            return round((ihi - ilo) / (chi - clo) * (c - clo) + ilo)
    return 500


def band_for(pm25):
    if pm25 <= PM25_MODERATE:
        return "good"
    if pm25 <= PM25_HIGH:
        return "moderate"
    return "high"


def mongo_connect():
    uri = (
        f"mongodb://{quote_plus(MONGO_USER)}:{quote_plus(MONGO_PASS)}@{MONGO_HOST}:27017/"
        f"{MONGO_DB}?authSource={MONGO_DB}"
    )
    client = MongoClient(uri, serverSelectionTimeoutMS=8000)
    client.admin.command("ping")
    return client[MONGO_DB]


def as_number(value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or v < lo or v > hi:  # NaN or out of range
        return None
    return v


def handle_telemetry(db, device, payload):
    doc = {"ts": datetime.now(timezone.utc), "device_id": device}
    for key, (lo, hi) in NUMERIC_LIMITS.items():
        if key not in payload:
            continue
        num = as_number(payload[key], lo, hi)
        if num is None:
            print(f"drop telemetry from {device}: bad {key}", flush=True)
            return
        doc[key] = num
    if "pm2_5" not in doc:
        print(f"drop telemetry from {device}: missing pm2_5", flush=True)
        return
    doc["band"] = band_for(doc["pm2_5"])
    doc["aqi_pm25"] = aqi_pm25(doc["pm2_5"])
    db.pm_readings.insert_one(doc)
    print(f"stored telemetry {device} pm2_5={doc['pm2_5']} aqi={doc['aqi_pm25']}", flush=True)


def handle_event(db, device, payload):
    event = payload.get("event")
    if not isinstance(event, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", event):
        print(f"drop event from {device}: bad event name", flush=True)
        return
    detail = payload.get("detail", "")
    if not isinstance(detail, str):
        detail = ""
    detail = detail[:120]
    db.pm_events.insert_one({
        "ts": datetime.now(timezone.utc),
        "device_id": device,
        "event": event,
        "detail": detail,
    })
    print(f"stored event {device} {event}", flush=True)


def handle_status(db, device, payload):
    state = payload.get("state")
    if state not in ("online", "offline"):
        print(f"drop status from {device}: bad state", flush=True)
        return
    db.pm_status.update_one(
        {"device_id": device},
        {"$set": {"device_id": device, "state": state, "ts": datetime.now(timezone.utc)}},
        upsert=True,
    )
    print(f"stored status {device} {state}", flush=True)


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code != 0 and str(reason_code) not in ("Success", "0"):
        print(f"MQTT connect failed: {reason_code}", flush=True)
        return
    client.subscribe([
        ("air/pms5003/+/telemetry", 1),
        ("air/pms5003/+/event", 1),
        ("air/pms5003/+/status", 1),
    ])
    print("connected and subscribed", flush=True)


def on_message(client, userdata, msg):
    db = userdata["db"]
    m = TOPIC_RE.match(msg.topic)
    if not m:
        return
    device, kind = m.group(1), m.group(2)
    if not DEVICE_RE.match(device):
        print("drop message: bad device id in topic", flush=True)
        return
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        print(f"drop {kind} from {device}: invalid JSON", flush=True)
        return
    if not isinstance(payload, dict):
        print(f"drop {kind} from {device}: JSON is not an object", flush=True)
        return
    try:
        if kind == "telemetry":
            handle_telemetry(db, device, payload)
        elif kind == "event":
            handle_event(db, device, payload)
        else:
            handle_status(db, device, payload)
    except PyMongoError as exc:
        print(f"MongoDB write failed: {exc}", flush=True)


def main():
    db = None
    while db is None:
        try:
            db = mongo_connect()
        except PyMongoError as exc:
            print(f"waiting for MongoDB: {exc}", flush=True)
            time.sleep(3)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pms-ingest")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.tls_insecure_set(False)
    client.user_data_set({"db": db})
    client.on_connect = on_connect
    client.on_message = on_message

    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            print(f"waiting for MQTT broker: {exc}", flush=True)
            time.sleep(3)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
