#!/usr/bin/env python3
"""Raspberry Pi Sense HAT v2 Server-Rack Environmental & Tamper Monitor.

Publishes temperature, humidity, pressure, ambient light (TCS34725 on v2),
and accelerometer shock/tilt metrics over MQTT TLS 1.2+ with HMAC-SHA256
payload signing. Displays live status on the 8x8 LED matrix and supports
local alarm acknowledgement via the Sense HAT joystick middle button.
"""

import hashlib
import hmac
import json
import math
import os
import signal
import ssl
import sys
import threading
import time
from datetime import datetime, timezone

from dotenv import load_dotenv
import paho.mqtt.client as mqtt
from sense_hat import SenseHat

load_dotenv(os.environ.get("PI_ENV_FILE", "pi.env"))

DEVICE_ID = os.environ.get("DEVICE_ID", "rack-pi-01")
RACK_LOCATION = os.environ.get("RACK_LOCATION", "homelab-rack-a")
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASS = os.environ.get("MQTT_PASS", "")
MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "./ca.crt")
HMAC_SECRET = os.environ.get("RACK_HMAC_SECRET", "")

PUBLISH_INTERVAL = float(os.environ.get("PUBLISH_INTERVAL_SEC", "5"))
CPU_TEMP_COMP_FACTOR = float(os.environ.get("CPU_TEMP_COMP_FACTOR", "1.5"))
TEMP_WARN_C = float(os.environ.get("TEMP_WARN_C", "30.0"))
TEMP_ALARM_C = float(os.environ.get("TEMP_ALARM_C", "35.0"))
LIGHT_DOOR_OPEN = int(os.environ.get("LIGHT_DOOR_OPEN_THRESHOLD", "120"))
SHOCK_DELTA_G = float(os.environ.get("SHOCK_DELTA_G_THRESHOLD", "0.35"))

TELEMETRY_TOPIC = f"rack/{DEVICE_ID}/telemetry"
STATUS_TOPIC = f"rack/{DEVICE_ID}/status"
EVENT_TOPIC = f"rack/{DEVICE_ID}/event"
CMD_TOPIC = f"rack/{DEVICE_ID}/cmd"

if not MQTT_USER or not MQTT_PASS or not HMAC_SECRET:
    print("ERROR: MQTT_USER, MQTT_PASS, and RACK_HMAC_SECRET must be set in pi.env", file=sys.stderr)
    sys.exit(1)

stop_event = threading.Event()
ack_lock = threading.Lock()
alarm_acknowledged = False


def sign_payload(payload_dict: dict) -> dict:
    """Wrap payload as a signed envelope so HMAC-SHA256 verifies identically across Python and Node.js."""
    body_str = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
    sig = hmac.new(HMAC_SECRET.encode("utf-8"), body_str.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"body": body_str, "hmac_sha256": sig}


def read_cpu_temp_c() -> float | None:
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", "r", encoding="utf-8") as fh:
            return int(fh.read().strip()) / 1000.0
    except OSError:
        return None


def read_compensated_temp_c(sense: SenseHat) -> float:
    t_hum = sense.get_temperature_from_humidity()
    t_pres = sense.get_temperature_from_pressure()
    raw_t = (t_hum + t_pres) / 2.0
    cpu_t = read_cpu_temp_c()
    if cpu_t is not None and CPU_TEMP_COMP_FACTOR > 0:
        return round(raw_t - ((cpu_t - raw_t) / CPU_TEMP_COMP_FACTOR), 2)
    return round(raw_t, 2)


def read_light_clear(sense: SenseHat) -> int | None:
    """Read TCS34725 clear channel on Sense HAT v2; returns None on v1."""
    try:
        colour = sense.colour
        if colour is None:
            return None
        _r, _g, _b, clear = colour.colour
        return int(clear)
    except (AttributeError, OSError, RuntimeError):
        return None


def sample_peak_shock_g(sense: SenseHat, duration_s: float = 0.5) -> float:
    """Sample accelerometer briefly to catch door slams or chassis bumps."""
    peak_delta = 0.0
    end_t = time.monotonic() + duration_s
    while time.monotonic() < end_t and not stop_event.is_set():
        acc = sense.get_accelerometer_raw()
        mag = math.sqrt(acc["x"] ** 2 + acc["y"] ** 2 + acc["z"] ** 2)
        delta = abs(mag - 1.0)
        if delta > peak_delta:
            peak_delta = delta
        time.sleep(0.05)
    return round(peak_delta, 3)


