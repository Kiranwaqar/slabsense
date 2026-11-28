"""Baseline disaggregators (Member 1): the simple methods the CNN has to beat.

All follow the same interface as the real model: `appliances`, `window`, and
`predict(aggregate_w) -> {appliance: watts}`; NaN in the input gives NaN in the output.

  MeanShare              each appliance gets a fixed share of the total (the share it had in the training houses).
  CombinatorialOptimisation   the classic CO method (Hart 1992, the same idea as NILMTK's CO): every appliance has a few
                         power states learned from the training houses (off plus 1 or 2 "on" levels); each minute the
                         combination of states whose sum is closest to the total power is chosen.
                         baseload=True first subtracts the house's 5th-percentile power (the always-on load),
                         which makes CO a stronger baseline.

`other` is always the leftover: the total minus the appliances, never below zero.
"""
import itertools

import numpy as np

from nilm.metrics import ON_THRESHOLD_W

APPS = ("ac", "fridge", "water_pump")
N_ON_STATES = {"ac": 2, "fridge": 1, "water_pump": 1}
MAX_TRAIN_VALUES = 200_000


def _finish(aggregate, preds):
    """Add the 'other' leftover and keep NaN where the input was NaN."""
    total = np.zeros_like(aggregate)
    for arr in preds.values():
        total += np.nan_to_num(arr)
    out = dict(preds)
    out["other"] = np.clip(aggregate - total, 0.0, None)
    nan = np.isnan(aggregate)
    for arr in out.values():
        arr[nan] = np.nan
    return out


class MeanShare:
    window = 1

    def __init__(self):
        self.shares = {}
        self.appliances = ["other"]

    def fit(self, frames):
        num = {a: 0.0 for a in APPS}
        den = {a: 0.0 for a in APPS}
        for df in frames:
            for app in APPS:
                col = f"{app}_w"
                if col not in df:
                    continue
                ok = df[col].notna() & df["aggregate_w"].notna()
                num[app] += float(df.loc[ok, col].sum())
                den[app] += float(df.loc[ok, "aggregate_w"].sum())
        self.shares = {a: num[a] / den[a] for a in APPS if den[a] > 0}
        self.appliances = list(self.shares) + ["other"]
        return self

    def predict(self, aggregate_w):
        x = np.asarray(aggregate_w, dtype=float)
        return _finish(x, {a: np.clip(x, 0.0, None) * s for a, s in self.shares.items()})


def learn_states(values, threshold_w, n_on, iterations=50):
    """Power states of one appliance: 0 (off) plus up to n_on cluster centres of the 'on' readings."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v) & (v >= threshold_w)]
    if len(v) == 0:
        return np.array([0.0])
    if len(v) > MAX_TRAIN_VALUES:
        v = v[:: len(v) // MAX_TRAIN_VALUES + 1]
    k = max(1, min(n_on, len(np.unique(np.round(v)))))
    centres = np.quantile(v, (np.arange(k) + 0.5) / k)
    for _ in range(iterations):
        assign = np.argmin(np.abs(v[:, None] - centres[None, :]), axis=1)
        new = np.array([v[assign == j].mean() if np.any(assign == j) else centres[j] for j in range(k)])
        if np.allclose(new, centres):
            break
        centres = new
    return np.r_[0.0, np.sort(centres)]


class CombinatorialOptimisation:
    window = 1

    def __init__(self, baseload=False):
        self.baseload = baseload
        self.states = {}
        self.appliances = ["other"]

    def fit(self, frames):
        values = {a: [] for a in APPS}
        for df in frames:
            for app in APPS:
                col = f"{app}_w"
                if col in df:
                    values[app].append(df[col].dropna().to_numpy())
        self.states = {}
        for app in APPS:
            if values[app]:
                self.states[app] = learn_states(np.concatenate(values[app]), ON_THRESHOLD_W[app], N_ON_STATES[app])
        self.appliances = list(self.states) + ["other"]
        return self

    def predict(self, aggregate_w, chunk=200_000):
        x = np.asarray(aggregate_w, dtype=float)
        y = np.clip(x, 0.0, None)
        if self.baseload and np.any(~np.isnan(y)):
            y = np.clip(y - np.nanpercentile(y, 5), 0.0, None)
        names = list(self.states)
        combos = np.array(list(itertools.product(*[self.states[a] for a in names])), dtype=float).reshape(-1, len(names))
        totals = combos.sum(axis=1)
        picked = np.zeros((len(x), len(names)))
        for start in range(0, len(x), chunk):
            seg = np.nan_to_num(y[start : start + chunk])
            best = np.argmin(np.abs(seg[:, None] - totals[None, :]), axis=1)
            picked[start : start + chunk] = combos[best]
        return _finish(x, {a: picked[:, i].copy() for i, a in enumerate(names)})
