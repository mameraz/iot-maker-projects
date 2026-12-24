#!/usr/bin/env python3
"""MQTT (TLS) -> TimescaleDB ingest for the fridge monitor."""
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
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"MQTT connect failed: {reason_code}", flush=True)
        return
    client.subscribe([("home/fridge/+/telemetry", 0), ("home/fridge/+/event", 1), ("home/fridge/+/status", 1)])
    print("connected and subscribed", flush=True)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 4 or parts[0] != "home" or parts[1] != "fridge":
        return
    device_from_topic = parts[2]
    kind = parts[3]
    try:
        data = json.loads(msg.payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        print(f"bad JSON on {msg.topic}", flush=True)
        return
    if not isinstance(data, dict):
        return
    # Trust the topic, not the payload, for device identity.
    device_id = device_from_topic
    try:
        if kind == "telemetry":
            alarms = data.get("alarms") or []
            db().execute(
                """INSERT INTO fridge_telemetry
                   (device_id, temp_c, temp_avg_c, humidity_pct, pressure_hpa, dew_point_c,
                    light_clear, vibration_g, door_open, door_open_s, door_open_count,
                    compressor_on, alarm_active, acknowledged, alarms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    device_id, num(data.get("temp_c")), num(data.get("temp_avg_c")),
                    num(data.get("humidity_pct")), num(data.get("pressure_hpa")), num(data.get("dew_point_c")),
                    num(data.get("light_clear")), num(data.get("vibration_g")),
                    bool(data.get("door_open")), num(data.get("door_open_s")),
                    int(data.get("door_open_count") or 0), bool(data.get("compressor_on")),
                    bool(data.get("alarm_active")), bool(data.get("acknowledged")),
                    ",".join(str(a) for a in alarms)[:200],
                ),
            )
        elif kind in ("event", "status"):
            name = data.get("event") if kind == "event" else f"status_{data.get('status', 'unknown')}"
            db().execute(
                "INSERT INTO fridge_events (device_id, event, detail) VALUES (%s, %s, %s)",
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

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fridge-ingest")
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
