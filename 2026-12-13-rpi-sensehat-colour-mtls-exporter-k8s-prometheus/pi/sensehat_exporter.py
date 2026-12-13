
#!/usr/bin/env python3
"""Sense HAT v2 environment + colour/light exporter for Prometheus, served over mutual TLS.

Config comes only from environment variables (see sensehat-exporter.env.example).
Set SENSEHAT_SIMULATE=1 to run without hardware (for laptop testing).
"""
import logging
import math
import os
import random
import signal
import sys
import time

from prometheus_client import Counter, Gauge, start_http_server

log = logging.getLogger("sensehat-exporter")


def env(name, default=None, cast=str):
    value = os.environ.get(name, default)
    if value is None:
        sys.exit(f"Missing required environment variable {name}")
    return cast(value)


PORT = env("EXPORTER_PORT", "9105", int)
ADDR = env("EXPORTER_ADDR", "0.0.0.0")
INTERVAL = env("POLL_INTERVAL_SECONDS", "5", float)
SIMULATE = env("SENSEHAT_SIMULATE", "0") == "1"
ALLOW_PLAINTEXT = env("ALLOW_PLAINTEXT", "0") == "1"
TLS_CERT = os.environ.get("TLS_CERT_FILE")
TLS_KEY = os.environ.get("TLS_KEY_FILE")
TLS_CLIENT_CA = os.environ.get("TLS_CLIENT_CA_FILE")
COLOUR_GAIN = env("COLOUR_GAIN", "4", int)                 # 1, 4, 16 or 60
COLOUR_CYCLES = env("COLOUR_INTEGRATION_CYCLES", "64", int)  # 1..256, 2.4 ms each
LED_STATUS = env("LED_STATUS", "1") == "1"
LED_DIM_BELOW = env("LED_DIM_BELOW_CLEAR_RATIO", "0.02", float)

TEMP = Gauge("sensehat_temperature_celsius", "Temperature from the humidity sensor (raised by CPU heat)")
HUM = Gauge("sensehat_humidity_percent", "Relative humidity")
PRES = Gauge("sensehat_pressure_hpa", "Barometric pressure")
COLOUR = Gauge("sensehat_colour_ratio", "Colour sensor channel as a fraction of full scale (0-1)", ["channel"])
SATURATED = Gauge("sensehat_colour_saturated", "1 if the clear channel is at full scale (lower COLOUR_GAIN)")
LAST_OK = Gauge("sensehat_last_success_timestamp_seconds", "Unix time of the last successful sensor read")
ERRORS = Counter("sensehat_read_errors", "Failed sensor reads")
STICK = Counter("sensehat_joystick_presses", "Joystick presses", ["direction"])


class RealSensors:
    def __init__(self):
        from sense_hat import SenseHat  # imported here so simulate mode needs no hardware libs

        self.sense = SenseHat()
        self.sense.low_light = True
        self.sense.clear()
        self.colour = self.sense.colour  # raises on a v1 Sense HAT (no colour sensor)
        self.colour.gain = COLOUR_GAIN
        self.colour.integration_cycles = COLOUR_CYCLES
        time.sleep(self.colour.integration_time + 0.05)
        self.sense.stick.get_events()  # drop presses queued before start-up

    def read(self):
        pressure = self.sense.get_pressure()
        humidity = self.sense.get_humidity()
        if pressure <= 0 or humidity <= 0:
            raise ValueError("sensor not ready yet (first reads can return 0)")
        r, g, b, c = self.colour.colour_raw
        full = float(self.colour.max_raw)
        return {
            "temperature": self.sense.get_temperature(),
            "humidity": humidity,
            "pressure": pressure,
            "colour": {"red": r / full, "green": g / full, "blue": b / full, "clear": c / full},
            "saturated": c >= full,
        }

    def stick_presses(self):
        return [e.direction for e in self.sense.stick.get_events() if e.action == "pressed"]

    def status(self, ok, dark):
        """ok=True green pixel, ok=False red pixel, ok=None or a dark room: LEDs off."""
        if ok is None or dark:
            self.sense.clear()
        else:
            self.sense.clear()
            self.sense.set_pixel(7, 7, (0, 80, 0) if ok else (120, 0, 0))


class FakeSensors:
    def __init__(self):
        self.t0 = time.time()

    def read(self):
        t = time.time() - self.t0
        day = (math.sin(t / 60.0) + 1) / 2
        clear = 0.05 + 0.6 * day
        return {
            "temperature": 22 + 2 * math.sin(t / 300.0) + random.uniform(-0.1, 0.1),
            "humidity": 45 + 10 * math.sin(t / 400.0) + random.uniform(-0.5, 0.5),
            "pressure": 1013 - (t / 3600.0) + random.uniform(-0.05, 0.05),
            "colour": {"red": clear * 0.40, "green": clear * 0.35, "blue": clear * 0.25, "clear": clear},
            "saturated": False,
        }

    def stick_presses(self):
        return []

    def status(self, ok, dark):
        pass


def tls_options():
    if TLS_CERT and TLS_KEY:
        opts = {"certfile": TLS_CERT, "keyfile": TLS_KEY}
        if TLS_CLIENT_CA:
            opts.update(client_cafile=TLS_CLIENT_CA, client_auth_required=True)
            log.info("Serving HTTPS with required client certificates (mTLS)")
        else:
            log.warning("TLS_CLIENT_CA_FILE not set: HTTPS without client authentication")
        return opts
    if not ALLOW_PLAINTEXT:
        sys.exit("TLS_CERT_FILE/TLS_KEY_FILE not set. Use ALLOW_PLAINTEXT=1 only for local testing.")
    log.warning("Serving plaintext HTTP: testing only")
    return {}


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s")
    start_http_server(PORT, addr=ADDR, **tls_options())
    log.info("Listening on %s:%d (simulate=%s)", ADDR, PORT, SIMULATE)
    sensors = FakeSensors() if SIMULATE else RealSensors()

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    led_on = LED_STATUS
    while running:
        ok, dark = False, False
        try:
            data = sensors.read()
            TEMP.set(data["temperature"])
            HUM.set(data["humidity"])
            PRES.set(data["pressure"])
            for channel, value in data["colour"].items():
                COLOUR.labels(channel=channel).set(value)
            SATURATED.set(1 if data["saturated"] else 0)
            LAST_OK.set_to_current_time()
            dark = data["colour"]["clear"] < LED_DIM_BELOW
            ok = True
        except Exception as exc:  # keep serving metrics; alerts catch persistent failures
            ERRORS.inc()
            log.warning("Sensor read failed: %s", exc)

        for direction in sensors.stick_presses():
            STICK.labels(direction=direction).inc()
            if direction == "middle":
                led_on = not led_on
                log.info("Status LED %s", "on" if led_on else "off")

        sensors.status(ok if led_on else None, dark)
        time.sleep(INTERVAL)

    sensors.status(None, False)
    log.info("Stopped")


if __name__ == "__main__":
    main()
