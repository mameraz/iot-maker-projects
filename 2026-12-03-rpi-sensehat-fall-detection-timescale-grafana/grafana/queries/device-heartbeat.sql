SELECT EXTRACT(EPOCH FROM now() - max(time)) AS "seconds since last reading" FROM env_readings;
