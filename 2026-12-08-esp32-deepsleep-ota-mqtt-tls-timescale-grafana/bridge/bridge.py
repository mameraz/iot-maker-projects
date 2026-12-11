import json
import logging
import os
import re
import time

import paho.mqtt.client as mqtt
import psycopg

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bridge")

TOPIC = "sensors/+/env"
DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
SQL = """
INSERT INTO readings (time, device_id, temp_c, humidity_pct, pressure_hpa,
                      vbat_v, rssi_dbm, boot_count, fw_version)
VALUES (now(), %s, %s, %s, %s, %s, %s, %s, %s)
"""


def num(d, key, lo, hi):
    """Return a float within [lo, hi], or None for missing/invalid values."""
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if lo <= v <= hi else None


def integer(d, key, lo, hi):
    v = num(d, key, lo, hi)
    return int(v) if v is not None else None


class Db:
    def __init__(self, dsn):
        self.dsn = dsn
        self.conn = None

    def insert(self, row):
        for attempt in (1, 2):
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = psycopg.connect(self.dsn, autocommit=True, connect_timeout=5)
                self.conn.execute(SQL, row)
                return True
            except psycopg.OperationalError as exc:
                log.warning("DB error (attempt %d): %s", attempt, exc)
                self.conn = None
                time.sleep(1)
        return False


db = Db(os.environ["PG_DSN"])


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        log.error("MQTT connect failed: %s", reason_code)
        return
    log.info("Connected to MQTT, subscribing to %s", TOPIC)
    client.subscribe(TOPIC, qos=0)


def on_message(client, userdata, msg):
    parts = msg.topic.split("/")
    if len(parts) != 3 or not DEVICE_RE.match(parts[1]):
        log.warning("Ignoring topic %r", msg.topic)
        return
    device = parts[1]
    try:
        data = json.loads(msg.payload)
        if not isinstance(data, dict):
            raise ValueError("payload is not an object")
    except (ValueError, UnicodeDecodeError) as exc:
        log.warning("Bad payload from %s: %s", device, exc)
        return

    row = (
        device,
        num(data, "temp_c", -40, 85),
        num(data, "humidity_pct", 0, 100),
        num(data, "pressure_hpa", 300, 1100),
        num(data, "vbat_v", 0, 5),
        integer(data, "rssi_dbm", -120, 0),
        integer(data, "boot", 0, 2**31 - 1),
        integer(data, "fw", 0, 1_000_000),
    )
    if db.insert(row):
        log.info("inserted %s temp=%s rh=%s", device, row[1], row[2])
    else:
        log.error("dropped reading from %s", device)


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="tsdb-bridge")
    client.username_pw_set(os.environ["MQTT_USER"], os.environ["MQTT_PASS"])
    client.tls_set(ca_certs=os.environ["MQTT_CA"])   # verifies server cert + hostname
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect_async(os.environ["MQTT_HOST"], int(os.environ.get("MQTT_PORT", "8883")), keepalive=60)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
