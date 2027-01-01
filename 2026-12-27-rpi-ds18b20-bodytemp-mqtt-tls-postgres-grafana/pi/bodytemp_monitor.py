#!/usr/bin/env python3
"""Raspberry Pi + DS18B20 + Sense HAT v2 educational body-temperature trend logger.

Reads a waterproof DS18B20 probe through the Linux 1-Wire kernel driver
(/sys/bus/w1/devices/28-*/w1_slave), reads ambient temperature from the
Sense HAT v2, keeps a rolling average and a rate of change, flags
educational threshold crossings with a persistence delay, shows status on
the 8x8 LED matrix, lets the joystick drop a marker or acknowledge an
alarm, and publishes over MQTT TLS 1.2 with a username/password and a
retained Last Will. Credentials come from the environment (pi.env.example).

Educational only. Not a certified medical device. Not tested on hardware.
"""
import glob
import json
import os
import signal
import ssl
import statistics
import sys
import time
from collections import deque

import paho.mqtt.client as mqtt

DEVICE_ID = os.environ.get("DEVICE_ID", "bodytemp-01")
MQTT_HOST = os.environ["MQTT_HOST"]
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASS = os.environ["MQTT_PASS"]
MQTT_CA_CERT = os.environ["MQTT_CA_CERT"]
SIMULATE = os.environ.get("SIMULATE", "0") == "1"

SAMPLE_S = float(os.environ.get("SAMPLE_S", "5"))
PUBLISH_S = float(os.environ.get("PUBLISH_S", "15"))
SENSOR_ID = os.environ.get("SENSOR_ID", "")  # e.g. 28-00000abcdef0; empty = first 28-*
PROBE_OFFSET_C = float(os.environ.get("PROBE_OFFSET_C", "0"))
AVG_WINDOW = int(os.environ.get("AVG_WINDOW", "6"))
RATE_WINDOW_S = float(os.environ.get("RATE_WINDOW_S", "600"))
FEVER_C = float(os.environ.get("FEVER_C", "37.8"))
LOW_C = float(os.environ.get("LOW_C", "35.0"))
ALARM_DELAY_S = float(os.environ.get("ALARM_DELAY_S", "60"))
PROBE_OFF_DELTA_C = float(os.environ.get("PROBE_OFF_DELTA_C", "1.5"))

BASE = f"telemed/bodytemp/{DEVICE_ID}"
T_TELEMETRY = f"{BASE}/telemetry"
T_EVENT = f"{BASE}/event"
T_STATUS = f"{BASE}/status"

running = True


def stop(*_):
    global running
    running = False


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)


def read_ds18b20(path):
    """Return temperature in C, or None if the CRC failed or the value is a reset default."""
    try:
        with open(path, "r", encoding="ascii") as fh:
            lines = fh.read().strip().splitlines()
    except OSError:
        return None
    if len(lines) < 2 or not lines[0].strip().endswith("YES"):
        return None
    marker = lines[1].find("t=")
    if marker < 0:
        return None
    try:
        raw = int(lines[1][marker + 2:])
    except ValueError:
        return None
    temp = raw / 1000.0
    # 85.000 is the DS18B20 power-on default; treat it as "not converted yet".
    if raw == 85000 or temp <= -55.0 or temp >= 125.0:
        return None
    return temp


class HardwareSource:
    def __init__(self):
        from sense_hat import SenseHat

        self.sense = SenseHat()
        self.sense.low_light = True
        if SENSOR_ID:
            self.path = f"/sys/bus/w1/devices/{SENSOR_ID}/w1_slave"
        else:
            found = sorted(glob.glob("/sys/bus/w1/devices/28-*/w1_slave"))
            if not found:
                raise RuntimeError("No DS18B20 found under /sys/bus/w1/devices/28-*. Enable 1-Wire and check wiring.")
            self.path = found[0]
        print(f"using probe {self.path}", flush=True)

    def probe(self):
        t = read_ds18b20(self.path)
        return None if t is None else t + PROBE_OFFSET_C

    def ambient(self):
        s = self.sense
        return (s.get_temperature_from_humidity() + s.get_temperature_from_pressure()) / 2.0

    def joystick(self):
        pressed = []
        for ev in self.sense.stick.get_events():
            if ev.action == "pressed":
                pressed.append(ev.direction)
        return pressed

    def show(self, pixels):
        self.sense.set_pixels(pixels)

    def close(self):
        self.sense.clear()


