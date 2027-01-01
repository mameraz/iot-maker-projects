// Hourly downsampling task: keeps a year of hourly averages in garden_1h
// while the raw bucket keeps 30 days.
option task = {name: "garden-hourly", every: 1h, offset: 5m}

from(bucket: "garden")
    |> range(start: -task.every)
    |> filter(fn: (r) => r._measurement == "soil")
    |> filter(fn: (r) => r._field == "moisture" or r._field == "pump_s_today" or r._field == "rssi")
    |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
    |> set(key: "_measurement", value: "soil_1h")
    |> to(bucket: "garden_1h")
