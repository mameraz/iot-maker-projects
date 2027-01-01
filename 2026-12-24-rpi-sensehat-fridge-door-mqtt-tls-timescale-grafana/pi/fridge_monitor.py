#!/usr/bin/env python3
"""Raspberry Pi + Sense HAT v2 refrigerator / medicine-fridge monitor.

Measures cabinet temperature, humidity and pressure (Sense HAT v2),
infers door open/closed from the Sense HAT v2 colour sensor (clear channel),
detects the compressor duty cycle from the IMU vibration level, shows
status on the 8x8 LED matrix, lets the joystick acknowledge alarms, and
publishes telemetry over MQTT TLS 1.2 with a username/password and a
Last Will. All credentials come from the environment (see pi.env.example).

Educational / lab project. Not tested on hardware.
"""
import json
import math
import os
import signal
import ssl
import sys
import time
from collections import deque

import paho.mqtt.client as mqtt

DEVICE_ID = os.environ.get("DEVICE_ID", "fridge-01")
MQTT_HOST = os.environ["MQTT_HOST"]
MQTT_PORT = int(os.environ.get("MQTT_PORT", "8883"))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASS = os.environ["MQTT_PASS"]
MQTT_CA_CERT = os.environ["MQTT_CA_CERT"]
SIMULATE = os.environ.get("SIMULATE", "0") == "1"

SAMPLE_S = float(os.environ.get("SAMPLE_S", "2"))
PUBLISH_S = float(os.environ.get("PUBLISH_S", "10"))
TEMP_OFFSET_C = float(os.environ.get("TEMP_OFFSET_C", "0"))
TEMP_HIGH_C = float(os.environ.get("TEMP_HIGH_C", "8"))
TEMP_LOW_C = float(os.environ.get("TEMP_LOW_C", "2"))
TEMP_HIGH_DELAY_S = float(os.environ.get("TEMP_HIGH_DELAY_S", "600"))
DOOR_OPEN_LUX = float(os.environ.get("DOOR_OPEN_LUX", "30"))
DOOR_CLOSE_LUX = float(os.environ.get("DOOR_CLOSE_LUX", "10"))
DOOR_OPEN_ALARM_S = float(os.environ.get("DOOR_OPEN_ALARM_S", "60"))
VIB_ON_G = float(os.environ.get("VIB_ON_G", "0.012"))
COMPRESSOR_IDLE_ALARM_S = float(os.environ.get("COMPRESSOR_IDLE_ALARM_S", "7200"))

BASE = f"home/fridge/{DEVICE_ID}"
T_TELEMETRY = f"{BASE}/telemetry"
T_EVENT = f"{BASE}/event"
T_STATUS = f"{BASE}/status"

running = True


def stop(*_):
    global running
    running = False


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)


class SenseHatSource:
    """Real hardware. sense_hat works with both the Sense HAT and Sense HAT v2."""

    def __init__(self):
        from sense_hat import SenseHat

        self.sense = SenseHat()
        self.sense.low_light = True
        self.sense.set_imu_config(False, True, True)  # gyro off, accel on, mag on
        self.prev_acc = None

    def read(self):
        s = self.sense
        # Average the two on-board temperature readings (humidity chip + pressure chip).
        temp = (s.get_temperature_from_humidity() + s.get_temperature_from_pressure()) / 2.0
        temp += TEMP_OFFSET_C
        hum = s.get_humidity()
        pres = s.get_pressure()
        # sense.colour.colour returns (red, green, blue, clear), each scaled 0-256 (Sense HAT v2).
        clear = float(s.colour.colour[3])
        a = s.get_accelerometer_raw()
        mag = math.sqrt(a["x"] ** 2 + a["y"] ** 2 + a["z"] ** 2)
        if self.prev_acc is None:
            vib = 0.0
        else:
            vib = abs(mag - self.prev_acc)
        self.prev_acc = mag
        return {"temp_c": temp, "humidity_pct": hum, "pressure_hpa": pres, "clear": clear, "vib_g": vib}

    def joystick(self):
        pressed = []
        for ev in self.sense.stick.get_events():
            if ev.action == "pressed":
                pressed.append(ev.direction)
        return pressed

    def show(self, pixels):
        self.sense.set_pixels(pixels)

    def message(self, text, colour):
        self.sense.show_message(text, scroll_speed=0.06, text_colour=colour)

    def close(self):
        self.sense.clear()