class SimulatedSource:
    """Probe warms to skin temperature, drifts, and is lifted off once."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.speed = float(os.environ.get("SIM_SPEED", "10"))

    def _sim_t(self):
        return (time.monotonic() - self.t0) * self.speed

    def probe(self):
        t = self._sim_t()
        ambient = 22.0
        if 1500 <= t < 1700:
            return ambient + 0.3  # probe lifted off the skin
        warm = 33.0 + 3.6 * (1 - pow(2.718281828, -t / 240.0))
        drift = 1.6 * max(0.0, min(1.0, (t - 2400.0) / 900.0))  # slow rise toward a fever range
        return round(warm + drift, 3)

    def ambient(self):
        return 22.0

    def joystick(self):
        return []

    def show(self, pixels):
        pass

    def close(self):
        pass


OFF = [0, 0, 0]
GREEN = [0, 60, 0]
ORANGE = [90, 40, 0]
BLUE = [0, 0, 90]
RED = [90, 0, 0]
WHITE = [40, 40, 40]
YELLOW = [70, 70, 0]


def matrix(probe_avg, state, acknowledged, marked):
    """8 rows: bottom rows fill as temperature goes from 34 C to 40 C."""
    pixels = [OFF[:] for _ in range(64)]
    colour = {"normal": GREEN, "fever": ORANGE, "low": BLUE, "probe_fault": RED, "probe_off": YELLOW}.get(state, WHITE)
    if probe_avg is not None:
        level = int(round((probe_avg - 34.0) / 6.0 * 8))
        level = max(0, min(8, level))
        for row in range(8 - level, 8):
            for col in range(0, 6):
                pixels[row * 8 + col] = colour[:]
    if state in ("probe_fault", "probe_off"):
        for i in range(8):
            pixels[i * 8 + 7] = RED[:] if state == "probe_fault" else YELLOW[:]
    if acknowledged:
        pixels[7] = YELLOW[:]
    if marked:
        pixels[6] = WHITE[:]
    return pixels


def main():
    source = SimulatedSource() if SIMULATE else HardwareSource()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"bodytemp-{DEVICE_ID}")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(T_STATUS, json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
    client.reconnect_delay_set(1, 60)
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()

    def publish(topic, payload, qos=0, retain=False):
        client.publish(topic, json.dumps(payload), qos=qos, retain=retain)

    def event(kind, **fields):
        payload = {"device_id": DEVICE_ID, "event": kind, "ts": time.time()}
        payload.update(fields)
        publish(T_EVENT, payload, qos=1)
        print("[event]", payload, flush=True)

    announced_online = False
    window = deque(maxlen=max(1, AVG_WINDOW))
    history = deque()  # (monotonic time, avg)
    last_publish = 0.0
    last_probe = None
    state = "normal"
    pending_state = None
    pending_since = 0.0
    acknowledged = False
    marked_until = 0.0
    fault_reported = False

    try:
        while running:
            now = time.monotonic()
            probe = source.probe()
            ambient = source.ambient()

            if probe is None:
                window.clear()
                if not fault_reported:
                    event("probe_fault")
                    fault_reported = True
                state = "probe_fault"
                pending_state = None
            else:
                if fault_reported:
                    event("probe_recovered", probe_c=round(probe, 3))
                    fault_reported = False
                window.append(probe)
                last_probe = probe

            avg = statistics.median(window) if window else None
            if avg is not None:
                history.append((now, avg))
            while history and now - history[0][0] > RATE_WINDOW_S:
                history.popleft()

            rate = None
            if len(history) >= 2 and history[-1][0] - history[0][0] >= RATE_WINDOW_S * 0.5:
                dt_h = (history[-1][0] - history[0][0]) / 3600.0
                rate = (history[-1][1] - history[0][1]) / dt_h

            # Classify, then require the new class to persist for ALARM_DELAY_S
            # before it becomes the reported state (except probe problems).
            if probe is None:
                target = "probe_fault"
            elif avg is not None and ambient is not None and avg < 32.0 and (avg - ambient) < PROBE_OFF_DELTA_C:
                target = "probe_off"
            elif avg is not None and avg >= FEVER_C:
                target = "fever"
            elif avg is not None and avg <= LOW_C:
                target = "low"
            else:
                target = "normal"

            if target in ("probe_fault", "probe_off"):
                if state != target and target == "probe_off":
                    event("probe_off", probe_avg_c=round(avg, 3) if avg is not None else None)
                state = target
                pending_state = None
            else:
                if state in ("probe_fault", "probe_off") and target == "normal":
                    state = "normal"
                if target != state:
                    if pending_state != target:
                        pending_state = target
                        pending_since = now
                    elif now - pending_since >= ALARM_DELAY_S:
                        event(f"state_{target}", previous=state, probe_avg_c=round(avg, 3) if avg is not None else None)
                        state = target
                        pending_state = None
                        acknowledged = False
                else:
                    pending_state = None

            for direction in source.joystick():
                if direction == "middle":
                    if state in ("fever", "low", "probe_off") and not acknowledged:
                        acknowledged = True
                        event("alarm_acknowledged", state=state)
                elif direction in ("up", "down", "left", "right"):
                    marked_until = now + 5.0
                    event("marker", direction=direction, probe_avg_c=round(avg, 3) if avg is not None else None)

            source.show(matrix(avg, state, acknowledged, now < marked_until))

            if client.is_connected() and not announced_online:
                publish(T_STATUS, {"device_id": DEVICE_ID, "status": "online"}, qos=1, retain=True)
                announced_online = True
            if not client.is_connected():
                announced_online = False

            if now - last_publish >= PUBLISH_S:
                last_publish = now
                alarms = [] if state == "normal" else [state]
                payload = {
                    "device_id": DEVICE_ID,
                    "ts": time.time(),
                    "probe_c": None if last_probe is None or probe is None else round(last_probe, 3),
                    "probe_avg_c": None if avg is None else round(avg, 3),
                    "ambient_c": None if ambient is None else round(ambient, 2),
                    "delta_c": None if avg is None or ambient is None else round(avg - ambient, 2),
                    "rate_c_per_h": None if rate is None else round(rate, 3),
                    "probe_ok": probe is not None,
                    "state": state,
                    "alarm_active": state != "normal",
                    "acknowledged": acknowledged,
                    "alarms": alarms,
                }
                publish(T_TELEMETRY, payload)
                print(json.dumps(payload), flush=True)

            time.sleep(SAMPLE_S)
    finally:
        if client.is_connected():
            info = client.publish(T_STATUS, json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
            info.wait_for_publish(timeout=5)
        client.loop_stop()
        client.disconnect()
        source.close()
        print("stopped", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyError as exc:
        print(f"missing environment variable: {exc}", file=sys.stderr)
        sys.exit(2)
