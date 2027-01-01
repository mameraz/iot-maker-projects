#!/usr/bin/env python3
"""Raspberry Pi + Sense HAT v2 heading and tilt alignment monitor.

Reads the magnetometer heading and the accelerometer, compares the heading with a
joystick-set target, draws the error on the 8x8 LED matrix, and publishes JSON
over MQTT with TLS.
"""
import json
import math
import os
import signal
import ssl
import time
from collections import deque

import paho.mqtt.client as mqtt


def env_float(name, default):
    raw = os.environ.get(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    return float(raw)


DEVICE_ID = os.environ.get("DEVICE_ID", "heading-01")
MQTT_HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASS = os.environ["MQTT_PASS"]
MQTT_CA_CERT = os.environ.get("MQTT_CA_CERT", "/etc/heading/ca.crt")

SAMPLE_S = env_float("SAMPLE_S", 0.2)
PUBLISH_S = env_float("PUBLISH_S", 2.0)
AVG_WINDOW = max(1, int(env_float("AVG_WINDOW", 10)))
ALIGN_TOL_DEG = env_float("ALIGN_TOL_DEG", 3.0)
LEVEL_TOL_DEG = env_float("LEVEL_TOL_DEG", 5.0)
NUDGE_DEG = env_float("NUDGE_DEG", 1.0)
DISTURB_FRAC = env_float("DISTURB_FRAC", 0.25)
BASELINE_SAMPLES = max(5, int(env_float("BASELINE_SAMPLES", 25)))
DECLINATION_DEG = env_float("DECLINATION_DEG", 0.0)

_target_raw = os.environ.get("TARGET_DEG", "").strip()
target = None if _target_raw == "" else float(_target_raw) % 360.0

BASE = f"maker/heading/{DEVICE_ID}"
running = True


def stop(signum, frame):
    global running
    running = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)


def wrap360(deg):
    return deg % 360.0


def heading_error(heading, target_deg):
    """Signed error in (-180, 180]. Positive means the heading is clockwise of the target."""
    return (heading - target_deg + 180.0) % 360.0 - 180.0


def circular_mean(samples):
    if not samples:
        return None
    s = sum(math.sin(math.radians(v)) for v in samples)
    c = sum(math.cos(math.radians(v)) for v in samples)
    if abs(s) < 1e-12 and abs(c) < 1e-12:
        return samples[-1]
    return wrap360(math.degrees(math.atan2(s, c)))


def tilt_from_accel(ax, ay, az):
    mag = math.sqrt(ax * ax + ay * ay + az * az)
    if mag < 0.2:
        return None
    cos_t = max(-1.0, min(1.0, az / mag))
    return math.degrees(math.acos(cos_t))


# 5x7 style arrow pointing up (toward the top of the Sense HAT, the side opposite the GPIO header... 
# the matrix origin is the corner nearest the LEDs' top-left when the HDMI ports are at the bottom).
ARROW_UP = [
    (3, 1), (4, 1),
    (2, 2), (3, 2), (4, 2), (5, 2),
    (1, 3), (2, 3), (3, 3), (4, 3), (5, 3), (6, 3),
    (3, 4), (4, 4),
    (3, 5), (4, 5),
    (3, 6), (4, 6),
]
ARROW_RIGHT = [(y, 7 - x) for x, y in ARROW_UP]
ARROW_DOWN = [(7 - x, 7 - y) for x, y in ARROW_UP]
ARROW_LEFT = [(7 - y, x) for x, y in ARROW_UP]

GREEN = (0, 180, 0)
AMBER = (200, 120, 0)
RED = (180, 0, 0)
BLUE = (0, 40, 180)
WHITE = (120, 120, 120)
OFF = (0, 0, 0)


def draw(sense, error, aligned, disturbed, has_target):
    pixels = [OFF] * 64
    if disturbed:
        colour = BLUE
    elif not has_target:
        colour = WHITE
    elif aligned:
        colour = GREEN
    elif error is not None and abs(error) <= 15:
        colour = AMBER
    else:
        colour = RED

    if not has_target or aligned:
        shape = [(x, y) for x in range(2, 6) for y in range(2, 6)] if aligned else [(3, 3), (4, 3), (3, 4), (4, 4)]
    elif error is None:
        shape = [(3, 3), (4, 3), (3, 4), (4, 4)]
    elif error > 0:
        # Heading is clockwise of the target: turn the platform counter-clockwise, arrow points left.
        shape = ARROW_LEFT
    else:
        shape = ARROW_RIGHT

    for x, y in shape:
        if 0 <= x < 8 and 0 <= y < 8:
            pixels[y * 8 + x] = colour
    if disturbed:
        pixels[0] = BLUE
        pixels[7] = BLUE
    sense.set_pixels(pixels)


