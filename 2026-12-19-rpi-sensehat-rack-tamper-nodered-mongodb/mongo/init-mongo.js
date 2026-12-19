// Runs automatically on first MongoDB initialization
const appDbName = process.env.MONGO_APP_DB || "rack_monitor";
const appUser = process.env.MONGO_APP_USER || "rack_ingest";
const appPass = process.env.MONGO_APP_PASS;

if (!appPass) {
  throw new Error("MONGO_APP_PASS must be set in environment");
}

const rackDb = db.getSiblingDB(appDbName);

// Create least-privilege application user scoped only to rack_monitor
rackDb.createUser({
  user: appUser,
  pwd: appPass,
  roles: [{ role: "readWrite", db: appDbName }],
});

// Native MongoDB Time-Series collection (30-day TTL)
rackDb.createCollection("telemetry", {
  timeseries: {
    timeField: "ts",
    metaField: "meta",
    granularity: "seconds",
  },
  expireAfterSeconds: 60 * 60 * 24 * 30,
});

// Excursion & tamper audit trail
rackDb.createCollection("alerts");
rackDb.alerts.createIndex({ device_id: 1, ts: -1 });
rackDb.alerts.createIndex({ severity: 1, acknowledged: 1, ts: -1 });

// Security rejections (invalid/missing HMAC)
rackDb.createCollection("security_rejects");
rackDb.security_rejects.createIndex({ ts: -1 });

// Device online/offline presence (LWT)
rackDb.createCollection("device_status");
rackDb.device_status.createIndex({ device_id: 1 }, { unique: true });

print("Initialized rack_monitor time-series, alerts, security_rejects, and device_status collections.");
