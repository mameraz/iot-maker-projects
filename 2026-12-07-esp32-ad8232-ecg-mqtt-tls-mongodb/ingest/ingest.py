import json, logging, os, time, urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from urllib.parse import quote_plus

import numpy as np
import paho.mqtt.client as mqtt
from pymongo import MongoClient
from pymongo.errors import CollectionInvalid
from scipy.signal import butter, filtfilt, find_peaks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")
E = os.environ
HR_LOW, HR_HIGH = float(E.get("HR_LOW", 40)), float(E.get("HR_HIGH", 140))
WINDOW_S = 8  # seconds of signal per HR estimate

mongo = MongoClient(
    f"mongodb://{quote_plus(E['MONGO_USER'])}:{quote_plus(E['MONGO_PASS'])}@mongo:27017/?authSource=admin")
db = mongo["ecg"]
for name, ttl in (("ecg_raw", 7 * 86400), ("vitals", 90 * 86400)):
    try:
        db.create_collection(name, timeseries={"timeField": "ts", "metaField": "meta",
                                               "granularity": "seconds"}, expireAfterSeconds=ttl)
    except CollectionInvalid:
        pass  # already exists
db.alerts.create_index([("dev", 1), ("ts", -1)])


class DevState:
    def __init__(self):
        self.fs, self.win, self.abn, self.lo_s, self.last_alert = None, deque(), 0, 0.0, {}


states = defaultdict(DevState)


def alert(dev, st, kind, text):
    now = time.time()
    if now - st.last_alert.get(kind, 0) < 60:  # 60 s cooldown per kind
        return
    st.last_alert[kind] = now
    db.alerts.insert_one({"ts": datetime.now(timezone.utc), "dev": dev, "kind": kind, "text": text})
    log.warning("ALERT %s %s: %s", dev, kind, text)
    if url := E.get("NTFY_URL"):
        try:
            req = urllib.request.Request(url, data=text.encode(), headers={"Title": f"ECG {dev}: {kind}"})
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            log.error("ntfy failed: %s", e)


def heart_rate(samples, fs):
    b, a = butter(2, [5, 15], btype="bandpass", fs=fs)  # QRS energy band
    y = np.abs(filtfilt(b, a, np.asarray(samples, dtype=float)))
    peaks, _ = find_peaks(y, distance=int(0.33 * fs), height=0.5 * np.percentile(y, 99))
    if len(peaks) < 4:
        return None
    return 60.0 * fs / float(np.median(np.diff(peaks)))


def on_message(client, userdata, msg):
    try:
        dev = msg.topic.split("/")[1]          # ACL ties the topic to the device user
        p = json.loads(msg.payload)
        fs, lo, s = int(p["fs"]), int(p["lo"]), [int(v) for v in p["s"]]
        ts = datetime.fromtimestamp(p["t0"] / 1000, tz=timezone.utc)
    except (ValueError, KeyError, IndexError, TypeError) as e:
        log.error("bad payload on %s: %s", msg.topic, e)
        return
    db.ecg_raw.insert_one({"ts": ts, "meta": {"dev": dev}, "fs": fs, "lo": lo, "s": s})

    st = states[dev]
    if st.fs != fs:
        st.fs, st.win = fs, deque(maxlen=fs * WINDOW_S)
    if lo:
        st.win.clear()
        st.lo_s += len(s) / fs
        db.vitals.insert_one({"ts": ts, "meta": {"dev": dev}, "lo": 1})
        if st.lo_s >= 10:
            alert(dev, st, "leads_off", f"Leads off for {st.lo_s:.0f} s")
        return
    st.lo_s = 0.0
    st.win.extend(s)
    if len(st.win) < st.win.maxlen:
        return
    hr = heart_rate(st.win, fs)
    if hr is None:
        return
    db.vitals.insert_one({"ts": ts, "meta": {"dev": dev}, "lo": 0, "hr": round(hr, 1)})
    log.info("%s HR %.0f bpm", dev, hr)
    st.abn = st.abn + 1 if (hr < HR_LOW or hr > HR_HIGH) else 0
    if st.abn >= 5:  # ~5 s sustained
        alert(dev, st, "brady" if hr < HR_LOW else "tachy", f"HR {hr:.0f} bpm sustained")


def on_connect(client, userdata, flags, reason_code, properties):
    log.info("MQTT connected: %s", reason_code)
    client.subscribe("ecg/+/raw", qos=0)


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ecg-ingest")
c.username_pw_set(E["MQTT_INGEST_USER"], E["MQTT_INGEST_PASS"])
c.tls_set(ca_certs="/certs/ca.crt")
c.on_connect, c.on_message = on_connect, on_message
c.connect_async(E.get("MQTT_HOST", "mosquitto"), int(E.get("MQTT_PORT", 8883)))
c.loop_forever(retry_first_connection=True)
