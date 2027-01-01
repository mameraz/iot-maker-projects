import json
import os
import re
import ssl
import time
import paho.mqtt.client as mqtt
import psycopg

MQTT_HOST = os.environ["MQTT_HOST"]
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_INGEST_USER"]
MQTT_PASS = os.environ["MQTT_INGEST_PASS"]
CA_CERT = os.environ.get("MQTT_CA_CERT", "/certs/ca.crt")

DB_DSN = (
    f"host={os.environ['POSTGRES_HOST']} "
    f"port={os.environ.get('POSTGRES_PORT', '5432')} "
    f"dbname={os.environ['POSTGRES_DB']} "
    f"user={os.environ['POSTGRES_USER']} "
    f"password={os.environ['POSTGRES_PASSWORD']}"
)

TOPIC_RE = re.compile(r"^biomed/ppg/([a-zA-Z0-9_-]+)/(summary|status)$")


def connect_db():
    while True:
        try:
            conn = psycopg.connect(DB_DSN, autocommit=True)
            print("Connected to TimescaleDB")
            return conn
        except Exception as exc:
            print(f"Waiting for TimescaleDB: {exc}")
            time.sleep(2)


db_conn = connect_db()


def on_connect(client, userdata, flags, reason_code, properties):
    print(f"MQTT connected: {reason_code}")
    client.subscribe("biomed/ppg/+/summary", qos=1)
    client.subscribe("biomed/ppg/+/status", qos=1)


def on_message(client, userdata, msg):
    global db_conn
    match = TOPIC_RE.match(msg.topic)
    if not match:
        return
    device_id, kind = match.group(1), match.group(2)

    try:
        if kind == "status":
            status = msg.payload.decode("utf-8", errors="replace").strip()[:32]
            with db_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO device_status (device_id, status) VALUES (%s, %s)",
                    (device_id, status),
                )
            print(f"[status] {device_id}: {status}")
            return

        data = json.loads(msg.payload.decode("utf-8"))
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ppg_summary (
                    device_id, finger, bpm, ibi_ms, rmssd_ms, sdnn_ms,
                    pnn50_pct, perfusion_index_pct, beats_in_window, rssi_dbm
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    device_id,  # authoritative identity from ACL-enforced topic
                    bool(data["finger"]),
                    float(data["bpm"]),
                    float(data["ibi_ms"]),
                    float(data["rmssd_ms"]),
                    float(data["sdnn_ms"]),
                    float(data["pnn50_pct"]),
                    float(data["perfusion_index_pct"]),
                    int(data["beats_in_window"]),
                    int(data["rssi_dbm"]),
                ),
            )
    except psycopg.OperationalError:
        db_conn = connect_db()
    except Exception as exc:
        print(f"Failed to process {msg.topic}: {exc}")


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ppg-timescale-ingest")
client.username_pw_set(MQTT_USER, MQTT_PASS)
client.tls_set(ca_certs=CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
client.on_connect = on_connect
client.on_message = on_message
client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
client.loop_forever()
