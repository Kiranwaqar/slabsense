# slab/  (Member 3)

The slab engine turns appliance energy into what a family cares about: how many units the month will end at,
whether that crosses the 200-unit protected line, on which day, which appliance is responsible, and roughly what
the bill will be. It publishes a `projection` every 15 simulated minutes and an `alert` when the warning level
changes. Message formats and topics are in `docs/contracts.md`.

| File | What it is |
| --- | --- |
| `tariff.yaml` | Rates and fixed charges from S.R.O. 279(I)/2026 (Annex A-1), the 200-unit rule and the warning settings. |
| `tariff.py` | Applies the tariff: which slab, protected or not, the bill estimate. |
| `api.py` | `SlabEngine` (one per house): month-to-date, projection, cross date, top appliance, bill, warning level, what-if. |
| `runner.py` | The MQTT service: `appliances` (+ `aggregate`) in, `projection`, `alert`, `command` out. |
| `offline.py` | Runs the engine on a CSV without MQTT, one line per day. |
| `backtest.py` | Scores the engine on real meter data and writes `results/slab_backtest*.csv`. |
| `messages.py` | Checks messages against `schemas/`. |
| `reference/` | The tariff notice and the proposal (PDFs). Kept out of git by `slab/.gitignore`. |

Tests: `tests/test_slab.py`, `tests/test_slab_runner.py`, `tests/test_slab_backtest.py` (run `pytest`).
The backtest on `data/processed/` reads parquet files, so `pip install -r requirements.txt` (it includes pyarrow).

## Run it

With the broker, edge service and replayer running (see `edge/README.md`):

```
python -m slab.runner                       # all houses; projection every 15 simulated minutes
python -m edge.plug                         # optional: the virtual smart plug obeys our commands
```

| Option | Default | What it does |
| --- | --- | --- |
| `--units` | `auto` | `auto`: a minute's units come from the meter (`aggregate`) when it has arrived, else from the sum of the appliances. `appliances`: always the sum. |
| `--window-min` | 15 | Projection every N simulated minutes. |
| `--no-commands` | off | Do not send smart-plug commands. |
| `--limit-at` | `critical` | Level at which an appliance is limited (`warn` or `critical`). |
| `--limitable` | `ac water_pump` | Appliances the plug may limit; the one with the most energy this month is chosen. Never the fridge. |
| `--state-file` | none | Save the month's totals on exit and load them on start, so a restart does not start the month from zero. |
| `--exit-after-idle-s` | 0 (never) | Stop when no message has arrived for this long; publishes the last open window. |
| `--host --port --username --password --ca` | | Broker settings, or the `SLABSENSE_MQTT_*` variables (see `edge/mqttio.py`). |

With Member 4's secured stack (`python deploy/setup.py` and `docker compose up -d --build --wait` first), the
broker is TLS on port 8883 and each part logs in as its own user. In PowerShell:

```
$env:SLABSENSE_MQTT_PORT = "8883"; $env:SLABSENSE_MQTT_CA = "deploy/secrets/ca.crt"
$env:SLABSENSE_MQTT_USERNAME = "slab"; $env:SLABSENSE_MQTT_PASSWORD = "<SLAB_PASSWORD from .env>"
python -m slab.runner --exit-after-idle-s 30 --state-file results/slab_state.pkl
```

Start the edge service (user `edge`) and the plug (user `plug`) the same way, wait until the edge says
`listening`, then start the replayer (user `replayer`). The writer stores our `projection` and `alert` messages in
InfluxDB and Grafana shows them.

Without MQTT:

```
python -m slab.offline samples/h01_30days.csv --source true --meter-total
python -m slab.offline samples/h01_30days.csv --source true --meter-total --at 2018-06-10 --what-if ac=-30
python -m slab.backtest                     # data/processed/ if downloaded, else the sample house
python -m slab.backtest data/processed --sweep
```

## How the projection works

- **Clock:** only the message `ts` is used. Months are calendar months of `ts`.
- **Month-to-date:** the kWh of the readings received this month (watts / 60 / 1000 per minute).
- **Projected month-end** = month-to-date / minutes received x minutes in the month. Minutes the meter missed are
  counted at the month's average rate instead of as zero (a real meter still bills them). With no gaps this is
  the same as "month-to-date + daily rate x days left".
- **Cross date:** the day the total goes above 200 at this rate; the real day once it has happened; `null` when
  the projection stays at or under 200. **Margin** = 200 - projected (negative = over the line).
- **Top appliance:** most energy this month, not counting `other` (the leftover). **Share:** its part of the
  month's energy.
