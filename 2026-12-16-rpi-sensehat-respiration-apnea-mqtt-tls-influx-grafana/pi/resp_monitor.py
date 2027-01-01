#!/usr/bin/env python3
"""
Raspberry Pi + Sense HAT v2 respiration-rate and apnea monitor (EDUCATIONAL ONLY).

Not a certified medical device. Do not use it for diagnosis, monitoring of
patients, or any clinical decision.

How it works
------------
Lay the Pi + Sense HAT (battery powered, in a case) flat on the upper abdomen of
a person lying on their back. Each breath tilts the board by a fraction of a
degree. The LSM9DS1 accelerometer sees that as a tiny change in the direction of
gravity. We:

  1. convert acceleration to pitch/roll angles (degrees),
  2. band-pass both angles (0.05-0.7 Hz = 3-42 breaths/min) with biquads,
  3. project them onto their principal axis (2x2 PCA over the last 30 s),
  4. count breaths with a hysteresis zero-crossing detector,
  5. compute respiration rate (median breath interval over 30 s),
  6. raise apnea / tachypnea / bradypnea flags, show a breathing bar on the
     8x8 LED matrix and publish JSON over MQTT (TLS + username/password).

Topics (DEVICE = MQTT username, enforced by the broker ACL):
  resp/DEVICE/wave    5 Hz   {"ts": ms, "v": deg}
  resp/DEVICE/vitals  0.5 Hz {"ts", "rr_bpm"?, "since_breath_s"?, "amp_deg", "quality", "motion", "breaths"}
  resp/DEVICE/alert   on change + every 30 s {"ts", "apnea", "tachypnea", "bradypnea"}
  resp/DEVICE/status  retained "online" / "offline" (LWT)

Configuration comes only from environment variables (see resp.env.example).
Run with --simulate to test the whole pipeline without a Sense HAT.
"""
import argparse
import json
import math
import os
import random
import signal
import statistics
import sys
import time
from collections import deque


def env(name, default=None, cast=str):
    value = os.environ.get(name, default)
    if value is None:
        sys.exit(f"Missing required environment variable {name}")
    return cast(value)


class Biquad:
    """RBJ-cookbook 2nd-order Butterworth low-pass or high-pass filter."""

    def __init__(self, kind, fc, fs, q=1 / math.sqrt(2)):
        w0 = 2 * math.pi * fc / fs
        cw, alpha = math.cos(w0), math.sin(w0) / (2 * q)
        if kind == "lp":
            b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
        elif kind == "hp":
            b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
        else:
            raise ValueError(kind)
        a0 = 1 + alpha
        self.kind = kind
        self.b = (b0 / a0, b1 / a0, b2 / a0)
        self.a = (-2 * cw / a0, (1 - alpha) / a0)
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def prime(self, x):
        """Start in steady state for a constant input x (no start-up spike)."""
        self.x1 = self.x2 = x
        self.y1 = self.y2 = x if self.kind == "lp" else 0.0

    def __call__(self, x):
        b0, b1, b2 = self.b
        a1, a2 = self.a
        y = b0 * x + b1 * self.x1 + b2 * self.x2 - a1 * self.y1 - a2 * self.y2
        self.x2, self.x1 = self.x1, x
        self.y2, self.y1 = self.y1, y
        return y


class Window2D:
    """Last N samples of two signals; principal axis via 2x2 covariance."""

    def __init__(self, size):
        self.buf = deque(maxlen=size)

    def add(self, x, y):
        self.buf.append((x, y))

    def __len__(self):
        return len(self.buf)

    def principal(self):
        n = len(self.buf)
        mx = sum(x for x, _ in self.buf) / n
        my = sum(y for _, y in self.buf) / n
        a = sum((x - mx) ** 2 for x, _ in self.buf) / n
        c = sum((y - my) ** 2 for _, y in self.buf) / n
        b = sum((x - mx) * (y - my) for x, y in self.buf) / n
        theta = 0.5 * math.atan2(2 * b, a - c)
        lam = (a + c) / 2 + math.sqrt(((a - c) / 2) ** 2 + b * b)
        return math.cos(theta), math.sin(theta), math.sqrt(max(lam, 0.0))


