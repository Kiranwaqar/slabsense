# models/  (Member 1)

## Files

| File | What it is |
| --- | --- |
| `cnn.pt` | The final trained model (v6). Load it with `CNNDisaggregator.load("models/cnn.pt")` (needs `torch`). |
| `train_cnn.py` | Trains the model. |
| `run_baselines.py` | Scores the three simple comparison methods. |
| `diagnose_val.py`, `recalibrate.py` | Per-house checks on the validation houses. |
| `evaluate_test.py` | Scores the model on the 16 test houses. It refuses to run a second time (`--force` overrides). |
| `regroup_ac_test.py` | Re-groups the AC test rows into complete / incomplete / impossible labels without rescoring. |
| `export_estimates.py` | Adds the model's estimates to a sample CSV. |

## Model card

- **Task:** split whole-house power into `ac`, `fridge`, `water_pump` and `other`, one minute at a time.
- **Input:** the last 240 minutes of whole-house power (two input channels). It uses no future minutes, so it can run live.
- **Output:** estimated watts per appliance, plus an on/off decision per appliance.
- **Size:** 1,760,774 parameters, about 7 MB.
- **Trained on:** the 53 training houses (PRECON and REWDP). Validation: 7 houses, used to choose settings. Test: 16 houses that were not used for training or choices, scored once.
- **Labels left out of training:** AC labels of houses where the AC channel is incomplete or larger than the whole-house meter (see `data/README.md`).
- **Accuracy:** see `results/`. In short, it is clearly better than the simple methods for the fridge, about equal for the AC, and mixed for the water pump. The month-end energy error stays above the 10% target for AC and pump.
