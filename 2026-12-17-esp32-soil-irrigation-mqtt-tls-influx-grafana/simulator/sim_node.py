#!/usr/bin/env python3
"""Simulate the ESP32 irrigation node so you can test the whole stack without hardware.

Usage (from the project folder, after setup.sh and docker compose up -d):
    python3 -m venv .venv && . .venv/bin/activate && pip install -r simulator/requirements.txt
    export MQTT_PASSWORD='the MQTT_DEVICE_PASSWORD from .env'
    python3 simulator/sim_node.py --host localhost --user plant01
"""
import argparse
import json
import os
import random
import ssl
import threading
import time

import paho.mqtt.client as mqtt


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    p.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", "8883")))
    p.add_argument("--ca", default=os.environ.get("MQTT_CA", "mosquitto/certs/ca.crt"))
    p.add_argument("--user", default=os.environ.get("MQTT_USER", "plant01"))
    p.add_argument("--interval", type=float, default=5.0, help="seconds between telemetry messages")
    a = p.parse_args()

    password = os.environ.get("MQTT_PASSWORD")
    if not password:
        raise SystemExit("Set MQTT_PASSWORD in the environment (MQTT_DEVICE_PASSWORD from .env).")

    base = f"garden/{a.user}"
    lock = threading.Lock()
    s = {"moisture": 45.0, "low": 35, "pulse_s": 5, "soak_s": 60, "max_daily_s": 120,
         "auto": True, "pump_until": 0.0, "pump_start": 0.0, "pump_s_today": 0.0,
         "last_water": 0.0, "tank_ok": 1}

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=a.user)
    client.username_pw_set(a.user, password)
    client.tls_set(ca_certs=a.ca, tls_version=ssl.PROTOCOL_TLS_CLIENT)  # verifies cert + hostname
    client.will_set(f"{base}/status", "offline", qos=1, retain=True)

    def event(name, reason, seconds=0.0):
        client.publish(f"{base}/event", json.dumps(
            {"event": name, "reason": reason, "seconds": round(seconds, 1)}), qos=1)
        print("event", name, reason, round(seconds, 1))

    def start(seconds, reason):  # call with lock held
        now = time.time()
        if s["pump_until"] > now:
            return
        if not s["tank_ok"]:
            return event("blocked", "tank_empty")
        remaining = s["max_daily_s"] - s["pump_s_today"]
        if remaining <= 0:
            return event("blocked", "daily_cap")
        dur = min(max(1, min(30, seconds)), remaining)
        s["pump_start"], s["pump_until"] = now, now + dur
        event("water_start", reason, dur)

    def stop(reason):  # call with lock held
        now = time.time()
        if s["pump_until"] <= 0:
            return
        ran = min(now, s["pump_until"]) - s["pump_start"]
        s["pump_s_today"] += ran
        s["pump_until"], s["last_water"] = 0.0, now
        event("water_stop", reason, ran)

    def on_connect(c, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print("connect failed:", reason_code)
            return
        print("connected")
        c.publish(f"{base}/status", "online", qos=1, retain=True)
        c.subscribe([(f"{base}/cmd", 1), (f"{base}/config", 1)])

    def on_message(c, userdata, msg):
        try:
            data = json.loads(msg.payload)
        except ValueError:
            return
        with lock:
            if msg.topic.endswith("/config"):
                for k in ("low", "pulse_s", "soak_s", "max_daily_s"):
                    if k in data:
                        s[k] = int(data[k])
                if "auto" in data:
                    s["auto"] = bool(data["auto"])
                event("config_applied", "remote")
            elif data.get("cmd") == "water":
                start(int(data.get("seconds", s["pulse_s"])), "manual")
            elif data.get("cmd") == "stop":
                stop("manual")

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(a.host, a.port, keepalive=30)
    client.loop_start()
    try:
        while True:
            time.sleep(a.interval)
            with lock:
                now = time.time()
                pumping = s["pump_until"] > now
                if s["pump_until"] and not pumping:
                    stop("done")
                # Pumping wets the soil quickly; otherwise it dries slowly (sped up for the demo).
                s["moisture"] += 3.0 * a.interval if pumping else -random.uniform(0.2, 0.8)
                s["moisture"] = max(0.0, min(100.0, s["moisture"]))
                soaked = now - s["last_water"] >= s["soak_s"]
                if s["auto"] and not pumping and soaked and s["moisture"] < s["low"]:
                    start(s["pulse_s"], "auto")
                raw = int(2900 - s["moisture"] / 100.0 * (2900 - 1250))
                tele = {"raw": raw, "sensor_ok": 1, "moisture": round(s["moisture"], 1),
                        "low": s["low"], "tank_ok": s["tank_ok"], "pump": int(s["pump_until"] > now),
                        "pump_s_today": round(s["pump_s_today"], 1), "auto": int(s["auto"]),
                        "rssi": random.randint(-70, -55), "uptime_s": int(now)}
            client.publish(f"{base}/telemetry", json.dumps(tele))
            print(tele)
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(f"{base}/status", "offline", qos=1, retain=True).wait_for_publish(2)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
