#!/usr/bin/env python3
"""Sense HAT fall detector -> TimescaleDB. Credentials come from libpq env vars
(PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD); nothing is hard-coded."""
import math
import os
import socket
import statistics
import sys
import time

import psycopg
from sense_hat import SenseHat, ACTION_PRESSED

DEVICE = os.environ.get("DEVICE_ID", socket.gethostname())
FREEFALL_G = float(os.environ.get("FREEFALL_G", "0.5"))   # |a| below this = free fall
IMPACT_G = float(os.environ.get("IMPACT_G", "2.0"))       # |a| above this = impact
FALL_WINDOW_S = 1.0     # impact must follow free fall within this
STILL_S = 2.0           # stillness check after impact
STILL_STDEV_G = 0.15
CANCEL_S = 10           # time to press the joystick for "I'm OK"
ENV_EVERY_S = 10

RED, OFF, GREEN, AMBER = (255, 0, 0), (0, 0, 0), (0, 255, 0), (255, 140, 0)

sense = SenseHat()
sense.set_imu_config(False, False, True)   # compass off, gyro off, accel on
sense.low_light = True


class DB:
    def __init__(self):
        self.conn = None

    def execute(self, sql, params):
        for _ in range(2):
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = psycopg.connect(autocommit=True, connect_timeout=5)
                self.conn.execute(sql, params)
                return True
            except psycopg.OperationalError as e:
                print(f"DB error: {e}", file=sys.stderr, flush=True)
                self.conn = None
        return False


db = DB()


def accel_mag():
    a = sense.get_accelerometer_raw()
    return math.sqrt(a["x"] ** 2 + a["y"] ** 2 + a["z"] ** 2)


def is_still():
    samples, end = [], time.monotonic() + STILL_S
    while time.monotonic() < end:
        samples.append(accel_mag())
        time.sleep(0.02)
    return len(samples) > 5 and statistics.pstdev(samples) < STILL_STDEV_G


def alarm(peak_g):
    """Flash red; joystick middle press within CANCEL_S cancels."""
    sense.stick.get_events()                       # flush old presses
    end, on, cancelled = time.monotonic() + CANCEL_S, False, False
    while time.monotonic() < end and not cancelled:
        on = not on
        sense.clear(RED if on else OFF)
        for e in sense.stick.get_events():
            if e.direction == "middle" and e.action == ACTION_PRESSED:
                cancelled = True
        time.sleep(0.25)
    status = "cancelled" if cancelled else "confirmed"
    sense.clear(GREEN if cancelled else RED)
    ok = db.execute(
        "INSERT INTO fall_events (time, device, peak_g, status) VALUES (now(), %s, %s, %s)",
        (DEVICE, peak_g, status),
    )
    print(f"FALL {status} peak={peak_g:.2f}g stored={ok}", flush=True)
    time.sleep(2 if cancelled else 5)
    sense.clear()


def log_env(last_g):
    ok = db.execute(
        "INSERT INTO env_readings (time, device, temp_c, humidity, pressure_hpa, accel_g) "
        "VALUES (now(), %s, %s, %s, %s, %s)",
        (DEVICE,
         round(sense.get_temperature_from_humidity(), 2),
         round(sense.get_humidity(), 2),
         round(sense.get_pressure(), 2),
         round(last_g, 3)),
    )
    sense.set_pixel(0, 0, GREEN if ok else AMBER)   # heartbeat pixel


def main():
    if "--simulate-fall" in sys.argv:
        alarm(3.0)
        return
    state, t_ff, peak, last_env, m = "idle", 0.0, 0.0, 0.0, 1.0
    print(f"fall monitor running on {DEVICE}", flush=True)
    while True:
        now = time.monotonic()
        m = accel_mag()
        if state == "idle":
            if m < FREEFALL_G:
                state, t_ff = "freefall", now
        elif state == "freefall":
            if m > IMPACT_G:
                peak = m
                end = now + 0.5                     # capture impact peak
                while time.monotonic() < end:
                    peak = max(peak, accel_mag())
                    time.sleep(0.01)
                if is_still():
                    alarm(peak)
                state = "idle"
            elif now - t_ff > FALL_WINDOW_S:
                state = "idle"
        if now - last_env >= ENV_EVERY_S:
            log_env(m)
            last_env = now
        time.sleep(0.01)                            # roughly 100 Hz


if __name__ == "__main__":
    try:
        main()
    finally:
        sense.clear()
