"""The final evaluation on the held-out TEST houses (Member 1, Task 7). Run it once, when the model choice is final.

It scores the baselines and every CNN you name, on the test houses in data/splits.json, with nilm/metrics.py:
  per house and appliance: MAE (W), on/off F1, kWh error;  across houses: mean, spread, median, share of houses within 10 percent kWh;
  month by month: the energy error of each calendar month (months with at least 25 days of data);
  AC only, in three groups: "clean" (complete label), "contaminated" (big loads outside the AC channel: share of AC-off minutes with a
  1000 W+ load outside the AC channel above --ac-limit) and "impossible" (the AC channel is above the whole-house meter in more than
  --inconsistent-limit of its on-minutes, so no model could learn it; see data/label_checks.py). "impossible" is checked first.
F1 is not meaningful for "other" (it is almost always on), so it is shown as n/a.

To protect the test set, the script refuses to run a second time in the same --out folder unless you add --force.

Usage:
    python models/evaluate_test.py --processed <processed folder> --splits data/splits.json --out results \
        --cnn v4=<models_v4>/cnn.pt --cnn v6=<models_v6>/cnn.pt
(--cnn can be given several times, or not at all to score only the baselines. The CNN options need PyTorch.)
Writes nilm_test_by_house.csv, nilm_test_summary.csv, nilm_test_ac_clean_vs_contaminated.csv, nilm_test_monthly.csv, test_evaluation_done.json.
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.label_checks import consistency_table  # noqa: E402
from data.preprocess import load_house  # noqa: E402
from models.diagnose_val import ac_label_check  # noqa: E402
from models.run_baselines import TRAIN_STRIDE  # noqa: E402
from nilm.baselines import APPS, CombinatorialOptimisation, MeanShare  # noqa: E402
from nilm.metrics import WITHIN_TARGET, evaluate_house, month_end_units_error, summarize_results  # noqa: E402


def score_model(name, model, houses, processed, avail, contamination, exceeds=None):
    """Per-house rows and month-by-month energy errors for one model."""
    rows, monthly = [], []
    for house in houses:
        df = load_house(processed, house, avail.get(house))
        agg = df["aggregate_w"].to_numpy(dtype=float)
        pred = model.predict(agg)
        available = [a for a in APPS if df[f"{a}_w"].notna().any() and a in pred]
        pred_df = pd.DataFrame(index=df.index)
        for app in available:
            pred_df[f"{app}_w"] = pred[app]
        parts = pred_df.sum(axis=1) if available else 0.0
        pred_df["other_w"] = np.where(np.isnan(agg), np.nan, np.clip(agg - parts, 0.0, None))
        apps = available + ["other"]
        for row in evaluate_house(house, df, pred_df, appliances=apps):
            rows.append({"model": name, **row, "ac_contamination": contamination.get(house, np.nan), "ac_exceeds_aggregate": (exceeds or {}).get(house, np.nan)})
        for app in apps:
            for month, err in month_end_units_error(df[f"{app}_w"], pred_df[f"{app}_w"]).items():
                monthly.append({"model": name, "house": house, "appliance": app, "month": str(month), "kwh_error": float(err)})
    return rows, monthly


def summarize_monthly(monthly):
    if monthly.empty:
        return pd.DataFrame()
    out = []
    for (model, app), g in monthly.groupby(["model", "appliance"], sort=False):
        abs_err = g["kwh_error"].abs()
        out.append({"model": model, "appliance": app, "house_months": len(g), "month_abs_error_median": abs_err.median(), "month_share_within_10pct": float((abs_err <= WITHIN_TARGET).mean())})
    return pd.DataFrame(out)


def print_tables(summary, ac_split, monthly_summary):
    def f1_text(row):
        return "n/a" if row.appliance == "other" else f"{row.f1_mean:.2f} ± {row.f1_std:.2f}"

    print("\n### Test houses: all appliances\n")
    print("| Model | Appliance | Houses | MAE (W) mean ± std | F1 mean ± std | kWh error, median abs | Houses within 10% kWh |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for r in summary.itertuples():
        print(f"| {r.model} | {r.appliance} | {r.n_houses} | {r.mae_w_mean:.1f} ± {r.mae_w_std:.1f} | {f1_text(r)} | {r.kwh_abs_error_median:.0%} | {r.share_within_10pct:.0%} |")
    if len(ac_split):
        print("\n### AC only: houses with a complete AC label (clean) versus incomplete (contaminated)\n")
        print("| Model | AC label | Houses | MAE (W) | F1 | kWh error, median abs | Houses within 10% kWh |")
        print("| --- | --- | --- | --- | --- | --- | --- |")
        for r in ac_split.itertuples():
            print(f"| {r.model} | {r.ac_label} | {r.n_houses} | {r.mae_w_mean:.1f} | {r.f1_mean:.2f} | {r.kwh_abs_error_median:.0%} | {r.share_within_10pct:.0%} |")
    if len(monthly_summary):
        print("\n### Month-by-month energy error (months with at least 25 days of data)\n")
        print("| Model | Appliance | House-months | Median abs error | Within 10% |")
        print("| --- | --- | --- | --- | --- |")
        for r in monthly_summary.itertuples():
            print(f"| {r.model} | {r.appliance} | {r.house_months} | {r.month_abs_error_median:.0%} | {r.month_share_within_10pct:.0%} |")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", default="results")
    parser.add_argument("--cnn", action="append", default=[], metavar="NAME=PATH", help="a trained model to score (repeatable)")
    parser.add_argument("--ac-limit", type=float, default=0.15, help="contamination limit that separates clean from contaminated AC houses")
    parser.add_argument("--inconsistent-limit", type=float, default=0.2, help="AC above the whole-house meter in more than this share of its on-minutes = physically impossible label")
    parser.add_argument("--force", action="store_true", help="run again although the test set was already evaluated in this folder")
    args = parser.parse_args(argv)

    out = Path(args.out)
    marker = out / "test_evaluation_done.json"
    if marker.exists() and not args.force:
        raise SystemExit(f"The test houses were already evaluated ({marker}). Running again would make the test set part of model selection. Use --force only if you must.")

    splits = json.loads(Path(args.splits).read_text())
    avail = splits.get("available") or {}
    test_houses = splits["test"]
    train_frames = [load_house(args.processed, h, avail.get(h)).iloc[::TRAIN_STRIDE] for h in splits["train"]]
    models = {
        "mean_share": MeanShare().fit(train_frames),
        "co": CombinatorialOptimisation(baseload=False).fit(train_frames),
        "co_baseload": CombinatorialOptimisation(baseload=True).fit(train_frames),
    }
    if args.cnn:
        from nilm.cnn import CNNDisaggregator  # needs torch

        for spec in args.cnn:
            name, _, path = spec.partition("=")
            if not path:
                raise SystemExit(f"--cnn expects NAME=PATH, got {spec!r}")
            models[f"cnn_{name}"] = CNNDisaggregator.load(path)

    check = ac_label_check([h for h in test_houses if avail.get(h) is None or "ac" in avail[h]], args.processed, avail)
    contamination = dict(zip(check.house, check.other_big_when_ac_off))

    consist = consistency_table(test_houses, args.processed, avail)
    exceeds = dict(zip(consist.house, consist.ac_exceeds_aggregate))

    rows, monthly = [], []
    for name, model in models.items():
        print(f"scoring {name} on {len(test_houses)} test houses ...")
        r, m = score_model(name, model, test_houses, args.processed, avail, contamination, exceeds)
        rows += r
        monthly += m
    by_house = pd.DataFrame(rows)
    monthly = pd.DataFrame(monthly)

    summaries, ac_parts = [], []
    for name in models:
        part = by_house[by_house.model == name]
        s = summarize_results(part.to_dict("records"))
        s.insert(0, "model", name)
        summaries.append(s)
        ac = part[part.appliance == "ac"].copy()
        ac["ac_label"] = np.where(ac.ac_exceeds_aggregate > args.inconsistent_limit, "impossible", np.where(ac.ac_contamination > args.ac_limit, "contaminated", "clean"))
        for label, g in ac.groupby("ac_label"):
            s2 = summarize_results(g.to_dict("records"))
            s2.insert(0, "ac_label", label)
            s2.insert(0, "model", name)
            ac_parts.append(s2)
    summary = pd.concat(summaries, ignore_index=True)
    ac_split = pd.concat(ac_parts, ignore_index=True) if ac_parts else pd.DataFrame()
    monthly_summary = summarize_monthly(monthly)

    out.mkdir(parents=True, exist_ok=True)
    by_house.to_csv(out / "nilm_test_by_house.csv", index=False)
    summary.to_csv(out / "nilm_test_summary.csv", index=False)
    ac_split.to_csv(out / "nilm_test_ac_clean_vs_contaminated.csv", index=False)
    monthly.to_csv(out / "nilm_test_monthly.csv", index=False)
    monthly_summary.to_csv(out / "nilm_test_monthly_summary.csv", index=False)
    marker.write_text(json.dumps({"evaluated_at": datetime.datetime.now().isoformat(timespec="seconds"), "models": list(models), "test_houses": test_houses, "ac_limit": args.ac_limit, "inconsistent_limit": args.inconsistent_limit}, indent=2))
    print_tables(summary, ac_split, monthly_summary)
    print(f"\nSaved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
