#!/usr/bin/env python3
"""Simulate the educational thermal cycler and publish the same MQTT JSON as the firmware.

Educational only. Not a certified medical device or validated thermal cycler.
"""
import json
import os
import ssl
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "8883"))
CA = os.environ.get("MQTT_CA", "mosquitto/certs/ca.crt")
DEVICE = os.environ.get("SIM_DEVICE_ID", "sim01")
PASSWORD = os.environ["SIM_MQTT_PASSWORD"]
SPEED = float(os.environ.get("SIM_SPEED", "8"))

BASE = f"lab/cycler/{DEVICE}"
BAND = 1.0
KP, KI, KD = 4.0, 0.08, 8.0


def profile(cycles):
    steps = [("init_denature", 95.0, 20, 0)]
    for c in range(1, cycles + 1):
        steps.append(("denature", 95.0, 10, c))
        steps.append(("anneal", 55.0, 15, c))
        steps.append(("extend", 72.0, 20, c))
    steps.append(("final_extend", 72.0, 30, 0))
    steps.append(("cool_hold", 15.0, 60, 0))
    return steps


class Plant:
    def __init__(self):
        self.temp = 24.0
        self.ambient = 24.0

    def step(self, heat, cool, dt):
        # heat and cool are fractions 0..1
        self.temp += (1.8 * heat - 1.4 * cool - 0.006 * (self.temp - self.ambient)) * dt
        self.temp = max(4.0, min(110.0, self.temp))


def main():
    cycles = 3
    steps = []
    idx = 0
    running = False
    state = "idle"
    setpoint = 24.0
    heat = 0.0
    cool = 0.0
    i_term = 0.0
    last_temp = None
    d_filt = 0.0
    in_band = 0
    hold_left = 0.0
    ramp_elapsed = 0.0
    plant = Plant()

    client = mqtt.Client(client_id=DEVICE)
    client.username_pw_set(DEVICE, PASSWORD)
    client.tls_set(ca_certs=CA, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(f"{BASE}/status", "offline", qos=1, retain=True)

    def publish_event(name, step_name, cycle):
        payload = {"event": name, "step": step_name, "state": state, "cycle": cycle}
        client.publish(f"{BASE}/event", json.dumps(payload), qos=1)

    def stop(reason):
        nonlocal running, state, heat, cool, i_term
        running = False
        heat = 0.0
        cool = 0.0
        i_term = 0.0
        state = reason
        step_name = steps[idx][0] if steps and idx < len(steps) else "-"
        cycle = steps[idx][3] if steps and idx < len(steps) else 0
        publish_event(reason, step_name, cycle)

    def start():
        nonlocal steps, idx, running, state, setpoint, i_term, last_temp, d_filt
        nonlocal in_band, hold_left, ramp_elapsed
        steps = profile(cycles)
        idx = 0
        setpoint = steps[0][1]
        i_term = 0.0
        last_temp = None
        d_filt = 0.0
        in_band = 0
        hold_left = 0.0
        ramp_elapsed = 0.0
        running = True
        state = "ramp"
        publish_event("start", steps[0][0], steps[0][3])

    def on_connect(cli, userdata, flags, rc):
        if rc == 0:
            cli.publish(f"{BASE}/status", "online", qos=1, retain=True)
            cli.subscribe(f"{BASE}/cmd/#", qos=1)
            print("simulator connected", flush=True)
        else:
            print("simulator connect failed", rc, flush=True)

    def on_message(cli, userdata, msg):
        nonlocal cycles
        topic = msg.topic
        payload = msg.payload.decode("utf-8", "replace").strip()
        if topic.endswith("/cmd/abort") and running:
            stop("aborted")
        elif topic.endswith("/cmd/cycles") and not running:
            try:
                value = int(payload)
            except ValueError:
                return
            if 1 <= value <= 30:
                cycles = value
        elif topic.endswith("/cmd/start") and not running:
            start()

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(HOST, PORT, keepalive=30)
    client.loop_start()
    time.sleep(1)
    start()

    dt = 0.5
    try:
        while True:
            time.sleep(dt / max(SPEED, 0.1))
            if running:
                err = setpoint - plant.temp
                d_raw = 0.0 if last_temp is None else (plant.temp - last_temp) / dt
                last_temp = plant.temp
                d_filt = 0.7 * d_filt + 0.3 * d_raw
                i_next = max(-100.0, min(100.0, i_term + KI * err * dt))
                out = KP * err + i_next - KD * d_filt
                saturating = (out > 100.0 and err > 0) or (out < -100.0 and err < 0)
                if not saturating:
                    i_term = i_next
                out = max(-100.0, min(100.0, KP * err + i_term - KD * d_filt))
                heat = out if out > 0 else 0.0
                cool = -out if out < 0 else 0.0
                plant.step(heat / 100.0, cool / 100.0, dt)

                name, target, hold_s, cycle = steps[idx]
                if state == "ramp":
                    ramp_elapsed += dt
                    if abs(plant.temp - setpoint) <= BAND:
                        in_band += 1
                    else:
                        in_band = 0
                    if in_band >= 2:
                        state = "hold"
                        hold_left = float(hold_s)
                        publish_event("hold", name, cycle)
                    elif ramp_elapsed > 180:
                        stop("ramp_timeout")
                elif state == "hold":
                    hold_left -= dt
                    if hold_left <= 0:
                        idx += 1
                        i_term = 0.0
                        in_band = 0
                        ramp_elapsed = 0.0
                        if idx >= len(steps):
                            running = False
                            heat = 0.0
                            cool = 0.0
                            state = "done"
                            publish_event("done", "cool_hold", 0)
                        else:
                            setpoint = steps[idx][1]
                            state = "ramp"
                            publish_event("step", steps[idx][0], steps[idx][3])
            else:
                heat = 0.0
                cool = 0.0
                plant.step(0.0, 0.0, dt)
                if state == "done" and plant.temp < 30:
                    start()

            step_name = steps[idx][0] if running and idx < len(steps) else "-"
            cycle = steps[idx][3] if running and idx < len(steps) else 0
            tele = {
                "t": round(plant.temp, 2),
                "sp": round(setpoint, 2),
                "heat": round(heat, 1),
                "cool": round(cool, 1),
                "cycle": cycle,
                "cycles": cycles,
                "lid": 1,
                "step": step_name,
                "state": state,
                "rssi": -58,
            }
            client.publish(f"{BASE}/telemetry", json.dumps(tele), qos=0)
            print(tele, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(f"{BASE}/status", "offline", qos=1, retain=True)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
