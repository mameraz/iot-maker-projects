#!/usr/bin/env python3
"""Electrodermal activity (EDA / GSR) logger.

Grove GSR sensor -> ADS1115 (I2C 0x48) -> Raspberry Pi + Sense HAT v2 -> PostgreSQL over TLS.
Educational only. This is not a certified medical device.

Connection settings come from libpq environment variables (PGHOST, PGUSER, PGPASSWORD,
PGDATABASE, PGSSLMODE, PGSSLROOTCERT), so no credentials live in this file.
"""
import logging
import os
import signal
import sys
import time
from collections import deque
from datetime import datetime, timezone

import board
import busio
import adafruit_ads1x15.ads1115 as ADS
from adafruit_ads1x15.analog_in import AnalogIn
import psycopg
from sense_hat import SenseHat

DEVICE = os.environ.get("EDA_DEVICE_ID", "pi-eda-01")
FS = float(os.environ.get("EDA_SAMPLE_HZ", "20"))
SCR_THRESHOLD_V = float(os.environ.get("EDA_SCR_THRESHOLD_V", "0.02"))
INVERT = os.environ.get("EDA_INVERT", "0") == "1"
VREF = float(os.environ.get("EDA_VREF", "3.3"))
MARKER_LABEL = os.environ.get("EDA_MARKER_LABEL", "marker")

DT = 1.0 / FS
ALPHA_FAST = DT / (0.25 + DT)   # ~0.25 s smoothing of sensor noise
ALPHA_TONIC = DT / (4.0 + DT)   # ~4 s low-pass = tonic skin conductance level (SCL)
SCR_WINDOW_S = 3.0              # an SCR is a rise of SCR_THRESHOLD_V within this window
SCR_REFRACTORY_S = 2.0
FLUSH_EVERY_S = 1.0
DRAW_EVERY_S = 0.1
COLUMN_EVERY_S = 0.5

GREEN = [0, 160, 60]
AMBER = [255, 150, 0]
RED = [200, 0, 0]
BLUE = [0, 80, 255]
OFF = [0, 0, 0]

