SELECT $__timeGroupAlias(time, $__interval), avg(temp_c) AS "Room °C", avg(humidity) AS "RH %"
FROM env_readings
WHERE $__timeFilter(time) AND device = 'pi-bedroom-01'
GROUP BY 1 ORDER BY 1;
