# Raspberry Pi + Sense HAT v2 skin-response (EDA/GSR) logger → PostgreSQL over TLS → Grafana

> **Educational only.** This is not a certified medical device, so don't use it to diagnose, screen or monitor anyone.
>
> **Electrical safety:** the finger electrodes touch skin. While someone is wearing them, run the Pi from a battery/power bank or an isolated USB supply, and don't connect it to any mains-powered device (laptop on its charger, monitor, HDMI, Ethernet to a mains PC). Use SSH over Wi-Fi to watch it. Stop if the skin gets irritated.
>
> **Not tested on hardware.** This was written and checked against the library APIs, but nobody has run it on a bench yet.

## Goal

Measure electrodermal activity (EDA), the small change in skin conductance that comes with sweat-gland activity. A Grove GSR sensor feeds an ADS1115 16-bit ADC on your Raspberry Pi with the Sense HAT v2. A Python logger samples at 20 Hz and splits the signal into a slow **tonic** level (SCL) and a fast **phasic** part. It detects **skin conductance responses (SCRs)** and draws the phasic signal as a scrolling bar graph on the 8×8 LED matrix, flashing amber on each SCR. Press the joystick to log a stimulus marker. Batches go to PostgreSQL 16 over TLS with least-privilege roles, and Grafana shows the signal, SCR count, and markers as annotations.

## Parts

| Qty | Part |
|---|---|
| 1 | Raspberry Pi 3/4/5 with Raspberry Pi OS Bookworm (64-bit) |
| 1 | Sense HAT v2 (yours) |
| 1 | GPIO stacking header or GPIO breakout/T-cobbler, so you can reach 3V3, GND, SDA and SCL under the HAT |
| 1 | Grove GSR sensor (v1.2) with finger-strap electrodes |
| 1 | ADS1115 16-bit I2C ADC breakout (address 0x48) |
| 1 | Grove-to-female-jumper cable plus a few jumper wires |
| 1 | USB power bank for the Pi (needed for the isolation rule above) |
| 1 | Linux machine with Docker Engine and Compose v2 on the same LAN (it can be the Pi itself) |

## Wiring

The Sense HAT shares the I2C bus (it uses 0x1C, 0x29, 0x46, 0x5C, 0x5F, 0x6A). The ADS1115 at **0x48** doesn't conflict with any of them.

| From | To | Pi physical pin |
|---|---|---|
| ADS1115 VDD | 3.3 V | 1 |
| ADS1115 GND | GND | 6 |
| ADS1115 SDA | GPIO2 / SDA1 | 3 |
| ADS1115 SCL | GPIO3 / SCL1 | 5 |
| ADS1115 ADDR | GND (sets 0x48) | 9 |
| ADS1115 A0 | Grove GSR **SIG** (yellow) | — |
| Grove GSR VCC (red) | 3.3 V | 17 |
| Grove GSR GND (black) | GND | 14 |
| Grove GSR NC (white) | not connected | — |
| Finger straps | index and middle finger of the non-dominant hand | — |

Power the GSR board from **3.3 V**, not 5 V, so its output can never exceed the ADS1115 supply.

## Files

```
2026-12-10-rpi-sensehat-gsr-eda-postgres-grafana/
├── README.md
├── .gitignore
├── pi/
│   ├── eda_logger.py           # sampler, SCR detector, LED view, PostgreSQL writer
│   ├── requirements.txt
│   ├── eda.env.example         # copy to eda.env (gitignored)
│   ├── setup-pi.sh
│   └── eda-logger.service      # systemd unit
└── server/
    ├── docker-compose.yml      # PostgreSQL 16 (TLS) + Grafana 11
    ├── .env.example            # copy to .env (gitignored)
    ├── gen-certs.sh            # private lab CA + server cert
    ├── postgres/pg_hba.conf    # TLS-only, app roles only
    ├── postgres/init/01-schema.sql
    ├── postgres/init/02-roles.sh
    └── grafana/
        ├── provisioning/datasources/postgres.yml
        ├── provisioning/dashboards/dashboards.yml
        └── dashboards/eda.json
```

## Run it

### 1. Server (Docker host)

