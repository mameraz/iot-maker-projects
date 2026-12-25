#!/usr/bin/env python3
"""MQTT-over-TLS to TimescaleDB ingest worker for benchtop syringe dosing telemetry.
Educational prototype only — not a certified medical device.
"""

import json
import logging
import os
import ssl
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("dosing-ingest")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_INGEST_USER"]
MQTT_PASS = os.environ["MQTT_INGEST_PASS"]
MQTT_CA = os.environ.get("MQTT_CA_CERT", "/certs/ca.crt")

PG_DSN = (
    f"host={os.environ.get('POSTGRES_HOST', 'timescaledb')} "
    f"port={os.environ.get('POSTGRES_PORT', '5432')} "
    f"dbname={os.environ['POSTGRES_DB']} "
    f"user={os.environ['POSTGRES_USER']} "
    f"password={os.environ['POSTGRES_PASSWORD']}"
)

VALID_STATES = {
    "IDLE",
    "PRIMING",
    "DOSING",
    "PAUSED",
    "FAULT_OCCLUSION",
    "FAULT_OVERDOSE",
    "FAULT_LIMIT_SWITCH",
    "FAULT_ESTOP",
    "FAULT_CAP_EXCEEDED",
}


def connect_db() -> psycopg.Connection:
    while True:
        try:
            conn = psycopg.connect(PG_DSN, autocommit=True)
            log.info("Connected to TimescaleDB")
            return conn
        except Exception as exc:
            log.warning("TimescaleDB unavailable (%s); retrying in 3s", exc)
            time.sleep(3)


db_conn = connect_db()


def insert_telemetry(device_id: str, data: dict) -> None:
    global db_conn
    state = str(data.get("state", "UNKNOWN"))
    if state not in VALID_STATES:
        log.warning("Ignoring unknown state %r from %s", state, device_id)
        return

    ts = datetime.now(timezone.utc)
    params = (
        ts,
        device_id,
        state,
        float(data.get("target_rate_ml_h", 0.0)),
        float(data.get("actual_rate_ml_h", 0.0)),
        float(data.get("cmd_volume_ml", 0.0)),
        float(data.get("grav_volume_ml", 0.0)),
        float(data.get("grav_error_pct", 0.0)),
        float(data.get("hourly_volume_ml", 0.0)),
        float(data.get("scale_grams", 0.0)),
        bool(data.get("limit_ok", False)),
        bool(data.get("estop_ok", False)),
    )
    sql = """
        INSERT INTO dosing_telemetry (
            time, device_id, state, target_rate_ml_h, actual_rate_ml_h,
            cmd_volume_ml, grav_volume_ml, grav_error_pct, hourly_volume_ml,
            scale_grams, limit_ok, estop_ok
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    try:
        with db_conn.cursor() as cur:
            cur.execute(sql, params)
    except psycopg.OperationalError:
        db_conn = connect_db()
        with db_conn.cursor() as cur:
            cur.execute(sql, params)


def insert_fault(device_id: str, fault_code: str, detail: str) -> None:
    global db_conn
    sql = """
        INSERT INTO dosing_faults (time, device_id, fault_code, detail)
        VALUES (%s, %s, %s, %s)
    """
    params = (datetime.now(timezone.utc), device_id, fault_code[:64], detail[:500])
    try:
        with db_conn.cursor() as cur:
            cur.execute(sql, params)
    except psycopg.OperationalError:
        db_conn = connect_db()
        with db_conn.cursor() as cur:
            cur.execute(sql, params)


def on_connect(client: mqtt.Client, _userdata, _flags, reason_code, _properties=None):
    if reason_code == 0:
        log.info("Connected to MQTT broker %s:%d over TLS", MQTT_HOST, MQTT_PORT)
        client.subscribe("dosing/+/telemetry", qos=1)
        client.subscribe("dosing/+/fault", qos=1)
        client.subscribe("dosing/+/status", qos=1)
    else:
        log.error("MQTT connect failed with code %s", reason_code)


def on_message(_client: mqtt.Client, _userdata, msg: mqtt.MQTTMessage):
    parts = msg.topic.split("/")
    if len(parts) != 3 or parts[0] != "dosing":
        return
    device_id, kind = parts[1], parts[2]
    payload_text = msg.payload.decode("utf-8", errors="replace").strip()

    try:
        if kind == "telemetry":
            data = json.loads(payload_text)
            insert_telemetry(device_id, data)
        elif kind == "fault":
            data = json.loads(payload_text)
            insert_fault(
                device_id,
                str(data.get("fault", "FAULT_UNKNOWN")),
                str(data.get("detail", "")),
            )
            log.warning("Fault recorded for %s: %s", device_id, data)
        elif kind == "status" and payload_text.lower() == "offline":
            insert_fault(device_id, "NODE_OFFLINE", "MQTT Last Will triggered")
            log.warning("LWT offline recorded for %s", device_id)
    except Exception as exc:
        log.error("Failed processing %s: %s", msg.topic, exc)


def main() -> None:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="dosing-ingest")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_forever()


if __name__ == "__main__":
    main()
