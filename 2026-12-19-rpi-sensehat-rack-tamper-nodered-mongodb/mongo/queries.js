// Example MongoDB aggregation queries (run with mongosh)

// 1) Last 5-minute thermal & vibration rollup per rack device
printjson(db.telemetry.aggregate([
  { $match: { ts: { $gte: new Date(Date.now() - 60 * 60 * 1000) } } },
  {
    $group: {
      _id: {
        device_id: "$meta.device_id",
        bucket: {
          $dateTrunc: { date: "$ts", unit: "minute", binSize: 5 }
        }
      },
      avg_temp_c: { $avg: "$temp_c" },
      max_temp_c: { $max: "$temp_c" },
      max_shock_g: { $max: "$shock_delta_g" },
      max_light: { $max: "$light_clear" },
      samples: { $count: {} }
    }
  },
  { $sort: { "_id.bucket": -1 } },
  { $limit: 12 }
]).toArray());

// 2) Active unacknowledged tamper / thermal alerts
printjson(db.alerts.find(
  { acknowledged: false },
  { _id: 0, ts: 1, device_id: 1, severity: 1, reasons: 1, temp_c: 1, light_clear: 1, shock_delta_g: 1 }
).sort({ ts: -1 }).limit(20).toArray());

// 3) Rejected/tampered MQTT payloads (HMAC failures)
printjson(db.security_rejects.find().sort({ ts: -1 }).limit(10).toArray());
