"""One-minute-at-a-time wrapper for the edge service (Member 1 writes it, Member 2 uses it).

The edge service receives one aggregate message per minute. A model needs the last `window` minutes, so this class keeps that history
and returns the appliance power for the NEWEST minute only:

    from nilm.stream import StreamingDisaggregator
    stream = StreamingDisaggregator(model)        # model: the trained CNN, CNNDisaggregator.load("models/cnn.pt"), or MockDisaggregator for tests
    for each aggregate message:
        watts = stream.update(message["p_w"])    # {"ac": 1480.0, "fridge": 95.0, ..., "other": 210.0}

Rules:
  - Call update() once per simulated minute, in time order, one StreamingDisaggregator per house.
  - If a minute is missing, call update(None) for it (the output is NaN for that minute) so the history keeps its time alignment.
    After a long gap, call reset() instead.
  - The first `window - 1` minutes of a run are less accurate (the history is not full yet). `is_warm` tells you when it is full.
"""
from collections import deque

import numpy as np


class StreamingDisaggregator:
    def __init__(self, model):
        self.model = model
        self.appliances = list(model.appliances)
        self.window = int(model.window)
        self._history = deque(maxlen=self.window)

    def reset(self):
        self._history.clear()

    @property
    def is_warm(self):
        return len(self._history) >= self.window

    def update(self, p_w):
        """Add the newest minute (watts, or None if it is missing) and return {appliance: watts} for that minute."""
        self._history.append(float("nan") if p_w is None else float(p_w))
        history = np.array(self._history, dtype=np.float64)
        if hasattr(self.model, "predict_last"):
            return self.model.predict_last(history)
        out = self.model.predict(history)
        return {name: float(values[-1]) for name, values in out.items()}
