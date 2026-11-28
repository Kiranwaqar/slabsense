# nilm/  (Member 1)

Code that trains and evaluates the disaggregation model (splitting total power into appliances), and the `Disaggregator` class described in `docs/contracts.md`.

- `api.py`: the `Disaggregator` interface and `MockDisaggregator` (fixed shares). The mock is only for tests and for running without PyTorch. It is not the project's model.
- `cnn.py`: the trained model (`CNNDisaggregator`). It has the same interface as the mock.
- `stream.py`: `StreamingDisaggregator`, the wrapper the edge service (Member 2) uses to feed one minute at a time.
- `metrics.py`, `baselines.py`, `windows.py`: evaluation, the comparison methods, and the training windows.

## For Member 2: how to call the real model, one minute at a time

```python
from nilm.cnn import CNNDisaggregator
from nilm.stream import StreamingDisaggregator

model = CNNDisaggregator.load("models/cnn.pt")   # needs torch (CPU is enough)
stream = StreamingDisaggregator(model)           # one per house
watts = stream.update(p_w)                       # call once per simulated minute, in time order
# watts = {"ac": ..., "fridge": ..., "water_pump": ..., "other": ...}
```

- The model needs the last 240 minutes (`model.window`). The wrapper keeps that history for you.
- A missing minute: call `stream.update(None)`. After a long gap: `stream.reset()`.
- The first 239 minutes of a run are less accurate (`stream.is_warm` is False until the history is full).
- Without PyTorch you can use `MockDisaggregator()` from `nilm.api` in the same place. Only the line that creates `model` changes.

## For Member 3 and Member 4 (no PyTorch needed)

`samples/h01_30days_estimated.csv` is the sample house with the real model's estimates already added (`ac_est_w`, `fridge_est_w`, `water_pump_est_w`, `other_est_w`). Make another one with:

```
python models/export_estimates.py --input <csv> --model models/cnn.pt --out <csv>
```

## What the model can and cannot do (from the held-out test houses)

See `results/` and `models/README.md`. In short: it is clearly better than the simple methods for the fridge, about equal for the AC, and mixed for the water pump. Estimates of AC energy per month are often off by more than 10%, mostly because the AC channels in some houses are incomplete or wrong.