class SimulatedSource:
    """Synthetic fridge: compressor cycles, occasional door openings."""

    def __init__(self):
        self.t0 = time.time()
        self.temp = 5.0
        self.door_until = 0.0
        self.next_door = self.t0 + 90

    def read(self):
        import random

        now = time.time()
        if now >= self.next_door:
            self.door_until = now + random.uniform(8, 75)
            self.next_door = now + random.uniform(120, 300)
        door = now < self.door_until
        cycle = (now - self.t0) % 900.0  # 15-minute compressor cycle
        compressor = cycle < 360.0
        target = 3.2 if compressor else 6.8
        if door:
            target += 4.0
        self.temp += (target - self.temp) * 0.05 + random.uniform(-0.05, 0.05)
        clear = random.uniform(80, 200) if door else random.uniform(0, 3)
        vib = random.uniform(0.02, 0.05) if compressor else random.uniform(0.0, 0.004)
        return {
            "temp_c": self.temp + TEMP_OFFSET_C,
            "humidity_pct": 55 + 10 * math.sin(now / 600.0) + random.uniform(-1, 1),
            "pressure_hpa": 1013 + random.uniform(-0.5, 0.5),
            "clear": clear,
            "vib_g": vib,
        }

    def joystick(self):
        return []

    def show(self, pixels):
        pass

    def message(self, text, colour):
        print(f"[display] {text}")

    def close(self):
        pass


def dew_point_c(temp_c, rh):
    """Magnus approximation (over water)."""
    rh = min(max(rh, 0.1), 100.0)
    a, b = 17.62, 243.12
    gamma = math.log(rh / 100.0) + (a * temp_c) / (b + temp_c)
    return (b * gamma) / (a - gamma)


OFF = (0, 0, 0)
GREEN = (0, 60, 0)
YELLOW = (70, 50, 0)
RED = (90, 0, 0)
BLUE = (0, 0, 80)
WHITE = (40, 40, 40)


def frame(bg, door, compressor, ack):
    px = [bg] * 64
    # Left column: door indicator (white = open)
    if door:
        for r in range(8):
            px[r * 8 + 0] = WHITE
            px[r * 8 + 1] = WHITE
    # Bottom-right corner: compressor running (blue)
    if compressor:
        for r in (6, 7):
            for c in (6, 7):
                px[r * 8 + c] = BLUE
    # Top-right corner: alarm acknowledged (yellow dot)
    if ack:
        px[7] = YELLOW
    return px


