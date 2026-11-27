"""The interface between the NILM model (Member 1) and the edge service (Member 2).

Every model, fake or real, must follow `Disaggregator`:
  - `appliances`: names of the appliances it estimates, always including "other"
  - `window`: how many minutes of input it needs to produce an output
  - `predict(aggregate_w)`: takes the total power in watts (a 1-D array, one value
    per minute) and returns {appliance name: array of watts}, each the same length
    as the input.

`MockDisaggregator` is the fake model shipped on Day 1. It splits the total by
fixed shares. It is NOT a real model; it only lets the other members build and
test their parts before the real model exists.
"""
from typing import Dict, List, Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class Disaggregator(Protocol):
    appliances: List[str]
    window: int

    def predict(self, aggregate_w: np.ndarray) -> Dict[str, np.ndarray]:
        ...


class MockDisaggregator:
    """Splits the total power by fixed shares (default: 55% ac, 10% fridge, 35% other)."""

    def __init__(self, shares: Dict[str, float] = None):
        shares = dict(shares) if shares else {"ac": 0.55, "fridge": 0.10, "other": 0.35}
        if "other" not in shares:
            raise ValueError('shares must include "other"')
        if abs(sum(shares.values()) - 1.0) > 1e-9:
            raise ValueError("shares must add up to 1")
        if any(s < 0 for s in shares.values()):
            raise ValueError("shares must not be negative")
        self.shares = shares
        self.appliances = list(shares)
        self.window = 1  # needs only the current minute

    def predict(self, aggregate_w: np.ndarray) -> Dict[str, np.ndarray]:
        x = np.clip(np.asarray(aggregate_w, dtype=float), 0.0, None)
        return {name: x * share for name, share in self.shares.items()}
