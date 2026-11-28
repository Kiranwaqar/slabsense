# replayer/  (Member 2)

Plays recorded whole-house power back as a smart meter: one `aggregate` message per simulated minute on
`slabsense/{house}/aggregate` (format in `docs/contracts.md`).

```
docker compose up -d mosquitto
python -m replayer.replay samples/h01_30days.csv --shift-to 2026-06-01
```

| Option | What it does |
| --- | --- |
| `--speed N` | N simulated seconds per real second. Default 3600 (one day in 24 s, 30 days in 12 min). `0` = as fast as possible. |
| `--days N` | Only the first N days of each source. |
| `--start DATE` | Skip readings before DATE. |
| `--shift-to DATE` | Move all timestamps so the replay starts on DATE, keeping the time of day. The sample `h01_30days.csv` is June **2018**; use `--shift-to 2026-06-01` to match the 2026 tariff. |
| `--qos 0/1` | MQTT QoS (default 1). |
| `--dry-run` | Print the messages instead of publishing (no broker needed). |
| `--host --port --username --password --ca` | Broker settings, or the `SLABSENSE_MQTT_*` environment variables (see `edge/mqttio.py`). |

## Sources and several houses

Give one or more sources. Each is either a CSV (`ts`, `aggregate_w`, optional `house`) or `FOLDER:HOUSE` for a
processed house (`data/processed:h115`, read with `data.preprocess.load_house`). Add `=hNN` to publish under another id:

```
python -m replayer.replay data/processed:h115 data/processed:h120 --days 30 --shift-to 2026-06-01
python -m replayer.replay samples/h01_30days.csv samples/h01_30days.csv=h02     # same data as two houses
python -m replayer.replay samples/h01_30days.csv --dry-run | head -3
```

All houses are merged into one stream in time order (ties broken by house id).

## Rules it follows

- **Repeatable:** no randomness, and `ts` always comes from the data. The same input and options give the same messages in the same order (`tests/test_replayer.py`).
- **The computer's clock is used only for pacing.** The replayer also attaches its send time as an MQTT v5 user property `sent_ns`, so the edge service can measure latency. The JSON payload is exactly as in the contract.
- **Missing minutes are not sent,** the way a real meter drops a reading. The edge service fills the gap for the model.
- Negative readings become 0, and duplicate timestamps keep the first reading.

## Speed and the real model

The CNN needs about 5 ms per minute of input on a laptop CPU, so one edge service handles roughly 150 to 200 readings
per second. The default speed (3600, so 60 readings per second per house) leaves room for about 3 houses. Faster replays
still work, because the edge queues readings and loses none, but readings wait in the queue, which shows up in
`latency_ms`.
