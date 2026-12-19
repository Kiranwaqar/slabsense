# SlabSense

An edge-based IoT system that warns a Pakistani household **before** its monthly electricity use crosses the 200-unit slab, and shows which appliance is responsible. Course project for CS-335 Internet of Things. No physical hardware was used: real recorded meter data is replayed as a simulated smart meter.

```
Replayer -> MQTT broker (TLS) -> Edge service (CNN / NILM) -> Slab engine -> Cloud writer -> InfluxDB -> Grafana + web frontend
```

## What the system does

1. **Replayer** plays real 1-minute whole-house readings (PRECON / REWDP, LUMS) over MQTT, one message per simulated minute.
2. **Edge service** runs a trained CNN that splits total power into `ac`, `fridge`, `water_pump` and `other` (NILM), and sends only 15-minute energy summaries onward.
3. **Slab engine** keeps month-to-date units, projects the month-end total and bill (NEPRA tariff S.R.O. 279(I)/2026), and publishes an alert and an optional smart-plug command before 200 units is crossed.
4. **Cloud writer** validates every message against `schemas/` and stores it in InfluxDB.
5. **Grafana** (3 dashboards) and the **web frontend** show appliance energy, projection, bill and alerts.

## Results

| Area | Result | Source |
| --- | --- | --- |
| NILM model (16 unseen test homes) | Fridge F1 0.91 (simple baselines 0.64 to 0.82); AC about equal to baselines; pump mixed | `results/nilm_test_summary.csv` |
| Early warning (1,119 house-months, 101 homes) | 905 of 909 crossings warned in advance (99.6%); median 21.6 days of warning for homes ending near 200 units; 5.8% false alarms | `results/slab_backtest*.csv` |
| Forecast accuracy | Within 10% of the real month-end for 36% of months at day 5, 73% at day 20 | slab backtest |
| Edge vs cloud | 87% less data sent to the cloud; edge latency about 30 ms vs 64 to 166 ms cloud-only with network delay | `results/edge_vs_cloud.csv` |

Known limitations: simulated meter, incomplete AC labels in some homes, local-only deployment, and about 1 in 5 false alarms for homes that end the month between 150 and 300 units.

## Run the demo

Requires Docker Desktop. Run from the repository root.

```powershell
python deploy/setup.py                                   # first time only: creates .env, passwords and TLS certificates
docker compose --profile frontend --profile edge up -d --build
docker compose --profile edge logs -f slab edge          # wait until both say "listening"
# in a second terminal (use a new month for every run):
docker compose --profile edge run --rm replayer samples/h01_30days.csv --days 10 --shift-to 2026-08-01
```

- Web dashboard: http://localhost:3001
- Grafana: http://localhost:3000 (user `admin`, password `GRAFANA_PASSWORD` in `.env`), household dashboard, house `h01`, time range = the replayed month
- Stop with `docker compose --profile frontend --profile edge down` (never add `-v`, it deletes stored data)

Details and other modes (cloud-only, multi-house): [deploy/README.md](deploy/README.md).

## Repository layout

| Folder | Contents |
| --- | --- |
| `data/` | Dataset preprocessing, appliance map, train/validation/test split by house |
| `nilm/`, `models/` | CNN model, baselines, metrics, training and evaluation scripts, trained `cnn.pt` |
| `samples/` | 30-day real sample house with model estimates |
| `replayer/`, `edge/` | Simulated meter, edge service, virtual smart plug, edge-vs-cloud measurement |
| `slab/` | Tariff rules, projection and warning engine, backtest |
| `deploy/`, `dashboards/`, `frontend/` | Secure broker, cloud writer, Grafana dashboards, web frontend |
| `schemas/`, `docs/contracts.md` | Agreed MQTT topics and message formats |
| `results/` | Every number used in the report |
| `tests/` | Unit tests and the end-to-end fixture test |

## Tests

```
pip install -r requirements.txt
pytest
```

## Team

| Member | Part |
| --- | --- |
| Member 1 | Data, NILM model, accuracy results |
| Member 2 | Replayer, edge service, smart plug, edge-vs-cloud tests |
| Member 3 | Slab engine, tariff, forecasting, backtest |
| Member 4 | Secure deployment, database, dashboards, frontend, tests |

Raw datasets are not in git; the 101 processed houses are in the shared Drive folder `slabsense-outputs/processed` (see `data/README.md`).
