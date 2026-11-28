# edge/  (Member 2)

The edge service runs "at the home". It reads each `aggregate` reading, splits it into appliances with the NILM model,
and publishes `appliances` (every minute, for the slab engine) and `summary` (kWh every 15 minutes, for the cloud).
Message formats and topics are in `docs/contracts.md`.

| File | What it is |
| --- | --- |
| `service.py` | The edge service (MQTT). Edge or cloud-only mode, traffic and latency metrics. |
| `core.py` | The per-house logic without MQTT: model streaming, gaps, summary windows. Tested in `tests/test_edge.py`. |
| `plug.py` | Virtual smart plug (optional actuation step): obeys `command` messages from the slab engine. |
| `compare.py` | Edge vs cloud-only experiment, which writes `results/edge_vs_cloud.csv`. |
| `mqttio.py` | Shared MQTT helpers: connection settings, topics, JSON encoding, MQTT packet sizes. |

## Run the whole Member 2 chain

Use three terminals in the repo root (with `docker compose up -d mosquitto` first):

```
python -m edge.service                       # 1. edge service with the real model (needs torch)
python -m edge.plug                          # 2. optional: virtual smart plug
python -m replayer.replay samples/h01_30days.csv --shift-to 2026-06-01   # 3. the meter
```

To watch the messages: `docker compose exec mosquitto mosquitto_sub -t 'slabsense/#' -v`

Without PyTorch, use `python -m edge.service --model mock`. That is the fixed-share `MockDisaggregator`, for testing only.

## Edge service options

| Option | Default | What it does |
| --- | --- | --- |
| `--model` | `models/cnn.pt` | Model path, or `mock`. |
| `--mode` | `edge` | `edge` or `cloud_only` (see below). |
| `--window-min` | 15 | Summary window in simulated minutes. |
| `--max-gap-min` | 30 | Up to this many missing minutes are passed to the model as missing; a longer gap resets its history. |
| `--wan-delay-ms` | 0 | `cloud_only` only: emulated one-way home-to-cloud delay added before each reading is processed. |
| `--session-expiry-s` | 3600 | The broker keeps the service's subscription and queues readings this long while it is down. |
| `--client-id` | `slabsense-edge-MODE` | MQTT client id. Two running services must not share one, or they keep disconnecting each other. |
| `--exit-after-idle-s` | 0 (never) | Stop by itself once no reading has arrived for this long. For scripts and the end-to-end test. |
| `--metrics-out` | none | CSV with one row per house per summary window: `ts, house, mode, wan_delay_ms, readings, uplink_messages, bytes_sent, latency_ms, latency_ms_p95, latency_ms_max`. |

## How it handles time, gaps and restarts

- **Only the message `ts` is used,** never the computer's clock (except to measure latency).
- **Summary windows follow the clock:** 00:00 to 00:15, 00:15 to 00:30, and so on. A summary's `ts` is the end of its window, so readings stamped 14:00 to 14:14 give a summary at 14:15. A reading stands for one minute of energy (`W / 60 / 1000` kWh). A window with no readings gets no summary.
- **Missing minutes** (up to `--max-gap-min`) are given to the model as missing, so its 240-minute history stays aligned in time. They get no `appliances` message and add no energy, because the edge does not invent readings. A longer gap resets the model's history.
- **Warm-up:** for the first 239 minutes of a house (or after a reset) the model's history is not full, and its estimates are less accurate. The run report says how many readings that affected.
- **Repeated or older `ts`** (for example a QoS 1 re-delivery) is ignored.
- **Bad input** (not JSON, does not follow `schemas/aggregate.schema.json`, or topic and `house` do not match) is logged and skipped.
- **Restarts lose no readings.** The service uses an MQTT v5 persistent session, and it acknowledges each reading only after processing it. While it is down, the broker queues new readings, up to Mosquitto's `max_queued_messages`, 1000 by default. After a restart it continues where it stopped. This was tested by replaying 951 minutes while the service was off: all 951 were processed after the restart.
- **Shutting down:** at the end of a replay (`--exit-after-idle-s`), the last, partly filled window's summary is published. On Ctrl+C it is not, because after a restart that window would get a second summary with the same `ts`.
- Model outputs below 0 or NaN are published as 0, rounded to 0.1 W; kWh is rounded to 0.00001.

## Edge vs cloud-only (`results/edge_vs_cloud.csv`)

```
python -m edge.compare                        # real model, sample house, 1 day, delays 0, 50, 150 ms, 3 runs each
python -m edge.compare --model mock --days 1  # quick check
```

It runs the replayer and the service through the real broker: once in **edge** mode, and once in **cloud_only** mode
for each emulated home-to-cloud delay. Each setting is repeated (`--repeats`, default 3), with one row per run,
because a laptop has occasional stalls. Report the median over the runs.

- **edge:** the model runs at the home. Only `summary` messages cross the home-to-cloud link, and no raw minute readings leave the house.
- **cloud_only:** the same program, imagined in the cloud. Every raw reading must cross the link first, and `--wan-delay-ms` emulates that trip. It is an assumed delay, not a measured network, so the script reports several values.

| Column | Meaning |
| --- | --- |
| `bytes_sent` | MQTT PUBLISH bytes over the home-to-cloud link (header, topic and JSON; no TCP/IP or TLS overhead). |
| `bytes_per_house_day`, `bytes_vs_cloud_only` | The same, per house per day, and as a fraction of cloud-only. |
| `raw_readings_up` | Raw minute readings that leave the home (privacy). |
| `latency_ms_*` | From the replayer's send to the published `appliances` estimate, measured with the `sent_ns` property. On Docker Desktop for Windows this includes about 10 to 20 ms of local broker forwarding. |

The experiment uses house ids `h901`, `h902`, and so on, so it does not mix with a demo on `h01`. Stop other edge services
before running it.

## Virtual smart plug

`python -m edge.plug` subscribes to `slabsense/+/command`. Each plug (house and appliance) starts `normal`: `limit`
makes it `limited`, and `restore` makes it `normal` again. Every command is printed and logged to
`results/plug_log.csv` (`ts, house, appliance, action, state_before, state_after, changed, reason`). Commands that do
not follow `schemas/command.schema.json` are rejected. It is a software stand-in for a relay plug, and it does not change the
replayed power.

## For the other members

- **Member 3 (slab engine):** subscribe to `slabsense/+/appliances`. Expect one message per minute in time order, with keys `ac, fridge, water_pump, other`. Minutes the meter missed have no message, so do not assume every minute arrives. Integrate energy by the actual `ts`.
- **Member 4 (cloud writer, Docker):** `summary` arrives every 15 simulated minutes and its `ts` is the window end. The `edge_metrics` measurement in the InfluxDB layout matches the rows of `--metrics-out` (`house`, `mode`, `bytes_sent`, `latency_ms`). The contract has no MQTT topic for metrics yet, so either load the CSV or we agree a topic (a contract change). For containers: `python -m edge.service --host mosquitto --exit-after-idle-s 10` for the e2e test, with the `SLABSENSE_MQTT_*` variables for passwords and TLS.