```bash
cd server
cp .env.example .env && chmod 600 .env     # fill in long random passwords
./gen-certs.sh 192.168.1.50                # the server's LAN IP or hostname, exactly as the Pi will use it
docker compose up -d
docker compose ps                          # postgres should be "healthy"
```

If you change passwords after the first start, run `docker compose down -v` to recreate the database (this deletes its data), because the init scripts only run on an empty volume.

### 2. Raspberry Pi

```bash
mkdir -p ~/eda && cd ~/eda                  # copy the pi/ files here
chmod +x setup-pi.sh && ./setup-pi.sh
scp you@192.168.1.50:/path/to/server/certs/ca.crt ~/eda/ca.crt
nano eda.env                                # PGHOST, PGPASSWORD (= INGEST_PASSWORD), PGSSLROOTCERT
i2cdetect -y 1                              # 48 should appear next to the Sense HAT addresses
.venv/bin/python eda_logger.py --selftest   # watch A0 change as you touch the straps
```

Then run it in the foreground:

```bash
set -a; . ./eda.env; set +a
.venv/bin/python eda_logger.py
```

Or as a service (edit the user and paths in the unit first):

```bash
sudo cp eda-logger.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now eda-logger
journalctl -u eda-logger -f
```

### 3. Grafana

Open `http://<server>:3000` and sign in with GF_ADMIN_USER / GF_ADMIN_PASSWORD. Then open **Biomedicine → EDA / GSR (Sense HAT + ADS1115)**.

## Verify it works

1. **Contact check:** with the straps off, the LED matrix shows a red X. Put them on, sit still for 30 s, and the green bars settle around the middle row.
2. **Evoke an SCR:** take a sudden deep breath and hold it for 2 s, or have someone clap behind you. Within 1 to 3 s the matrix flashes amber and the log prints `SCR detected: +0.0xx V`. If the voltage *falls* when you react, set `EDA_INVERT=1`. If you get too many or too few SCRs, adjust `EDA_SCR_THRESHOLD_V` (0.01 to 0.05).
3. **Marker:** press the joystick in. The matrix flashes blue and a blue annotation appears in Grafana.
4. **TLS is really on** (from the Pi):
   ```bash
   set -a; . ./eda.env; set +a
   psql -c "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid();"
   ```
   Expect `ssl = t`. Also check that plaintext is refused: `PGSSLMODE=disable psql -c "select 1"` should fail with *pg_hba.conf rejects connection*.
5. **Rows are arriving** (on the server):
   ```bash
   docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d eda -c "SELECT count(*), max(ts) FROM eda_samples; SELECT * FROM eda_scr_per_minute ORDER BY minute DESC LIMIT 5;"'
   ```
6. **Least privilege:** as eda_ingest, `psql -c "SELECT * FROM eda_samples LIMIT 1"` should fail with *permission denied*.
7. **Outage tolerance:** run `docker compose stop postgres` for 30 s, then start it again. The logger warns, keeps up to 10 minutes buffered, and backfills. "Last sample age" in Grafana drops back to about 1 s.

## Security notes

- No credentials in code: the Pi reads libpq `PG*` variables from `eda.env` (mode 600), and the server reads `.env`. Only `.example` templates are committed.
- PostgreSQL requires TLS for every network client (`hostssl` plus a `reject` fallback), uses SCRAM-SHA-256, and the Pi checks the server certificate against your private CA with `sslmode=verify-full`.
- The Pi's role can only INSERT. Grafana's role can only SELECT. The admin role can't log in over the network at all, so use `docker compose exec`.
- Port 5432 should only be reachable from your IoT VLAN. Put Grafana behind a reverse proxy with HTTPS if it leaves your LAN.
- Treat EDA recordings as personal health data: don't publish real recordings, and set a retention policy.

## Extension idea

Add a **stimulus protocol runner**: a small script that scrolls timed prompts on the Sense HAT (2 min rest → 1 min paced breathing → 1 min mental arithmetic → 2 min rest). It logs a marker at each phase change, and a SQL query computes SCR rate and mean amplitude per phase, which makes a neat demo of sympathetic arousal. You could also add a MAX30102 on the same I2C bus to correlate heart rate with EDA.
