"""Per-house diagnosis on the VALIDATION houses (Member 1).

For each validation house and appliance it prints the true on-fraction and energy, two trivial references
(the F1 of "always on" and the MAE of "always off"), and the F1, MAE and kWh error of the baselines and
(optionally) a trained CNN. It shows whether a model is really better than doing nothing, and which houses
drag the average down.

Usage:
    python models/diagnose_val.py --processed <processed folder> --splits data/splits.json --out <folder> [--cnn <models folder>/cnn.pt]
Writes diagnose_val.csv to --out. Test houses are never used.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.preprocess import load_house  # noqa: E402
from models.run_baselines import TRAIN_STRIDE, evaluate_model  # noqa: E402
from nilm.baselines import APPS, CombinatorialOptimisation, MeanShare  # noqa: E402
from nilm.metrics import ON_THRESHOLD_W  # noqa: E402


def truth_facts(houses, processed, avail):
    rows = []
    for house in houses:
        df = load_house(processed, house, avail.get(house))
        for app in APPS:
            col = df[f"{app}_w"].dropna()
            if len(col) == 0:
                continue
            on_fraction = float((col >= ON_THRESHOLD_W[app]).mean())
            rows.append(
                {
                    "house": house,
                    "appliance": app,
                    "days": round(len(col) / 1440.0, 1),
                    "on_fraction": round(on_fraction, 3),
                    "always_on_f1": round(2 * on_fraction / (1 + on_fraction), 3),
                    "always_off_mae_w": round(float(col.mean()), 1),
                    "kwh_true": round(float(col.sum() / 60000.0), 1),
                }
            )
    return pd.DataFrame(rows)


def ac_label_check(houses, processed, avail, big_w=1000.0):
    """For each house with an AC channel: how often is there an AC-sized load (other_w >= big_w) while the metered AC is OFF?
    A high value means the house has big loads that are not in the AC channel (an unmetered AC, a geyser, an iron ...), so the
    AC label is incomplete there and any model will raise false AC alarms."""
    rows = []
    for house in houses:
        df = load_house(processed, house, avail.get(house))
        ac, other = df["ac_w"], df["other_w"]
        ok = ac.notna() & other.notna()
        if ok.sum() == 0:
            continue
        ac_off = ok & (ac < ON_THRESHOLD_W["ac"])
        rows.append(
            {
                "house": house,
                "ac_on_fraction": round(float((ac[ok] >= ON_THRESHOLD_W["ac"]).mean()), 3),
                "other_big_when_ac_off": round(float((other[ac_off] >= big_w).mean()) if ac_off.sum() else float("nan"), 3),
                "other_mean_w": round(float(other[ok].mean()), 0),
            }
        )
    return pd.DataFrame(rows, columns=["house", "ac_on_fraction", "other_big_when_ac_off", "other_mean_w"]).sort_values("other_big_when_ac_off", ascending=False)


def dirty_ac_houses(houses, processed, avail, max_share):
    """Houses (from `houses`, with an AC channel) whose AC label is incomplete: more than max_share of the minutes with the metered AC off
    have a load of 1000 W or more outside the AC channel."""
    with_ac = [h for h in houses if "ac" in (avail.get(h) or [])]
    if not with_ac:
        return []
    check = ac_label_check(with_ac, processed, avail)
    return check[check.other_big_when_ac_off > max_share].house.tolist()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--cnn", help="path to a cnn.pt to include in the comparison")
    args = parser.parse_args(argv)

    splits = json.loads(Path(args.splits).read_text())
    avail = splits.get("available") or {}
    val_houses = splits["val"]
    train_frames = [load_house(args.processed, h, avail.get(h)).iloc[::TRAIN_STRIDE] for h in splits["train"]]
    models = {
        "mean_share": MeanShare().fit(train_frames),
        "co_baseload": CombinatorialOptimisation(baseload=True).fit(train_frames),
    }
    if args.cnn:
        from nilm.cnn import CNNDisaggregator  # needs torch

        models["cnn"] = CNNDisaggregator.load(args.cnn)

    rows = []
    for name, model in models.items():
        rows += evaluate_model(name, model, val_houses, args.processed, avail)
    scores = pd.DataFrame(rows)
    wide = scores.pivot_table(index=["house", "appliance"], columns="model", values=["f1", "mae_w", "kwh_error"])
    wide.columns = [f"{model}_{metric}" for metric, model in wide.columns]
    wide = wide.reset_index()
    table = truth_facts(val_houses, args.processed, avail).merge(wide, on=["house", "appliance"], how="left")
    table = table.sort_values(["appliance", "house"]).round(2)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "diagnose_val.csv", index=False)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    for app in ("ac", "fridge", "water_pump"):
        part = table[table.appliance == app].drop(columns="appliance")
        if len(part):
            print(f"\n=== {app} ===")
            print(part.to_string(index=False))
    check = ac_label_check(splits["train"] + val_houses, args.processed, avail)
    check["split"] = np.where(check.house.isin(val_houses), "val", "train")
    check.to_csv(out / "ac_label_check.csv", index=False)
    print("\n=== AC label check: share of minutes with a load of 1000 W or more outside the AC channel while the metered AC is off ===")
    print(check.to_string(index=False))
    print(f"\nSaved to {out / 'diagnose_val.csv'} and ac_label_check.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
