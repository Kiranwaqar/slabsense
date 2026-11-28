"""Splits the AC test results into three groups WITHOUT scoring anything again (Member 1).

Reads nilm_test_by_house.csv (from models/evaluate_test.py) and label_consistency.csv (from data/label_checks.py) and groups the AC rows:
  impossible    the AC channel is above the whole-house meter (by more than 100 W) in more than --inconsistent-limit of its on-minutes
  contaminated  not impossible, and more than --ac-limit of the AC-off minutes have a 1000 W+ load outside the AC channel
  clean         everything else
The rules were fixed from the validation houses before the test results were seen. No model or threshold is changed here.

Usage:
    python models/regroup_ac_test.py --by-house <test_final>/nilm_test_by_house.csv --consistency <folder>/label_consistency.csv --out <test_final>
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nilm.metrics import summarize_results  # noqa: E402


def regroup(by_house, consistency, inconsistent_limit=0.2, ac_limit=0.15):
    ac = by_house[by_house.appliance == "ac"].drop(columns=["ac_exceeds_aggregate"], errors="ignore")
    ac = ac.merge(consistency[["house", "ac_exceeds_aggregate"]], on="house", how="left")
    ac["ac_label"] = np.where(ac.ac_exceeds_aggregate > inconsistent_limit, "impossible", np.where(ac.ac_contamination > ac_limit, "contaminated", "clean"))
    parts = []
    for (model, label), g in ac.groupby(["model", "ac_label"], sort=False):
        s = summarize_results(g.to_dict("records"))
        s.insert(0, "ac_label", label)
        s.insert(0, "model", model)
        parts.append(s)
    return ac, pd.concat(parts, ignore_index=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--by-house", required=True)
    parser.add_argument("--consistency", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--inconsistent-limit", type=float, default=0.2)
    parser.add_argument("--ac-limit", type=float, default=0.15)
    args = parser.parse_args(argv)

    ac, table = regroup(pd.read_csv(args.by_house), pd.read_csv(args.consistency), args.inconsistent_limit, args.ac_limit)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "nilm_test_ac_three_groups.csv", index=False)
    ac[["house", "ac_label", "ac_contamination", "ac_exceeds_aggregate"]].drop_duplicates("house").sort_values("ac_label").to_csv(out / "nilm_test_ac_house_groups.csv", index=False)
    houses = ac.drop_duplicates("house").groupby("ac_label").house.apply(list)
    for label, hs in houses.items():
        print(f"{label}: {len(hs)} houses: {', '.join(hs)}")
    print("\n| Model | AC label | Houses | MAE (W) | F1 | kWh error, median abs | Houses within 10% kWh |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for r in table.itertuples():
        print(f"| {r.model} | {r.ac_label} | {r.n_houses} | {r.mae_w_mean:.1f} | {r.f1_mean:.2f} | {r.kwh_abs_error_median:.0%} | {r.share_within_10pct:.0%} |")
    print(f"\nSaved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