def make_client():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"pi-{DEVICE_ID}")
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.tls_set(ca_certs=MQTT_CA_CERT, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(T_STATUS, json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    return client


def main():
    source = SimulatedSource() if SIMULATE else SenseHatSource()
    client = make_client()
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()

    door_open = False
    door_opened_at = None
    door_open_count = 0
    door_open_total_s = 0.0
    vib_hist = deque(maxlen=5)
    compressor_on = False
    compressor_last_on = time.time()
    compressor_on_s = 0.0
    high_since = None
    acknowledged = False
    last_alarm_set = set()
    last_publish = 0.0
    last_sample = time.time()
    online_sent = False
    temp_window = deque(maxlen=15)

    def event(kind, **fields):
        payload = {"device_id": DEVICE_ID, "event": kind, "ts": time.time()}
        payload.update(fields)
        client.publish(T_EVENT, json.dumps(payload), qos=1)
        print(f"[event] {payload}", flush=True)

    try:
        while running:
            now = time.time()
            if client.is_connected() and not online_sent:
                client.publish(T_STATUS, json.dumps({"device_id": DEVICE_ID, "status": "online"}), qos=1, retain=True)
                online_sent = True
            elif not client.is_connected():
                online_sent = False

            r = source.read()
            dt = now - last_sample
            last_sample = now
            temp = r["temp_c"]
            temp_window.append(temp)
            temp_avg = sum(temp_window) / len(temp_window)

            # Door state with hysteresis on the clear channel.
            if not door_open and r["clear"] >= DOOR_OPEN_LUX:
                door_open = True
                door_opened_at = now
                door_open_count += 1
                event("door_open", clear=round(r["clear"], 1))
            elif door_open and r["clear"] <= DOOR_CLOSE_LUX:
                dur = now - (door_opened_at or now)
                door_open = False
                door_open_total_s += dur
                event("door_closed", duration_s=round(dur, 1))
                door_opened_at = None

            # Compressor state from smoothed vibration.
            vib_hist.append(r["vib_g"])
            vib = sum(vib_hist) / len(vib_hist)
            if not compressor_on and vib >= VIB_ON_G:
                compressor_on = True
                event("compressor_on", vib_g=round(vib, 4))
            elif compressor_on and vib < VIB_ON_G * 0.5:
                compressor_on = False
                event("compressor_off", vib_g=round(vib, 4))
            if compressor_on:
                compressor_last_on = now
                compressor_on_s += dt

            # Temperature excursion needs to persist (door openings cause brief spikes).
            if temp_avg > TEMP_HIGH_C:
                high_since = high_since or now
            else:
                high_since = None

            alarms = set()
            if high_since and now - high_since >= TEMP_HIGH_DELAY_S:
                alarms.add("temp_high")
            if temp_avg < TEMP_LOW_C:
                alarms.add("temp_low")
            door_open_s = (now - door_opened_at) if (door_open and door_opened_at) else 0.0
            if door_open_s >= DOOR_OPEN_ALARM_S:
                alarms.add("door_left_open")
            if now - compressor_last_on >= COMPRESSOR_IDLE_ALARM_S:
                alarms.add("compressor_idle")

            for a in sorted(alarms - last_alarm_set):
                event("alarm_raised", alarm=a, temp_c=round(temp_avg, 2))
                acknowledged = False
            for a in sorted(last_alarm_set - alarms):
                event("alarm_cleared", alarm=a, temp_c=round(temp_avg, 2))
            last_alarm_set = alarms

            for direction in source.joystick():
                if direction == "middle" and alarms:
                    acknowledged = True
                    event("alarm_acknowledged", alarms=sorted(alarms))
                elif direction in ("up", "down"):
                    source.message(f"{temp_avg:.1f}C", WHITE)

            if alarms and not acknowledged:
                bg = RED
            elif alarms or door_open:
                bg = YELLOW
            else:
                bg = GREEN
            source.show(frame(bg, door_open, compressor_on, acknowledged))

            if now - last_publish >= PUBLISH_S:
                last_publish = now
                payload = {
                    "device_id": DEVICE_ID,
                    "temp_c": round(temp, 2),
                    "temp_avg_c": round(temp_avg, 2),
                    "humidity_pct": round(r["humidity_pct"], 1),
                    "pressure_hpa": round(r["pressure_hpa"], 1),
                    "dew_point_c": round(dew_point_c(temp, r["humidity_pct"]), 2),
                    "light_clear": round(r["clear"], 1),
                    "vibration_g": round(vib, 4),
                    "door_open": door_open,
                    "door_open_s": round(door_open_s, 1),
                    "door_open_count": door_open_count,
                    "compressor_on": compressor_on,
                    "alarms": sorted(alarms),
                    "alarm_active": bool(alarms),
                    "acknowledged": acknowledged,
                }
                client.publish(T_TELEMETRY, json.dumps(payload), qos=0)
                print(json.dumps(payload), flush=True)

            time.sleep(SAMPLE_S)
    finally:
        if client.is_connected():
            info = client.publish(T_STATUS, json.dumps({"device_id": DEVICE_ID, "status": "offline"}), qos=1, retain=True)
            info.wait_for_publish(timeout=3)
        client.loop_stop()
        client.disconnect()
        source.close()
        print("stopped", flush=True)


if __name__ == "__main__":
    sys.exit(main())
