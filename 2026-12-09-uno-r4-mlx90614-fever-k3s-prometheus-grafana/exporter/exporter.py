import json, logging, os, ssl, time
import paho.mqtt.client as mqtt
from prometheus_client import Counter, Gauge, start_http_server

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
HOST = os.environ.get("MQTT_HOST", "mosquitto.vitals.svc")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USER, PASS = os.environ["MQTT_USER"], os.environ["MQTT_PASS"]
CA = os.environ.get("MQTT_CA", "/certs/ca.crt")
L = ["patient", "device"]

core = Gauge("vitals_est_core_temp_celsius", "Estimated core temperature (educational)", L)
skin = Gauge("vitals_skin_temp_celsius", "Forehead IR skin temperature", L)
amb = Gauge("vitals_ambient_temp_celsius", "Sensor ambient temperature", L)
dist = Gauge("vitals_measure_distance_cm", "Distance at measurement", L)
rssi = Gauge("vitals_wifi_rssi_dbm", "Station Wi-Fi RSSI", L)
last_read = Gauge("vitals_last_reading_timestamp_seconds", "Unix time of last temp reading", L)
last_seen = Gauge("vitals_last_seen_timestamp_seconds", "Unix time of last message", L)
msgs = Counter("vitals_mqtt_messages_total", "Valid MQTT messages", ["kind"])
bad = Counter("vitals_mqtt_bad_messages_total", "Rejected MQTT messages")

def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        logging.error("MQTT connect failed: %s", reason_code)
        return
    logging.info("MQTT connected; subscribing vitals/+/+")
    client.subscribe("vitals/+/+", qos=1)

def on_message(client, userdata, msg):
    try:
        _, patient, kind = msg.topic.split("/")
        d = json.loads(msg.payload)
        dev, now = str(d["device"])[:32], time.time()
        last_seen.labels(patient, dev).set(now)
        if kind == "temp":
            core.labels(patient, dev).set(float(d["est_core_c"]))
            skin.labels(patient, dev).set(float(d["skin_c"]))
            dist.labels(patient, dev).set(float(d["dist_cm"]))
            last_read.labels(patient, dev).set(now)
        elif kind == "status":
            amb.labels(patient, dev).set(float(d["ambient_c"]))
            rssi.labels(patient, dev).set(float(d["rssi"]))
        else:
            raise ValueError(f"unknown kind {kind}")
        msgs.labels(kind).inc()
    except (ValueError, KeyError, TypeError) as e:
        bad.inc()
        logging.warning("bad message on %s: %s", msg.topic, e)

if __name__ == "__main__":
    start_http_server(9105)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="vitals-exporter")
    c.username_pw_set(USER, PASS)
    c.tls_set(ca_certs=CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    c.on_connect, c.on_message = on_connect, on_message
    c.reconnect_delay_set(min_delay=1, max_delay=30)
    c.connect(HOST, PORT, keepalive=30)
    c.loop_forever(retry_first_connection=True)