- **Bill (PKR, no taxes):** for the projected month-end units, see below.
- **Warning level:** `warn` when the projection is above 200, `critical` when the cross date is 3 days away or
  less (or 200 is already crossed). No warning until 2 days after the month's first reading (too little data;
  counting from the first reading means a replay or restart in the middle of a month also waits). A warning clears
  only when the projection falls 5 kWh below 200, so it does not flicker. All three numbers are in `tariff.yaml`.
- **Suggested cut:** how much less the top appliance must be used for the rest of the month to end at 200. The
  alert text includes it when it is possible (95% or less), e.g. "Using the AC 20% less for the rest of the month
  keeps you under 200 units." `SlabEngine.what_if({"ac": -0.3})` tries any change.

### Why the meter total is preferred

The NILM model's appliance estimates do not always add up to the meter: when it over-estimates, `other` is set to
0 instead of going negative. On the real sample house the estimates add up to 6% more than the meter. So with
`--units auto` the runner takes units from `aggregate` and uses the appliances only for shares. The broker allows
the `slab` user to read `slabsense/+/aggregate` (Member 4's `deploy/mosquitto/acl`). Meter readings wait up to a
month for their appliances message, because in a fast replay the edge can be minutes behind the meter. A minute
with no meter reading falls back to the appliance sum.

## The tariff

From S.R.O. 279(I)/2026 dated 12 February 2026, Annex A-1, residential, sanctioned load under 5 kW, column D
("GOP applicable", what households pay). Read from a blurry scan; rows above 300 units are marked `verified: false`.

| Units | Protected Rs/unit | Non-protected Rs/unit | Fixed Rs/kW/month (P / NP) |
| --- | --- | --- | --- |
| 1-100 | 10.54 | 22.44 | 200 / 275 |
| 101-200 | 13.01 | 28.91 | 300 / 300 |
| 201-300 | | 33.10 | 350 |
| 301-400 ... above 700 | | 36.46, 38.95, 40.22, 41.85, 47.20 | 400, 500, 675, 675, 675 |

- **Protected or not:** a month above 200 units is always non-protected. With `rule_mode: six_month_memory`, a
  month above 200 also makes the next 6 months non-protected. The SRO does not define "protected"; this is our
  reading, and `single_month` is the alternative.
- **Slab benefit** ("only protected residential consumers will be given the benefit of one previous slab"):
  protected: 150 units = 100 x 10.54 + 50 x 13.01. Non-protected: no benefit, so all units at the rate of the slab
  the total falls in, e.g. 250 units = 250 x 33.10.
- **Fixed charge** = Rs/kW/month of the slab x load. The SRO bases it on the sanctioned load for non-ToU homes;
  the data has none, so we use the peak power so far this month (`sanctioned_load_kw` in `tariff.yaml` overrides it).
- Taxes, fuel and quarterly adjustments, and TV fee are not included.

## Messages we publish

Real output for the sample house (`samples/h01_30days.csv`, true sub-meters, meter total) after 9 days.
The fridge is the top appliance because most of this house's use is `other`, which is never named:

```json
{"ts": "2018-06-10T00:00:00Z", "house": "h01", "mtd_kwh": 94.61, "projected_kwh": 315.36, "margin_kwh": -115.36, "cross_date": "2018-06-20", "top_appliance": "fridge", "top_share": 0.152, "est_bill_pkr": 12737.0}
{"ts": "2018-06-10T00:00:00Z", "house": "h01", "level": "warn", "cross_date": "2018-06-20", "top_appliance": "fridge", "top_share": 0.152, "message": "At this pace you cross 200 units on the 20th. The fridge is 15% of your usage."}
```

- `projection`: every window (ts = window end: readings 14:00 to 14:14 give a projection at 14:15).
- `alert`: only when the level changes to `warn` or `critical`. The schema has no "cleared" level, so a cleared
  warning is logged and only shows as the plug's `restore` command.
- `command`: `limit` the `--limitable` appliance with the most energy when the level reaches `--limit-at`;
  `restore` it when the warning clears or a new month starts. Never the fridge or `other`.

## Limitations

- The projection assumes the rest of the month looks like the month so far. On 101 houses (1,119 months,
  `results/slab_backtest_summary.csv`): 99.6% of crossings warned in time, but early-month projections are rough
  (within 10% for 50% of months at day 10, 73% at day 20) and 1 in 5 warnings near the line is a false alarm.
- Without `--state-file`, a restart starts the month from zero for the houses it was tracking.
- A house's protected status needs earlier months; with none, it is assumed protected at the start.
- The bill excludes taxes and adjustments, so it is lower than a real bill.
