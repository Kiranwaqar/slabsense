# nilm/  (Member 1)

Code that trains and evaluates the disaggregation model (splitting total power into appliances), and the `Disaggregator` class described in `docs/contracts.md`.

- `api.py`: the `Disaggregator` interface and the fake `MockDisaggregator` (fixed shares), so the other members can work before the real model is final.
- `cnn.py`: the trained model (`CNNDisaggregator`). It has the same interface as the fake one.
- `stream.py`: `StreamingDisaggregator`, the wrapper the edge service (Member 2) uses to feed one minute at a time.
- `metrics.py`, `baselines.py`, `windows.py`: evaluation, the comparison methods, and the training windows.

## For Member 2: how to call the model, one minute at a time

```python
from nilm.api import MockDisaggregator
from nilm.stream import StreamingDisaggregator

model = MockDisaggregator()                      # today
# from nilm.cnn import CNNDisaggregator
# model = CNNDisaggregator.load("models/cnn.pt") # when the real model is ready (needs torch)

stream = StreamingDisaggregator(model)           # one per house
watts = stream.update(p_w)                       # call once per simulated minute, in time order
# watts = {"ac": ..., "fridge": ..., "water_pump": ..., "other": ...}  (the fake model has ac, fridge, other)
```

- The real model needs the last 240 minutes (`model.window`). The wrapper keeps that history for you.
- A missing minute: call `stream.update(None)`. After a long gap: `stream.reset()`.
- The first 239 minutes of a run are less accurate (`stream.is_warm` is False until the history is full).
- Do not change the rest of your code when the real model arrives: only the line that creates `model` changes.

Results go to `results/nilm_metrics.csv`. Trained model files go to `models/`.
