#!/usr/bin/env python3
"""MQTT (TLS) -> TimescaleDB ingest for the educational spirometry node."""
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

conn = None


def db():
    global conn
    if conn is None or conn.closed:
        conn = psycopg.connect(DSN, autocommit=True)
    return conn


def num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def flag(v):
    return bool(v) if isinstance(v, bool) else None


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"MQTT connect failed: {reason_code}", flush=True)
        return
    client.subscribe([
        ("telemed/spiro/+/telemetry", 0),
        ("telemed/spiro/+/event", 1),
        ("telemed/spiro/+/status", 1),
    ])
    print("connected and subscribed", flush=True)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 4 or parts[0] != "telemed" or parts[1] != "spiro":
        return
    device_id = parts[2]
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
            db().execute(
                """INSERT INTO spiro_telemetry
                   (device_id, pressure_kpa, flow_lps, flow_l_min, resp_bpm,
                    maneuver_active, armed, last_pef_l_min)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    device_id,
                    num(data.get("pressure_kpa")),
                    num(data.get("flow_lps")),
                    num(data.get("flow_l_min")),
                    num(data.get("resp_bpm")),
                    flag(data.get("maneuver_active")),
                    flag(data.get("armed")),
                    num(data.get("last_pef_l_min")),
                ),
            )
        elif kind == "event" and data.get("event") == "maneuver":
            db().execute(
                """INSERT INTO spiro_maneuvers
                   (device_id, pef_l_min, fev1_l, fvc_l, fev1_fvc, duration_s)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (
                    device_id,
                    num(data.get("pef_l_min")),
                    num(data.get("fev1_l")),
                    num(data.get("fvc_l")),
                    num(data.get("fev1_fvc")),
                    num(data.get("duration_s")),
                ),
            )
            db().execute(
                "INSERT INTO spiro_events (device_id, event, detail) VALUES (%s, %s, %s)",
                (device_id, "maneuver", json.dumps(data)[:2000]),
            )
        elif kind in ("event", "status"):
            name = data.get("event") if kind == "event" else "status_" + str(data.get("status", "unknown"))
            db().execute(
                "INSERT INTO spiro_events (device_id, event, detail) VALUES (%s, %s, %s)",
                (device_id, str(name)[:64], json.dumps(data)[:2000]),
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
    while True:
        try:
            db()
            break
        except psycopg.Error as exc:
            print(f"waiting for database: {exc}", flush=True)
            time.sleep(3)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="spiro-ingest")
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
