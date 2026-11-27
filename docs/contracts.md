# Contracts: the agreed formats between the four parts

If every part follows this file, the parts fit together without anyone waiting for anyone else. Change it only by a pull request that all four members approve, and update `schemas/` in the same pull request.

## Rules for everyone

- **Time:** every `ts` is simulated time in UTC, written like `2026-06-01T14:03:00Z`. The replayer sets it. Programs must use the `ts` in the message and never the computer's clock, so a whole month can be replayed in minutes.
- **House id:** a short text like `h01`, `h02`.
- **Units:** power in watts (`W`), energy in kilowatt-hours (`kWh`).
- **Appliance names:** lowercase, for example `ac`, `fridge`. The residual (everything not identified) is always called `other`. Member 1 fixes the final appliance list after checking the datasets and tells the group.

## MQTT topics

| Topic | Published by | Read by | Rate |
| --- | --- | --- | --- |
| `slabsense/{house}/aggregate` | Replayer (Member 2) | Edge service (Member 2) | 1 per simulated minute |
| `slabsense/{house}/appliances` | Edge service (Member 2) | Slab engine (Member 3) | 1 per simulated minute |
| `slabsense/{house}/summary` | Edge service (Member 2) | Cloud writer (Member 4) | every `window_min` simulated minutes |
| `slabsense/{house}/alert` | Slab engine (Member 3) | Cloud writer (Member 4) | only when the warning level changes |
| `slabsense/{house}/command` (optional, "actuation") | Slab engine (Member 3) | Virtual smart plug (Member 2) | only when the warning level changes |

## Message formats

Exact rules are in `schemas/`; `schemas/examples/` has one valid example of each.

`aggregate`:

```json
{"ts": "2026-06-01T14:03:00Z", "house": "h01", "p_w": 1840.0}
```

`appliances`:

```json
{"ts": "2026-06-01T14:03:00Z", "house": "h01", "watts": {"ac": 1500.2, "fridge": 95.1, "other": 244.7}}
```

`summary` (energy used in the last `window_min` minutes):

```json
{"ts": "2026-06-01T14:15:00Z", "house": "h01", "window_min": 15, "kwh": {"ac": 0.31, "fridge": 0.02, "other": 0.06}}
```

`alert`:

```json
{"ts": "2026-06-14T09:00:00Z", "house": "h01", "level": "warn", "cross_date": "2026-06-24", "top_appliance": "ac", "top_share": 0.58, "message": "At this pace you cross 200 units on the 24th. The AC is 58% of your usage."}
```

`command` (optional; a software "smart plug" receives it and limits or restores one appliance, which gives the project an actuation step):

```json
{"ts": "2026-06-14T09:00:00Z", "house": "h01", "appliance": "ac", "action": "limit", "reason": "projected to cross 200 units on 24 June"}
```

## Python interfaces

```python
# nilm/api.py  (Member 1 writes it, Member 2 calls it)
class Disaggregator:
    appliances: list[str]   # e.g. ["ac", "fridge", "other"]
    window: int             # how many minutes of input it needs

    def predict(self, aggregate_w):   # numpy array of watts
        """Return {appliance: numpy array of watts}, same length as the input."""

# slab/api.py  (Member 3 writes it, called with each appliances message)
class SlabEngine:
    def __init__(self, tariff_path): ...
    def update(self, ts, kwh_by_appliance):
        """Return a Projection: month-to-date kWh, projected month-end kWh,
        cross date or None, top appliance, its share, estimated bill in rupees."""
```

## InfluxDB layout (Member 4 owns it)

| Measurement | Tags | Fields |
| --- | --- | --- |
| `appliance_energy` | house, appliance | kwh, watts_avg |
| `projection` | house | mtd_kwh, projected_kwh, margin_kwh, cross_date, est_bill_pkr |
| `alert` | house, level | top_appliance, top_share, message |
| `edge_metrics` | house, mode (`edge` or `cloud_only`) | bytes_sent, latency_ms |

## What each member ships on Day 1 (mocks)

- **Member 1:** a fake model that splits the total by fixed shares, and `samples/h01_30days.csv` (30 days of one house, one row per minute, with the true value for each appliance).
- **Member 2:** a replayer and a simple edge service that already publish all four topics using the fake model.
- **Member 3:** a filled `slab/tariff.yaml` and an engine that already returns a projection from the sample file.
- **Member 4:** the base services running from `docker compose up`, and an empty Grafana dashboard connected to InfluxDB.
