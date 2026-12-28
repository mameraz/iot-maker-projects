// Runs once, on first start of an empty MongoDB volume, as the root user.
const dbName = process.env.MONGO_DB || "airquality";
const adb = db.getSiblingDB(dbName);

adb.createUser({
  user: process.env.MONGO_APP_USER,
  pwd: process.env.MONGO_APP_PASSWORD,
  roles: [{ role: "readWrite", db: dbName }],
});

adb.createUser({
  user: process.env.MONGO_RO_USER,
  pwd: process.env.MONGO_RO_PASSWORD,
  roles: [{ role: "read", db: dbName }],
});

adb.createCollection("pm_readings", {
  timeseries: {
    timeField: "ts",
    metaField: "device_id",
    granularity: "minutes",
  },
  expireAfterSeconds: 60 * 60 * 24 * 90,
});

adb.createCollection("pm_events");
adb.pm_events.createIndex({ ts: 1 }, { expireAfterSeconds: 60 * 60 * 24 * 180 });
adb.pm_events.createIndex({ device_id: 1, ts: -1 });

adb.createCollection("pm_status");
