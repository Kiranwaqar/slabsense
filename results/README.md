# results/

Every number and figure in the report comes from a file here, never typed by hand.

## Member 1 (NILM)

| File | What it holds |
| --- | --- |
| `baselines_val_summary.csv`, `baselines_val_by_house.csv` | Simple comparison methods on the validation houses |
| `baselines_summary.csv`, `baselines_by_house.csv` | Simple comparison methods on the test houses |
| `cnn_val_metrics.csv` | The model on the validation houses |
| `nilm_test_summary.csv` | Final scores on the 16 test houses: model against the baselines, per appliance |
| `nilm_test_by_house.csv` | The same, one row per test house |
| `nilm_test_ac_clean_vs_contaminated.csv` | AC scores for houses with complete, incomplete and impossible AC labels |
| `nilm_test_monthly.csv`, `nilm_test_monthly_summary.csv` | Energy error per house and per calendar month (the ±10% target) |
| `label_consistency.csv` | Which channels read more than the whole-house meter |
| `diagnose_val.csv`, `ac_label_check.csv` | Per-house checks on the validation houses |

## Other members (written by their code)

| File | Written by | Proposal metric |
| --- | --- | --- |
| `slab_backtest.csv` | Member 3 | Warning lead time, false alarms |
| `edge_vs_cloud.csv` | Member 2 (`python -m edge.compare`) | Data and latency saved by the edge design, one row per run (see `edge/README.md`) |
| `plug_log.csv` | Member 2 (`python -m edge.plug`) | Actuation: every limit/restore command the virtual smart plug received (written during a demo, not committed) |
