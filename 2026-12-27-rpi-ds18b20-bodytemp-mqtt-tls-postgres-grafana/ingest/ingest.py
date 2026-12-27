#!/usr/bin/env python3
"""MQTT (TLS) -> PostgreSQL ingest for the body-temperature trend logger."""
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
    f"host={os.environ.get('PGHOST', 'postgres')} "
    f"port={os.environ.get('PGPORT', '5432')} "
    f"dbname={os.environ['POSTGRES_DB']} "
    f"user={os.environ['POSTGRES_USER']} "
    f"password={os.environ['POSTGRES_PASSWORD']}"
)

STATES = {"normal", "fever", "low", "probe_off", "probe_fault"}
conn = None


def db():
    global conn
    if conn is None or conn.closed:
        conn = psycopg.connect(DSN, autocommit=True)
    return conn


def num(v, lo=-60.0, hi=130.0):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if lo <= v <= hi else None


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"MQTT connect failed: {reason_code}", flush=True)
        return
    client.subscribe([
        ("telemed/bodytemp/+/telemetry", 0),
        ("telemed/bodytemp/+/event", 1),
        ("telemed/bodytemp/+/status", 1),
    ])
    print("connected and subscribed", flush=True)


def on_message(client, userdata, msg):
    global conn
    parts = msg.topic.split("/")
    if len(parts) != 4 or parts[0] != "telemed" or parts[1] != "bodytemp":
        return
    # Trust the topic (protected by the broker ACL), not the payload.
    device_id = parts[2][:64]
    kind = parts[3]
    try:
        data = json.loads(msg.payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        print(f"bad JSON on {msg.topic}", flush=True)
        return
    if not isinstance(data, dict):
        return
    try:
        if kind == "telemetry":
            state = data.get("state") if data.get("state") in STATES else "unknown"
            alarms = data.get("alarms") or []
            if not isinstance(alarms, list):
                alarms = []
            db().execute(
                """INSERT INTO bodytemp_readings
                   (device_id, probe_c, probe_avg_c, ambient_c, delta_c, rate_c_per_h,
                    probe_ok, state, alarm_active, acknowledged, alarms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    device_id,
                    num(data.get("probe_c")),
                    num(data.get("probe_avg_c")),
                    num(data.get("ambient_c")),
                    num(data.get("delta_c"), -100.0, 100.0),
                    num(data.get("rate_c_per_h"), -100.0, 100.0),
                    bool(data.get("probe_ok")),
                    state,
                    bool(data.get("alarm_active")),
                    bool(data.get("acknowledged")),
                    ",".join(str(a) for a in alarms)[:200],
                ),
            )
        elif kind in ("event", "status"):
            name = data.get("event") if kind == "event" else f"status_{data.get('status', 'unknown')}"
            db().execute(
                "INSERT INTO bodytemp_events (device_id, event, detail) VALUES (%s, %s, %s)",
                (device_id, str(name)[:64], json.dumps(data)[:2000]),
            )
    except psycopg.Error as exc:
        print(f"DB error: {exc}", flush=True)
        try:
            if conn is not None:
                conn.close()
        finally:
            conn = None


def main():
    while True:
        try:
            db()
            break
        except psycopg.Error as exc:
            print(f"waiting for database: {exc}", flush=True)
            time.sleep(3)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="bodytemp-ingest")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 60)
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
            break
        except OSError as exc:
            print(f"waiting for broker: {exc}", flush=True)
            time.sleep(3)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
