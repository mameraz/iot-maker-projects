-- Run with: docker compose exec timescaledb psql -U postgres -d incubator -f - < db/queries.sql

-- Latest readings
SELECT time, device_id, temp_c, setpoint_c, output_pct, state
FROM incubator_telemetry ORDER BY time DESC LIMIT 10;

-- Share of time inside +/-0.5 C of setpoint (last 24 h, running only)
SELECT device_id,
       round(100.0 * avg((abs(temp_c - setpoint_c) <= 0.5)::int), 1) AS pct_in_band,
       round(max(temp_c - setpoint_c)::numeric, 2)                   AS max_overshoot_c,
       round(avg(output_pct)::numeric, 1)                            AS mean_output_pct
FROM incubator_telemetry
WHERE time > now() - INTERVAL '24 hours' AND state = 'run'
GROUP BY device_id;

-- Setpoint changes and how long each took to settle within 0.25 C
WITH changes AS (
  SELECT device_id, time, setpoint_c,
         lag(setpoint_c) OVER (PARTITION BY device_id ORDER BY time) AS prev_sp
  FROM incubator_telemetry
  WHERE time > now() - INTERVAL '7 days'
)
SELECT c.device_id, c.time AS changed_at, c.prev_sp, c.setpoint_c,
       (SELECT min(t.time) FROM incubator_telemetry t
         WHERE t.device_id = c.device_id AND t.time > c.time
           AND abs(t.temp_c - t.setpoint_c) <= 0.25) - c.time AS time_to_band
FROM changes c
WHERE c.prev_sp IS NOT NULL AND c.prev_sp <> c.setpoint_c
ORDER BY changed_at DESC;

-- 1-minute rollup
SELECT * FROM incubator_1m WHERE device_id = 'incubator01' ORDER BY bucket DESC LIMIT 30;
