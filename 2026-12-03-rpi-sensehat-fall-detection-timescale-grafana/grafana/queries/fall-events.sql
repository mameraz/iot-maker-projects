SELECT time, device, round(peak_g::numeric, 2) AS peak_g, status
FROM fall_events WHERE $__timeFilter(time) ORDER BY time DESC;