class BreathDetector:
    """Hysteresis zero-crossing detector: a breath = swing below -thr then above +thr."""

    def __init__(self, min_interval_s):
        self.min_interval = min_interval_s
        self.armed = False
        self.last = None
        self.times = deque(maxlen=64)
        self.count = 0

    def update(self, t, s, thr):
        if s < -thr:
            self.armed = True
        elif self.armed and s > thr:
            self.armed = False
            if self.last is None or t - self.last >= self.min_interval:
                self.last = t
                self.times.append(t)
                self.count += 1
                return True
        return False

    def rate(self, now, window_s):
        ts = [t for t in self.times if now - t <= window_s]
        if len(ts) < 3:
            return None
        intervals = [b - a for a, b in zip(ts, ts[1:])]
        return 60.0 / statistics.median(intervals)


class SimIMU:
    """Synthetic chest-tilt signal: normal, tachypnea, normal, apnea, bradypnea (180 s cycle)."""

    def __init__(self, fs):
        self.dt = 1.0 / fs
        self.t = 0.0
        self.phase = 0.0

    def read(self):
        self.t += self.dt
        cyc = self.t % 180
        bpm = 14 if cyc < 60 else 30 if cyc < 90 else 14 if cyc < 120 else 0 if cyc < 150 else 6
        amp = 0.6 if bpm else 0.0
        self.phase += 2 * math.pi * (bpm / 60.0) * self.dt
        pitch = math.radians(3.0 + amp * math.sin(self.phase))
        roll = math.radians(-1.5 + 0.3 * amp * math.sin(self.phase))
        noise = lambda: random.gauss(0.0, 0.002)  # ~2 mg sensor noise
        return (math.sin(pitch) + noise(),
                math.cos(pitch) * math.sin(roll) + noise(),
                math.cos(pitch) * math.cos(roll) + noise())


def tilt_deg(ax, ay, az):
    pitch = math.degrees(math.atan2(ax, math.sqrt(ay * ay + az * az)))
    roll = math.degrees(math.atan2(ay, az))
    return pitch, roll


def make_client(device):
    import paho.mqtt.client as mqtt  # paho-mqtt >= 2.0

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{device}-{os.getpid()}")
    client.username_pw_set(env("MQTT_USER"), env("MQTT_PASSWORD"))
    client.tls_set(ca_certs=env("MQTT_CA", "ca.crt"))  # verifies broker cert + hostname
    status = f"resp/{device}/status"
    client.will_set(status, "offline", qos=1, retain=True)
    client.max_queued_messages_set(1000)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(c, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"MQTT connect failed: {reason_code}", file=sys.stderr)
            return
        print("MQTT connected", flush=True)
        c.publish(status, "online", qos=1, retain=True)

    def on_disconnect(c, userdata, flags, reason_code, properties):
        print(f"MQTT disconnected: {reason_code}", file=sys.stderr)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.connect_async(env("MQTT_HOST"), env("MQTT_PORT", "8883", int), keepalive=30)
    client.loop_start()
    return client


GREEN, AMBER, RED, BLUE, OFF = (0, 160, 0), (200, 110, 0), (220, 0, 0), (0, 0, 160), (0, 0, 0)


def render(sense, s, scale, color):
    level = max(0, min(8, round(4 + 4 * s / scale)))
    pixels = []
    for row in range(8):
        pixels.extend([color if row >= 8 - level else OFF] * 8)
    sense.set_pixels(pixels)


