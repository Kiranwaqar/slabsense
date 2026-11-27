"""Makes samples/h01_30days.csv: 30 days of ONE SYNTHETIC house at 1-minute resolution.

IMPORTANT: this is made-up data, a placeholder so Members 2, 3 and 4 can build and
test their parts tonight. It is NOT real and must never be used for evaluation or
shown in the report as real data. Member 1 replaces it with a sample cut from real
PRECON data once the dataset audit is done (keep the same columns).

Columns: ts, house, aggregate_w, ac_w, fridge_w, other_w
  - ts is simulated time in UTC, one row per minute, June 2026
  - the aggregate is the sum of the three appliances plus a little measurement noise
  - the month is built to total about 200 units, so a month-end crossing can be tested

Run from the repo root:  python samples/make_synthetic_sample.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 42
DAYS = 30
OUT = Path(__file__).resolve().parent / "h01_30days.csv"


def build():
    rng = np.random.default_rng(SEED)
    n = DAYS * 24 * 60
    ts = pd.date_range("2026-06-01", periods=n, freq="min", tz="UTC")

    ac = np.zeros(n)
    other = np.full(n, 40.0)  # standby load
    fridge = np.zeros(n)

    # Fridge: compressor on 140 W for 12 minutes, then off for 24 minutes, repeating.
    phase = int(rng.integers(0, 36))
    minute_idx = (np.arange(n) + phase) % 36
    fridge[:] = np.where(minute_idx < 12, 140.0, 3.0) + rng.normal(0, 2, n)

    for d in range(DAYS):
        base = d * 1440
        hot = 1.35 if d % 6 == 4 else 1.0  # a hotter day every sixth day

        # AC blocks: an afternoon block (70% of days) and a night block (90% of days).
        blocks = []
        if rng.random() < 0.70:
            start = 14 * 60 + int(rng.integers(0, 120))
            blocks.append((start, int(rng.integers(90, 180) * hot)))
        if rng.random() < 0.90:
            start = 23 * 60 + int(rng.integers(0, 60))
            blocks.append((start, int(rng.integers(150, 240) * hot)))
        for start, length in blocks:
            idx = np.arange(base + start, min(base + start + length, n))
            cyc = (np.arange(len(idx)) + int(rng.integers(0, 20))) % 20
            power = np.where(cyc < 11, 1500.0, 80.0) + rng.normal(0, 15, len(idx))
            ac[idx] += power

        # Other loads: evening lights and TV, a daily microwave burst, an iron every few days.
        ev = np.arange(base + 18 * 60, base + 23 * 60)
        other[ev] += 120.0 + rng.normal(0, 10, len(ev))
        mw = base + 13 * 60 + int(rng.integers(0, 60))
        other[mw : mw + 3] += 1200.0
        if d % 3 == 1:
            iron = base + 9 * 60 + int(rng.integers(0, 60))
            other[iron : iron + 20] += 1000.0

    ac = np.clip(ac, 0, None)
    fridge = np.clip(fridge, 0, None)
    other = np.clip(other, 0, None)
    aggregate = np.clip(ac + fridge + other + rng.normal(0, 2, n), 0, None)

    return pd.DataFrame(
        {
            "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "house": "h01",
            "aggregate_w": aggregate.round(1),
            "ac_w": ac.round(1),
            "fridge_w": fridge.round(1),
            "other_w": other.round(1),
        }
    )


if __name__ == "__main__":
    df = build()
    df.to_csv(OUT, index=False)
    kwh = {c: df[c].sum() / 60 / 1000 for c in ["aggregate_w", "ac_w", "fridge_w", "other_w"]}
    print(f"wrote {OUT} ({len(df)} rows)")
    for name, value in kwh.items():
        print(f"  {name}: {value:.1f} kWh over {DAYS} days")