logging.basicConfig(level=os.environ.get("EDA_LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("eda")


def utcnow():
    return datetime.now(timezone.utc)


class PgSink:
    """Buffers rows in RAM and writes them in batches. Survives DB outages with a bounded buffer."""

    def __init__(self):
        self.conn = None
        self.retry_at = 0.0
        self.samples = deque(maxlen=int(FS * 600))  # up to 10 min of samples
        self.events = deque(maxlen=2000)
        self.markers = deque(maxlen=2000)

    def _connect(self):
        if self.conn is not None and not self.conn.closed:
            return True
        if time.monotonic() < self.retry_at:
            return False
        try:
            self.conn = psycopg.connect(autocommit=True, connect_timeout=3,
                                        application_name="eda-logger")
            log.info("connected to PostgreSQL at %s", self.conn.info.host)
            return True
        except psycopg.Error as exc:
            log.warning("PostgreSQL connect failed: %s", exc)
            self.conn = None
            self.retry_at = time.monotonic() + 10
            return False

    def flush(self):
        if not (self.samples or self.events or self.markers):
            return
        if not self._connect():
            return
        samples, events, markers = list(self.samples), list(self.events), list(self.markers)
        try:
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    if samples:
                        cur.executemany(
                            "INSERT INTO eda_samples (ts, device, raw_v, smooth_v, tonic_v, phasic_v) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", samples)
                    if events:
                        cur.executemany(
                            "INSERT INTO eda_events (ts, device, amplitude_v) VALUES (%s, %s, %s)", events)
                    if markers:
                        cur.executemany(
                            "INSERT INTO eda_markers (ts, device, label) VALUES (%s, %s, %s)", markers)
        except psycopg.Error as exc:
            log.warning("insert failed, keeping %d rows buffered: %s", len(samples), exc)
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
            self.retry_at = time.monotonic() + 5
            return
        self.samples.clear()
        self.events.clear()
        self.markers.clear()

    def close(self):
        if self.conn is not None:
            self.conn.close()


class Matrix:
    """8x8 LED view: scrolling phasic bar graph, amber flash on SCR, blue on marker, red X = no contact."""

    def __init__(self, sense):
        self.sense = sense
        self.cols = deque([4] * 8, maxlen=8)
        self.flash_until = 0.0
        self.flash_color = AMBER

    def push(self, phasic):
        h = int(round(4 + 2 * phasic / SCR_THRESHOLD_V))
        self.cols.append(max(0, min(8, h)))

    def flash(self, color, seconds=0.3):
        self.flash_color = color
        self.flash_until = time.monotonic() + seconds

    def draw(self, contact):
        if not contact:
            pix = [RED if (x == y or x == 7 - y) else OFF for y in range(8) for x in range(8)]
        elif time.monotonic() < self.flash_until:
            pix = [self.flash_color] * 64
        else:
            cols = list(self.cols)
            pix = [GREEN if y >= 8 - cols[x] else OFF for y in range(8) for x in range(8)]
        self.sense.set_pixels(pix)


def selftest(chan):
    print("Self-test: ADS1115 A0 voltage for 10 s. Touch and release the finger electrodes.")
    end = time.monotonic() + 10
    while time.monotonic() < end:
        print(f"A0 = {chan.voltage:.4f} V")
        time.sleep(0.2)


def main():
    i2c = busio.I2C(board.SCL, board.SDA)
    ads = ADS.ADS1115(i2c, address=0x48)
    ads.gain = 1          # +/-4.096 V full scale covers a 0-3.3 V sensor output
    ads.data_rate = 250
    chan = AnalogIn(ads, ADS.P0)

    if "--selftest" in sys.argv:
        selftest(chan)
        return

    sense = SenseHat()
    sense.low_light = True
    sense.clear()
    matrix = Matrix(sense)
    sink = PgSink()

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    smooth = tonic = None
    phasic = 0.0
    contact = False
    window = deque(maxlen=int(SCR_WINDOW_S * FS))
    last_scr = float("-inf")
    t_next = last_flush = last_draw = last_col = time.monotonic()
    log.info("sampling A0 at %.1f Hz as device %s (invert=%s)", FS, DEVICE, INVERT)

    while running:
        try:
            v = chan.voltage
        except OSError as exc:
            log.warning("I2C read failed: %s", exc)
            time.sleep(0.1)
            continue
        if INVERT:
            v = VREF - v
        now = time.monotonic()
        ts = utcnow()

        contact = 0.05 < v < VREF - 0.05   # rail-pinned reading = electrodes off or wiring fault
        if contact:
            smooth = v if smooth is None else smooth + ALPHA_FAST * (v - smooth)
            tonic = smooth if tonic is None else tonic + ALPHA_TONIC * (smooth - tonic)
            phasic = smooth - tonic
            window.append(smooth)
            rise = smooth - min(window)
            if rise >= SCR_THRESHOLD_V and now - last_scr >= SCR_REFRACTORY_S:
                last_scr = now
                sink.events.append((ts, DEVICE, rise))
                matrix.flash(AMBER)
                log.info("SCR detected: +%.3f V", rise)
                window.clear()
            sink.samples.append((ts, DEVICE, v, smooth, tonic, phasic))
        else:
            smooth = tonic = None
            phasic = 0.0
            window.clear()
            sink.samples.append((ts, DEVICE, v, None, None, None))

        for ev in sense.stick.get_events():
            if ev.direction == "middle" and ev.action == "pressed":
                sink.markers.append((ts, DEVICE, MARKER_LABEL))
                matrix.flash(BLUE)
                log.info("marker logged: %s", MARKER_LABEL)

        if now - last_col >= COLUMN_EVERY_S:
            matrix.push(phasic)
            last_col = now
        if now - last_draw >= DRAW_EVERY_S:
            matrix.draw(contact)
            last_draw = now
        if now - last_flush >= FLUSH_EVERY_S:
            sink.flush()
            last_flush = now

        t_next += DT
        delay = t_next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -1.0:
            t_next = time.monotonic()  # fell behind (e.g. DB reconnect); resync the schedule

    log.info("stopping, flushing buffers")
    sink.flush()
    sink.close()
    sense.clear()


if __name__ == "__main__":
    main()