def main():
    ap = argparse.ArgumentParser(description="Sense HAT respiration monitor (educational only)")
    ap.add_argument("--simulate", action="store_true", help="use a synthetic signal instead of the Sense HAT")
    ap.add_argument("--no-mqtt", action="store_true", help="print vitals to stdout instead of publishing")
    ap.add_argument("--fast", action="store_true", help="with --simulate: run faster than real time")
    ap.add_argument("--duration", type=float, default=0, help="stop after N seconds (0 = forever)")
    args = ap.parse_args()
    if args.fast and not args.simulate:
        ap.error("--fast only works with --simulate")

    fs = env("FS_HZ", "20", float)
    apnea_s = env("APNEA_S", "20", float)
    rr_low = env("RR_LOW", "8", float)
    rr_high = env("RR_HIGH", "25", float)
    min_amp = env("MIN_AMP_DEG", "0.08", float)
    motion_g = env("MOTION_G", "0.12", float)
    device = os.environ.get("MQTT_USER", "resp-sim")

    client = None if args.no_mqtt else make_client(device)

    sense = None
    if args.simulate:
        read_accel = SimIMU(fs).read
    else:
        from sense_hat import SenseHat

        sense = SenseHat()
        sense.set_imu_config(False, False, True)  # compass off, gyro off, accel on
        sense.low_light = True

        def read_accel():
            a = sense.get_accelerometer_raw()
            return a["x"], a["y"], a["z"]

    def publish(kind, payload, qos=0):
        if client is not None:
            client.publish(f"resp/{device}/{kind}", json.dumps(payload, separators=(",", ":")), qos=qos)
        elif kind != "wave":
            print(kind, json.dumps(payload), flush=True)

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    chains = [(Biquad("hp", 0.05, fs), Biquad("lp", 0.7, fs)) for _ in range(2)]
    p0, r0 = tilt_deg(*read_accel())
    for (hp, lp), x0 in zip(chains, (p0, r0)):
        hp.prime(x0)
        lp.prime(0.0)

    win = Window2D(int(30 * fs))
    det = BreathDetector(min_interval_s=1.5)  # max 40 breaths/min
    direction, sigma = (1.0, 0.0), 0.0
    alerts = {"apnea": 0, "tachypnea": 0, "bradypnea": 0}
    last_alert_pub, motion_until = -1e9, -1e9
    wave_every = max(1, round(fs / 5))
    vitals_every = max(1, round(2 * fs))
    t0 = time.time()
    n = 0
    next_tick = time.monotonic()

    try:
        while running:
            ax, ay, az = read_accel()
            now = t0 + n / fs if args.fast else time.time()
            n += 1
            if args.duration and now - t0 >= args.duration:
                break

            if abs(math.sqrt(ax * ax + ay * ay + az * az) - 1.0) > motion_g:
                motion_until = now + 2.0  # ignore 2 s after a bump / movement
            moving = now < motion_until

            p, r = tilt_deg(ax, ay, az)
            fp = chains[0][1](chains[0][0](p))
            fr = chains[1][1](chains[1][0](r))
            win.add(fp, fr)

            if n % int(fs) == 0 and len(win) >= 5 * fs:
                ux, uy, sigma = win.principal()
                if ux * direction[0] + uy * direction[1] < 0:  # keep the sign stable
                    ux, uy = -ux, -uy
                direction = (ux, uy)
            s = fp * direction[0] + fr * direction[1]
            thr = max(min_amp, 0.5 * sigma)

            if not moving and now - t0 > 10:  # 10 s filter warm-up
                det.update(now, s, thr)

            since = (now - det.last) if det.last is not None else None
            rr = det.rate(now, 30.0) if since is not None and since < apnea_s else None
            quality = 1 if sigma >= min_amp and not moving else 0
            new_alerts = {
                "apnea": int(since is not None and since >= apnea_s and not moving),
                "tachypnea": int(rr is not None and rr > rr_high),
                "bradypnea": int(rr is not None and rr < rr_low),
            }

            ts = int(now * 1000)
            if n % wave_every == 0:
                publish("wave", {"ts": ts, "v": round(s, 4)})
                if sense is not None:
                    color = RED if new_alerts["apnea"] else AMBER if (new_alerts["tachypnea"] or new_alerts["bradypnea"]) else GREEN if quality else BLUE
                    render(sense, s, max(2.5 * sigma, min_amp), color)
            if n % vitals_every == 0:
                vitals = {"ts": ts, "amp_deg": round(sigma, 4), "quality": quality,
                          "motion": int(moving), "breaths": det.count}
                if rr is not None:
                    vitals["rr_bpm"] = round(rr, 1)
                if since is not None:
                    vitals["since_breath_s"] = round(since, 1)
                publish("vitals", vitals, qos=1)
            if new_alerts != alerts or now - last_alert_pub >= 30:
                if new_alerts != alerts:
                    print(f"ALERT change {alerts} -> {new_alerts}", flush=True)
                alerts, last_alert_pub = new_alerts, now
                publish("alert", {"ts": ts, **alerts}, qos=1)

            if not args.fast:
                next_tick += 1.0 / fs
                delay = next_tick - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -1.0:  # fell behind (e.g. system hiccup): resync
                    next_tick = time.monotonic()
    finally:
        if sense is not None:
            sense.clear()
        if client is not None:
            client.publish(f"resp/{device}/status", "offline", qos=1, retain=True).wait_for_publish(2)
            client.disconnect()
            client.loop_stop()


if __name__ == "__main__":
    main()