def draw_status_matrix(sense: SenseHat, state: str, blink_on: bool) -> None:
    g = (0, 90, 0)
    a = (140, 80, 0)
    r = (160, 0, 0)
    o = (0, 0, 0)
    if state == "ALARM":
        color = r if blink_on else o
    elif state == "WARN":
        color = a
    else:
        color = g
    pixels = [o] * 64
    for row in range(2, 6):
        for col in range(2, 6):
            pixels[row * 8 + col] = color
    sense.set_pixels(pixels)


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        print(f"[mqtt] connected to {MQTT_HOST}:{MQTT_PORT} as {MQTT_USER}")
        client.subscribe(CMD_TOPIC, qos=1)
        online_msg = json.dumps({
            "device_id": DEVICE_ID,
            "status": "online",
            "ts": datetime.now(timezone.utc).isoformat(),
        })
        client.publish(STATUS_TOPIC, online_msg, qos=1, retain=True)
    else:
        print(f"[mqtt] connection failed: reason_code={reason_code}", file=sys.stderr)


def on_message(client, userdata, msg):
    global alarm_acknowledged
    try:
        data = json.loads(msg.payload.decode("utf-8"))
        if data.get("action") == "ack":
            with ack_lock:
                alarm_acknowledged = True
            print("[cmd] remote alarm acknowledge received")
    except Exception as exc:
        print(f"[cmd] ignoring malformed command: {exc}", file=sys.stderr)


def main() -> None:
    global alarm_acknowledged
    sense = SenseHat()
    sense.low_light = True
    sense.clear()

    try:
        sense.colour.gain = 4
        sense.colour.integration_cycles = 16
    except AttributeError:
        print("[sensor] Sense HAT v1 detected (no TCS34725 colour sensor); light_clear will be null")

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"{DEVICE_ID}-{int(time.time())}",
    )
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.tls_insecure_set(False)

    lwt_payload = json.dumps({"device_id": DEVICE_ID, "status": "offline"})
    client.will_set(STATUS_TOPIC, payload=lwt_payload, qos=1, retain=True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=2, max_delay=30)
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()

    def handle_joystick(event):
        global alarm_acknowledged
        if event.action == "pressed" and event.direction == "middle":
            with ack_lock:
                alarm_acknowledged = True
            ack_event = sign_payload({
                "device_id": DEVICE_ID,
                "location": RACK_LOCATION,
                "event": "local_ack",
                "ts": datetime.now(timezone.utc).isoformat(),
            })
            client.publish(EVENT_TOPIC, json.dumps(ack_event), qos=1)
            print("[joystick] local alarm acknowledged")

    sense.stick.direction_middle = handle_joystick

    def handle_sig(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    blink = True
    try:
        while not stop_event.is_set():
            temp_c = read_compensated_temp_c(sense)
            humidity_pct = round(sense.get_humidity(), 2)
            pressure_hpa = round(sense.get_pressure(), 2)
            light_clear = read_light_clear(sense)
            shock_g = sample_peak_shock_g(sense, duration_s=0.5)

            door_open = light_clear is not None and light_clear >= LIGHT_DOOR_OPEN
            shock_alert = shock_g >= SHOCK_DELTA_G
            temp_alarm = temp_c >= TEMP_ALARM_C
            temp_warn = temp_c >= TEMP_WARN_C

            if door_open or shock_alert or temp_alarm:
                state = "ALARM"
            elif temp_warn:
                state = "WARN"
            else:
                state = "OK"
                with ack_lock:
                    alarm_acknowledged = False

            with ack_lock:
                is_acked = alarm_acknowledged

            draw_status_matrix(sense, "WARN" if (state == "ALARM" and is_acked) else state, blink)
            blink = not blink

            payload = sign_payload({
                "device_id": DEVICE_ID,
                "location": RACK_LOCATION,
                "ts": datetime.now(timezone.utc).isoformat(),
                "temp_c": temp_c,
                "humidity_pct": humidity_pct,
                "pressure_hpa": pressure_hpa,
                "light_clear": light_clear,
                "shock_delta_g": shock_g,
                "door_open": door_open,
                "state": state,
                "acknowledged": is_acked,
            })

            info = client.publish(TELEMETRY_TOPIC, json.dumps(payload), qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                print(f"[mqtt] publish error rc={info.rc}", file=sys.stderr)

            wait_s = max(0.5, PUBLISH_INTERVAL - 0.5)
            stop_event.wait(wait_s)
    finally:
        sense.clear()
        offline_msg = json.dumps({
            "device_id": DEVICE_ID,
            "status": "offline",
            "ts": datetime.now(timezone.utc).isoformat(),
        })
        client.publish(STATUS_TOPIC, offline_msg, qos=1, retain=True)
        client.loop_stop()
        client.disconnect()
        print("[exit] clean shutdown")


if __name__ == "__main__":
    main()