def main():
    global target
    from sense_hat import SenseHat

    sense = SenseHat()
    sense.low_light = True
    # Compass needs the magnetometer; orientation uses accel + gyro.
    sense.set_imu_config(True, True, True)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(
        f"{BASE}/status",
        json.dumps({"device_id": DEVICE_ID, "status": "offline"}),
        qos=1,
        retain=True,
    )
    client.reconnect_delay_set(1, 60)
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()

    def publish_event(kind, **fields):
        payload = {"device_id": DEVICE_ID, "event": kind, "ts": time.time()}
        payload.update(fields)
        client.publish(f"{BASE}/event", json.dumps(payload), qos=1)
        print("[event]", payload, flush=True)

    online_sent = False
    headings = deque(maxlen=AVG_WINDOW)
    baseline_buf = []
    baseline = None
    prev_state = None
    last_publish = 0.0
    latest_heading = None

    print(f"heading monitor {DEVICE_ID} starting", flush=True)
    try:
        while running:
            loop_start = time.monotonic()
            if not online_sent and client.is_connected():
                client.publish(
                    f"{BASE}/status",
                    json.dumps({"device_id": DEVICE_ID, "status": "online"}),
                    qos=1,
                    retain=True,
                )
                online_sent = True

            heading = wrap360(float(sense.get_compass()) + DECLINATION_DEG)
            orient = sense.get_orientation_degrees()
            pitch = float(orient["pitch"])
            roll = float(orient["roll"])
            accel = sense.get_accelerometer_raw()
            tilt = tilt_from_accel(float(accel["x"]), float(accel["y"]), float(accel["z"]))
            raw_mag = sense.get_compass_raw()
            mag_ut = math.sqrt(
                float(raw_mag["x"]) ** 2 + float(raw_mag["y"]) ** 2 + float(raw_mag["z"]) ** 2
            )

            if baseline is None:
                baseline_buf.append(mag_ut)
                if len(baseline_buf) >= BASELINE_SAMPLES:
                    ordered = sorted(baseline_buf)
                    baseline = ordered[len(ordered) // 2]

            disturbed = False
            if baseline and baseline > 1.0:
                disturbed = abs(mag_ut - baseline) / baseline >= DISTURB_FRAC

            headings.append(heading)
            heading_avg = circular_mean(list(headings))
            latest_heading = heading_avg

            for event in sense.stick.get_events():
                if event.action != "pressed":
                    continue
                if event.direction == "middle" and latest_heading is not None:
                    target = latest_heading
                    publish_event("target_set", target_deg=round(target, 2))
                elif event.direction == "left":
                    base_t = target if target is not None else (latest_heading or 0.0)
                    target = wrap360(base_t - NUDGE_DEG)
                    publish_event("target_nudged", target_deg=round(target, 2), delta_deg=-NUDGE_DEG)
                elif event.direction == "right":
                    base_t = target if target is not None else (latest_heading or 0.0)
                    target = wrap360(base_t + NUDGE_DEG)
                    publish_event("target_nudged", target_deg=round(target, 2), delta_deg=NUDGE_DEG)
                elif event.direction == "up":
                    baseline_buf = [mag_ut]
                    baseline = mag_ut
                    publish_event("baseline_reset", mag_ut=round(mag_ut, 2))
                elif event.direction == "down":
                    target = None
                    publish_event("target_cleared")

            error = None if target is None or heading_avg is None else heading_error(heading_avg, target)
            aligned = error is not None and abs(error) <= ALIGN_TOL_DEG and not disturbed
            level = tilt is not None and tilt <= LEVEL_TOL_DEG
            if disturbed:
                state = "disturbed"
            elif target is None:
                state = "no_target"
            elif aligned and level:
                state = "aligned"
            elif aligned:
                state = "aligned_tilted"
            else:
                state = "off_target"

            draw(sense, error, aligned, disturbed, target is not None)

            if state != prev_state:
                if prev_state is not None:
                    publish_event("state_" + state, previous=prev_state)
                prev_state = state

            now = time.monotonic()
            if now - last_publish >= PUBLISH_S:
                payload = {
                    "device_id": DEVICE_ID,
                    "ts": time.time(),
                    "heading_deg": round(heading, 2),
                    "heading_avg_deg": None if heading_avg is None else round(heading_avg, 2),
                    "target_deg": None if target is None else round(target, 2),
                    "error_deg": None if error is None else round(error, 2),
                    "pitch_deg": round(pitch, 2),
                    "roll_deg": round(roll, 2),
                    "tilt_deg": None if tilt is None else round(tilt, 2),
                    "mag_ut": round(mag_ut, 2),
                    "mag_baseline_ut": None if baseline is None else round(baseline, 2),
                    "aligned": bool(aligned),
                    "disturbed": bool(disturbed),
                    "level": bool(level),
                    "state": state,
                }
                client.publish(f"{BASE}/telemetry", json.dumps(payload), qos=0)
                print(json.dumps(payload), flush=True)
                last_publish = now

            elapsed = time.monotonic() - loop_start
            time.sleep(max(0.0, SAMPLE_S - elapsed))
    finally:
        sense.clear()
        client.publish(
            f"{BASE}/status",
            json.dumps({"device_id": DEVICE_ID, "status": "offline"}),
            qos=1,
            retain=True,
        ).wait_for_publish(5)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
