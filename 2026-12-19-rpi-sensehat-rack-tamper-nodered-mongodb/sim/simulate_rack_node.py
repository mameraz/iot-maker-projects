#!/usr/bin/env python3
"""Simulator for the Raspberry Pi Sense HAT v2 Rack Monitor.

Tests the full Mosquitto TLS -> Node-RED HMAC check -> MongoDB pipeline
without needing physical hardware. Emits:
  1. 3 normal telemetry readings
  2. 1 tampered payload with a bad HMAC (should land in security_rejects)
  3. 1 door-open + chassis-shock tamper excursion (should land in alerts)
  4. 1 high-temperature excursion (should land in alerts)
  5. 1 signed local_ack event (should acknowledge open alerts)
"""

import hashlib
import hmac
import json
import os
import ssl
import sys
import time
from datetime import datetime, timezone

from dotenv import load_dotenv
import paho.mqtt.client as mqtt

load_dotenv(os.environ.get("SIM_ENV_FILE", ".env"))

DEVICE_ID = os.environ.get("MQTT_DEVICE_USER", "rack-pi-01")
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ.get("MQTT_DEVICE_USER", "rack-pi-01")
MQTT_PASS = os.environ.get("MQTT_DEVICE_PASS", "")
MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "./certs/ca.crt")
HMAC_SECRET = os.environ.get("RACK_HMAC_SECRET", "")

if not MQTT_PASS or not HMAC_SECRET:
    print("ERROR: MQTT_DEVICE_PASS and RACK_HMAC_SECRET must be set in .env", file=sys.stderr)
    sys.exit(1)


def sign(payload: dict) -> dict:
    body_str = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    sig = hmac.new(HMAC_SECRET.encode("utf-8"), body_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"body": body_str, "hmac_sha256": sig}


def make_reading(temp_c: float, hum: float, light: int, shock_g: float, state: str) -> dict:
    return {
        "device_id": DEVICE_ID,
        "location": "homelab-rack-a",
        "ts": datetime.now(timezone.utc).isoformat(),
        "temp_c": temp_c,
        "humidity_pct": hum,
        "pressure_hpa": 1013.2,
        "light_clear": light,
        "shock_delta_g": shock_g,
        "door_open": light >= 120,
        "state": state,
        "acknowledged": False,
    }


def main() -> None:
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"{DEVICE_ID}-sim",
    )
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()
    time.sleep(0.5)

    t_topic = f"rack/{DEVICE_ID}/telemetry"
    s_topic = f"rack/{DEVICE_ID}/status"
    e_topic = f"rack/{DEVICE_ID}/event"

    client.publish(s_topic, json.dumps({"device_id": DEVICE_ID, "status": "online"}), qos=1, retain=True)

    print("[sim] Sending 3 normal telemetry samples...")
    for temp in (23.4, 23.6, 23.8):
        msg = sign(make_reading(temp, 45.0, 12, 0.02, "OK"))
        client.publish(t_topic, json.dumps(msg), qos=1)
        time.sleep(1)

    print("[sim] Sending 1 TAMPERED sample with bad HMAC (expect rejection)...")
    bad = {
        "body": json.dumps(make_reading(24.0, 45.0, 10, 0.01, "OK"), sort_keys=True, separators=(",", ":")),
        "hmac_sha256": "0" * 64,
    }
    client.publish(t_topic, json.dumps(bad), qos=1)
    time.sleep(1)

    print("[sim] Sending door-open + chassis-shock ALARM...")
    tamper = sign(make_reading(24.2, 46.0, 420, 0.68, "ALARM"))
    client.publish(t_topic, json.dumps(tamper), qos=1)
    time.sleep(1)

    print("[sim] Sending thermal excursion ALARM (36.8 C)...")
    hot = sign(make_reading(36.8, 48.0, 15, 0.03, "ALARM"))
    client.publish(t_topic, json.dumps(hot), qos=1)
    time.sleep(1)

    print("[sim] Sending signed local_ack event...")
    ack = sign({
        "device_id": DEVICE_ID,
        "location": "homelab-rack-a",
        "event": "local_ack",
        "ts": datetime.now(timezone.utc).isoformat(),
    })
    client.publish(e_topic, json.dumps(ack), qos=1)
    time.sleep(1)

    client.loop_stop()
    client.disconnect()
    print("[sim] Done. Check http://127.0.0.1:1880/rack/summary or mongosh.")


if __name__ == "__main__":
    main()
