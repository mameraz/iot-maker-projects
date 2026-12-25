-- Rule B: device silent. Fire when value > 60
SELECT EXTRACT(EPOCH FROM now() - max(time)) AS silent_s FROM env_readings;
