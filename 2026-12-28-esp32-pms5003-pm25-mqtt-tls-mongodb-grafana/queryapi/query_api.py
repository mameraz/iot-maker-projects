#!/usr/bin/env python3
"""Read-only JSON API over MongoDB for the Grafana Infinity datasource.

Listens only on the Docker network. It uses the read-only MongoDB user.
"""
import json
import os
import re
from urllib.parse import quote_plus
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pymongo import MongoClient

DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")

MONGO_HOST = os.environ.get("MONGO_HOST", "mongo")
MONGO_DB = os.environ.get("MONGO_DB", "airquality")
MONGO_USER = os.environ["MONGO_RO_USER"]
MONGO_PASS = os.environ["MONGO_RO_PASSWORD"]

uri = (
    f"mongodb://{quote_plus(MONGO_USER)}:{quote_plus(MONGO_PASS)}@{MONGO_HOST}:27017/"
    f"{MONGO_DB}?authSource={MONGO_DB}"
)
db = MongoClient(uri, serverSelectionTimeoutMS=8000)[MONGO_DB]


def iso(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


def parse_ms(raw, default):
    if raw is None or raw == "":
        return default
    try:
        return datetime.fromtimestamp(int(raw) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return default


def device_arg(qs):
    device = (qs.get("device") or ["pms-01"])[0]
    if not DEVICE_RE.match(device):
        return None
    return device


def time_window(qs):
    now = datetime.now(timezone.utc)
    start = parse_ms((qs.get("from") or [None])[0], datetime.fromtimestamp(now.timestamp() - 6 * 3600, tz=timezone.utc))
    end = parse_ms((qs.get("to") or [None])[0], now)
    return start, end


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        try:
            if parsed.path == "/health":
                db.command("ping")
                self.send_json(200, {"ok": True})
                return
            if parsed.path == "/api/devices":
                ids = sorted(db.pm_readings.distinct("device_id"))
                self.send_json(200, [{"device_id": d} for d in ids])
                return

            device = device_arg(qs)
            if device is None:
                self.send_json(400, {"error": "invalid device"})
                return
            start, end = time_window(qs)

            if parsed.path == "/api/readings":
                cur = db.pm_readings.find(
                    {"device_id": device, "ts": {"$gte": start, "$lte": end}},
                    {"_id": 0},
                ).sort("ts", 1).limit(5000)
                rows = []
                for doc in cur:
                    doc["ts"] = iso(doc.get("ts"))
                    rows.append(doc)
                self.send_json(200, rows)
                return

            if parsed.path == "/api/latest":
                doc = db.pm_readings.find_one({"device_id": device}, {"_id": 0}, sort=[("ts", -1)])
                if not doc:
                    self.send_json(200, [])
                    return
                doc["ts"] = iso(doc.get("ts"))
                status = db.pm_status.find_one({"device_id": device}, {"_id": 0})
                if status:
                    doc["link"] = status.get("state")
                self.send_json(200, [doc])
                return

            if parsed.path == "/api/events":
                cur = db.pm_events.find(
                    {"device_id": device, "ts": {"$gte": start, "$lte": end}},
                    {"_id": 0},
                ).sort("ts", -1).limit(500)
                rows = []
                for doc in cur:
                    doc["ts"] = iso(doc.get("ts"))
                    rows.append(doc)
                self.send_json(200, rows)
                return

            self.send_json(404, {"error": "not found"})
        except Exception as exc:
            self.send_json(500, {"error": str(exc)})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    print("query api listening on 8080", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
