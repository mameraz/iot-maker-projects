#!/usr/bin/env python3
"""MQTT (TLS) -> TimescaleDB ingest for the educational IV drip-rate node."""
import json
import os
import ssl
import time

import paho.mqtt.client as mqtt
import psycopg

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_INGEST_USER"]
MQTT_PASS = os.environ["MQTT_INGEST_PASS"]
MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "/certs/ca.crt")

DSN = (
    f"host={os.environ.get('PGHOST', 'timescaledb')} "
    f"port={os.environ.get('PGPORT', '5432')} "
    f"dbname={os.environ['POSTGRES_DB']} "
    f"user={os.environ['POSTGRES_USER']} "
    f"password={os.environ['POSTGRES_PASSWORD']}"
)

STATES = {"waiting", "flowing", "slow", "fast", "no_flow"}
conn = None


def db():
    global conn
    if conn is None or conn.closed:
        conn = psycopg.connect(DSN, autocommit=True)
    return conn


def num(v, lo=None, hi=None):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        if lo is not None and x < lo:
            return None
        if hi is not None and x > hi:
            return None
        return x
    return None


def integer(v, lo=None, hi=None):
    x = num(v, lo, hi)
    if x is None:
        return None
    return int(x)


def flag(v):
    return bool(v) if isinstance(v, bool) else None


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"MQTT connect failed: {reason_code}", flush=True)
        return
    client.subscribe([
        ("telemed/drip/+/telemetry", 0),
        ("telemed/drip/+/event", 1),
        ("telemed/drip/+/status", 1),
    ])
    print("connected and subscribed", flush=True)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 4 or parts[0] != "telemed" or parts[1] != "drip":
        return
    device_id = parts[2]
    kind = parts[3]
    if not device_id or len(device_id) > 64:
        return
    try:
        data = json.loads(msg.payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        print(f"bad JSON on {msg.topic}", flush=True)
        return
    if not isinstance(data, dict):
        return
    try:
        if kind == "telemetry":
            state = data.get("state")
            if state not in STATES:
                state = None
            db().execute(
                """INSERT INTO drip_telemetry
                   (device_id, drops_per_min, ml_per_h, total_drops, volume_ml,
                    state, alarm, acked, drops_per_ml, rssi)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    device_id,
                    num(data.get("drops_per_min"), 0, 600),
                    num(data.get("ml_per_h"), 0, 2000),
                    integer(data.get("total_drops"), 0, 10_000_000),
                    num(data.get("volume_ml"), 0, 100_000),
                    state,
                    flag(data.get("alarm")),
                    flag(data.get("acked")),
                    num(data.get("drops_per_ml"), 1, 120),
                    integer(data.get("rssi"), -120, 0),
                ),
            )
        elif kind in ("event", "status"):
            if kind == "event":
                name = str(data.get("event", "event"))[:64]
            else:
                name = "status_" + str(data.get("status", "unknown"))[:48]
            db().execute(
                "INSERT INTO drip_events (device_id, event, detail) VALUES (%s, %s, %s)",
                (device_id, name, json.dumps(data)[:2000]),
            )
    except psycopg.Error as exc:
        global conn
        print(f"DB error: {exc}", flush=True)
        try:
            if conn is not None:
                conn.close()
        finally:
            conn = None


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="drip-ingest")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.on_connect = on_connect
    client.on_message = on_message
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            print(f"MQTT connect retry: {exc}", flush=True)
            time.sleep(3)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
