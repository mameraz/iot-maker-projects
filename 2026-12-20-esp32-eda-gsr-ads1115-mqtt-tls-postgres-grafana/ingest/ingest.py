import json, os, time
from collections import deque
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
import psycopg

WINDOW_S, RISE_US, REFRACTORY_S = 6.0, 0.05, 4.0


class ScrDetector:
    """Flags a skin-conductance response when SCL rises >= RISE_US above the recent minimum."""

    def __init__(self):
        self.buf = deque()
        self.last = -1e9

    def update(self, t, g):
        self.buf.append((t, g))
        while self.buf and t - self.buf[0][0] > WINDOW_S:
            self.buf.popleft()
        low = min(v for _, v in self.buf)
        if g - low >= RISE_US and t - self.last >= REFRACTORY_S:
            self.last = t
            return g - low
        return None


detectors = {}
conn = None


def db():
    global conn
    if conn is None or conn.closed:
        conn = psycopg.connect(autocommit=True)  # PG* env vars
    return conn


def on_connect(client, userdata, flags, reason_code, properties):
    print("MQTT connected:", reason_code, flush=True)
    client.subscribe("eda/+/telemetry", qos=1)


def on_message(client, userdata, msg):
    try:
        d = json.loads(msg.payload)
        dev = str(d["device"])[:64]
        g = float(d["scl_us"])
        now = time.time()
        t = float(d.get("ts", now))
        if abs(t - now) > 86400:
            t = now
        ts = datetime.fromtimestamp(t, tz=timezone.utc)
        with db().cursor() as cur:
            cur.execute(
                "INSERT INTO eda_readings(ts,device_id,scl_us,min_us,max_us,samples,rssi) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (ts, dev, g, d.get("min_us"), d.get("max_us"), d.get("n"), d.get("rssi")),
            )
            amp = detectors.setdefault(dev, ScrDetector()).update(t, g)
            if amp is not None:
                cur.execute(
                    "INSERT INTO scr_events(ts,device_id,amplitude_us) VALUES (%s,%s,%s) "
                    "ON CONFLICT DO NOTHING",
                    (ts, dev, amp),
                )
    except Exception as e:  # keep running on bad payloads / transient DB errors
        print("message error:", repr(e), flush=True)


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="eda-ingest")
c.username_pw_set(os.environ["MQTT_USER"], os.environ["MQTT_PASSWORD"])
c.tls_set(ca_certs=os.environ["MQTT_CA"])
c.on_connect = on_connect
c.on_message = on_message
c.reconnect_delay_set(min_delay=1, max_delay=30)
c.connect(os.environ["MQTT_HOST"], int(os.environ.get("MQTT_PORT", "8883")), keepalive=30)
c.loop_forever(retry_first_connection=True)
