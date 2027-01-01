"""MQTT (TLS) -> TimescaleDB ingest for lab/incubator/+/telemetry, with a deviation warning."""
import json
import logging
import os
import time
from collections import defaultdict
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ.get("MQTT_USER", "ingest")
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]
MQTT_CA = os.environ.get("MQTT_CA", "/certs/ca.crt")
DB_CONNINFO = psycopg.conninfo.make_conninfo(
    host=os.environ.get("DB_HOST", "timescaledb"),
    dbname=os.environ.get("DB_NAME", "incubator"),
    user=os.environ.get("DB_USER", "ingest"),
    password=os.environ["DB_PASSWORD"],
)
DEV_C = float(os.environ.get("DEVIATION_ALERT_C", "1.0"))
DEV_SAMPLES = int(os.environ.get("DEVIATION_ALERT_SAMPLES", "12"))
TOPIC = "lab/incubator/+/telemetry"

INSERT = """
INSERT INTO incubator_telemetry
  (time, device_id, temp_c, setpoint_c, output_pct, p_term, i_term, d_term, kp, ki, kd, state, rssi)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


def num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class Db:
    def __init__(self, conninfo):
        self.conninfo = conninfo
        self.conn = None

    def insert(self, row):
        for attempt in range(3):
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = psycopg.connect(self.conninfo, autocommit=True)
                    log.info("connected to TimescaleDB")
                with self.conn.cursor() as cur:
                    cur.execute(INSERT, row)
                return True
            except psycopg.OperationalError as exc:
                log.warning("DB error (attempt %d): %s", attempt + 1, exc)
                self.conn = None
                time.sleep(2)
        log.error("dropped one row after retries")
        return False


db = Db(DB_CONNINFO)
deviating = defaultdict(int)


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        log.error("MQTT connect failed: %s", reason_code)
        return
    client.subscribe(TOPIC, qos=0)
    log.info("subscribed to %s", TOPIC)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 4:
        return
    device = parts[2]
    try:
        data = json.loads(msg.payload)
    except (ValueError, UnicodeDecodeError):
        log.warning("bad JSON from %s", device)
        return
    if not isinstance(data, dict):
        return

    temp, sp = num(data.get("t")), num(data.get("sp"))
    state = str(data.get("state", ""))[:32]
    rssi = data.get("rssi") if isinstance(data.get("rssi"), int) else None
    row = (datetime.now(timezone.utc), device, temp, sp, num(data.get("out")),
           num(data.get("p")), num(data.get("i")), num(data.get("d")),
           num(data.get("kp")), num(data.get("ki")), num(data.get("kd")), state, rssi)
    db.insert(row)

    if state != "run":
        if state in ("sensor_fault", "overtemp"):
            log.warning("ALERT %s state=%s", device, state)
        deviating[device] = 0
    elif temp is not None and sp is not None and abs(temp - sp) > DEV_C:
        deviating[device] += 1
        if deviating[device] == DEV_SAMPLES:
            log.warning("ALERT %s off setpoint by %.2f C for %d samples", device, temp - sp, DEV_SAMPLES)
    else:
        deviating[device] = 0


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ingest-incubator")
    client.username_pw_set(MQTT_USER, MQTT_PASSWORD)
    client.tls_set(ca_certs=MQTT_CA)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            log.warning("broker not reachable yet: %s", exc)
            time.sleep(3)
    client.loop_forever()


if __name__ == "__main__":
    main()
