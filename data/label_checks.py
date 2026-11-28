"""Checks whether the appliance channels are physically possible next to the whole-house meter (Member 1).

An appliance cannot draw more power than the whole house. If a channel is far above the aggregate for a large share of its "on" minutes,
the channel is not behind the same meter (or the clocks differ), and the label cannot be learned from the aggregate by any model.

For each house and appliance: share of the appliance's on-minutes where  channel_w > aggregate_w + tol_w  (default tol 100 W).
Also the share of all minutes where the sum of the labelled channels exceeds the aggregate by more than tol_w.

Usage:
    python data/label_checks.py --processed <processed folder> --splits data/splits.json --out <folder>
Writes label_consistency.csv and prints the houses with a share above 5 percent.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.preprocess import load_house  # noqa: E402
from nilm.metrics import ON_THRESHOLD_W  # noqa: E402

APPS = ("ac", "fridge", "water_pump")
MIN_ON_MINUTES = 500  # a channel with fewer on-minutes is too thin to judge


def channel_consistency(df, tol_w=100.0):
    agg = df["aggregate_w"]
    row = {}
    for app in APPS:
        ch = df[f"{app}_w"]
        ok = ch.notna() & agg.notna() & (ch >= ON_THRESHOLD_W[app])
        row[f"{app}_on_minutes"] = int(ok.sum())
        row[f"{app}_exceeds_aggregate"] = float((ch[ok] > agg[ok] + tol_w).mean()) if ok.sum() else np.nan
    present = [f"{a}_w" for a in APPS if df[f"{a}_w"].notna().any()]
    if present:
        total = df[present].sum(axis=1, min_count=len(present))
        ok = total.notna() & agg.notna()
        row["sum_exceeds_aggregate"] = float((total[ok] > agg[ok] + tol_w).mean()) if ok.sum() else np.nan
    else:
        row["sum_exceeds_aggregate"] = np.nan
    return row


def consistency_table(houses, processed, avail, tol_w=100.0):
    rows = []
    for house in houses:
        df = load_house(processed, house, avail.get(house))
        rows.append({"house": house, **channel_consistency(df, tol_w)})
    return pd.DataFrame(rows)


def inconsistent_channels(houses, processed, avail, max_share, tol_w=100.0):
    """{house: [appliances]} whose channel exceeds the aggregate in more than max_share of its on-minutes."""
    bad = {}
    if not len(houses):
        return bad
    table = consistency_table(houses, processed, avail, tol_w)
    for r in table.itertuples(index=False):
        apps = [a for a in APPS if getattr(r, f"{a}_on_minutes") >= MIN_ON_MINUTES and getattr(r, f"{a}_exceeds_aggregate") > max_share]
        if apps:
            bad[r.house] = apps
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--tol", type=float, default=100.0)
    args = parser.parse_args(argv)

    splits = json.loads(Path(args.splits).read_text())
    avail = splits.get("available") or {}
    houses = splits["train"] + splits["val"] + splits["test"]
    table = consistency_table(houses, args.processed, avail, args.tol)
    split_of = {h: s for s in ("train", "val", "test") for h in splits[s]}
    table.insert(1, "split", table.house.map(split_of))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "label_consistency.csv", index=False)
    cols = ["house", "split", "ac_on_minutes", "ac_exceeds_aggregate", "fridge_exceeds_aggregate", "water_pump_exceeds_aggregate", "sum_exceeds_aggregate"]
    flagged = table[(table[["ac_exceeds_aggregate", "fridge_exceeds_aggregate", "water_pump_exceeds_aggregate", "sum_exceeds_aggregate"]] > 0.05).any(axis=1)]
    pd.set_option("display.width", 250)
    print(f"{len(flagged)} of {len(table)} houses have a channel (or the channel sum) above the aggregate in more than 5 percent of its minutes:\n")
    print(flagged[cols].sort_values("ac_exceeds_aggregate", ascending=False).round(3).to_string(index=False))
    for share in (0.1, 0.2, 0.5):
        n = int((table["ac_exceeds_aggregate"] > share).sum())
        print(f"AC above the aggregate in more than {share:.0%} of its on-minutes: {n} houses")
    print(f"\nSaved to {out / 'label_consistency.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
