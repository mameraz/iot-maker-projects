-- Rule A: confirmed fall. Fire when falls > 0, evaluate every 1m
SELECT count(*) AS falls FROM fall_events
WHERE status = 'confirmed' AND time > now() - interval '5 minutes';
