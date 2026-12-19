# SlabSense

An edge-based IoT system that shows which appliance pushes a household's electricity bill over Pakistan's 200-unit limit. Course project for CS-335 Internet of Things (no hardware).

Real household readings are replayed over MQTT as a simulated smart meter. An edge service splits the total power into per-appliance power (NILM), keeps running kWh totals, and a slab engine predicts the month-end units and warns before the 200-unit line is crossed. Only summaries reach the cloud (InfluxDB), where Grafana shows the dashboard.

```
Replayer -> MQTT broker -> Edge service (NILM) -> Slab engine -> InfluxDB -> Grafana
```

## Who builds what

| Member | Folder(s) | Builds |
| --- | --- | --- |
| Member 1 | `data/`, `nilm/`, `models/` | Datasets, preprocessing, NILM model, accuracy results |
| Member 2 | `replayer/`, `edge/` | Meter replay, edge service, edge-vs-cloud measurements |
| Member 3 | `slab/` | Tariff rules, month-end projection, warnings, what-if |
| Member 4 | `deploy/`, `dashboards/`, `schemas/`, `tests/e2e/` | Broker security, database, dashboard, tests, one-command demo, report assembly |

Everyone writes the report sections for their own part in `report/`.

## Quick start (first time)

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and Git.
2. Clone this repo and open a terminal in its folder.
3. Start the base services:

   ```
   docker compose up -d
   ```

4. Check they are running:
   - Grafana: http://localhost:3000 (user `admin`, password `slabsense-dev`)
   - InfluxDB: http://localhost:8086 (user `admin`, password `slabsense-dev-password`)
   - MQTT broker: `localhost:1883`
5. Stop them with `docker compose down`.

These passwords are for local development only. Member 4 replaces them with a `.env` file and TLS.

## Get the data and the model

- The real model is `models/cnn.pt`. Use it through `nilm/stream.py` (see `nilm/README.md`). It needs `torch`.
- `samples/h01_30days.csv` and `samples/h01_30days_estimated.csv` are small real samples, already in the repo.
- All 101 cleaned houses are in the Drive folder `slabsense-outputs/processed`. Download them into `data/processed/` (git ignores that folder). See `data/README.md`.

## Check that messages follow the contract

```
pip install -r requirements.txt
pytest
```

## Rules of the repo

- Read `docs/contracts.md` first. Topic names and message fields are fixed. Do not change them on your own: ask in the group chat first. If all four agree, change `docs/contracts.md` and `schemas/` in the same pull request.
- Work on your own branch (for example `member2/replayer`). Merge into `main` only when `pytest` passes.
- Commit your own work under your own name from Day 1.
- Do not commit raw datasets (they are large). Describe how to download them in `data/README.md`.

## Secure Member 4 deployment

The broker requires TLS on port 8883. Follow [deploy/README.md](deploy/README.md) for first-run setup and the real-data demonstration using the CNN, slab engine, and Grafana web dashboard. Earlier plaintext broker commands require the documented TLS credentials.
