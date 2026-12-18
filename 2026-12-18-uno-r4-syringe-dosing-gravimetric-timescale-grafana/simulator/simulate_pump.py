#!/usr/bin/env python3
"""Hardware-free simulator for the UNO R4 WiFi gravimetric syringe-dosing prototype.
Publishes realistic telemetry + a scripted occlusion fault over MQTT TLS.
Educational prototype only — not a certified medical device.
"""

import json
import math
import os
import random
import ssl
import time

import paho.mqtt.client as mqtt


def load_env(path: str = ".env") -> dict:
    env = dict(os.environ)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    return env


def main() -> None:
    env = load_env()
    host = env.get("SIM_MQTT_HOST", "127.0.0.1")
    port = int(env.get("SIM_MQTT_PORT", "8883"))
    device_id = env.get("MQTT_DEVICE_USER", "pump01")
    password = env["MQTT_DEVICE_PASS"]
    ca_cert = env.get("SIM_CA_CERT", "mosquitto/certs/ca.crt")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{device_id}-sim")
    client.username_pw_set(device_id, password)
    client.tls_set(ca_certs=ca_cert, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    # Local simulation connects to 127.0.0.1 while cert SAN is BROKER_IP
    if host in ("127.0.0.1", "localhost"):
        client.tls_insecure_set(True)
    client.will_set(f"dosing/{device_id}/status", payload="offline", qos=1, retain=True)

    client.connect(host, port, keepalive=30)
    client.loop_start()
    client.publish(f"dosing/{device_id}/status", "online", qos=1, retain=True)

    target_rate = 12.0  # mL/h (benchtop water test)
    cmd_vol = 0.0
    grav_vol = 0.0
    hourly_vol = 0.0
    tick = 0

    print(f"Simulating {device_id} -> mqtts://{host}:{port} (Ctrl+C to stop)")
    try:
        while True:
            tick += 1
            dt_hours = 2.0 / 3600.0
            # Ticks 1..20: normal dosing; 21..26: simulated partial occlusion; 27..30: faulted/paused; then reset
            phase = tick % 32
            if 1 <= phase <= 20:
                state = "DOSING"
                actual_rate = target_rate * (1.0 + random.uniform(-0.025, 0.025))
                cmd_vol += target_rate * dt_hours
                grav_vol += actual_rate * dt_hours
                hourly_vol += actual_rate * dt_hours
            elif 21 <= phase <= 25:
                state = "DOSING"
                # Tubing pinched -> gravimetric rate drops
                actual_rate = target_rate * 0.45
                cmd_vol += target_rate * dt_hours
                grav_vol += actual_rate * dt_hours
                hourly_vol += actual_rate * dt_hours
            elif phase == 26:
                state = "FAULT_OCCLUSION"
                actual_rate = 0.0
                client.publish(
                    f"dosing/{device_id}/fault",
                    json.dumps({
                        "fault": "FAULT_OCCLUSION",
                        "detail": "Gravimetric under-delivery >15% vs commanded stepper volume",
                    }),
                    qos=1,
                )
            elif 27 <= phase <= 30:
                state = "FAULT_OCCLUSION"
                actual_rate = 0.0
            else:
                state = "IDLE"
                actual_rate = 0.0
                cmd_vol = 0.0
                grav_vol = 0.0

            err_pct = 0.0
            if cmd_vol > 0.02:
                err_pct = ((grav_vol - cmd_vol) / cmd_vol) * 100.0

            payload = {
                "state": state,
                "target_rate_ml_h": round(target_rate, 3),
                "actual_rate_ml_h": round(actual_rate, 3),
                "cmd_volume_ml": round(cmd_vol, 4),
                "grav_volume_ml": round(grav_vol, 4),
                "grav_error_pct": round(err_pct, 2),
                "hourly_volume_ml": round(hourly_vol, 3),
                "scale_grams": round(grav_vol * 1.0, 3),  # water ~1.0 g/mL
                "limit_ok": True,
                "estop_ok": True,
            }
            client.publish(f"dosing/{device_id}/telemetry", json.dumps(payload), qos=1)
            print(f"[{tick:03d}] {state:16s} rate={actual_rate:5.2f} mL/h err={err_pct:+6.2f}%")
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(f"dosing/{device_id}/status", "offline", qos=1, retain=True)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
