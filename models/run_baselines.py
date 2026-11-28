"""Runs the baselines on the held-out test houses and saves the results (Member 1).

Steps: learn from the training houses in data/splits.json, predict the TEST houses, score every
appliance with nilm/metrics.py. For each house only the appliances it really has a clean channel for are
scored; "other" is then the total minus those appliances (so it matches how the truth was built).

Usage:
    python models/run_baselines.py --processed <processed folder> --splits data/splits.json --out <results folder>
Writes baselines_by_house.csv, baselines_summary.csv and baselines_states.json to --out.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.preprocess import load_house  # noqa: E402
from nilm.baselines import APPS, CombinatorialOptimisation, MeanShare  # noqa: E402
from nilm.metrics import evaluate_house, summarize_results  # noqa: E402

TRAIN_STRIDE = 5  # use every 5th minute of the training houses (plenty for learning averages and power states)


def evaluate_model(name, model, houses, processed, available_map=None):
    rows = []
    for house in houses:
        df = load_house(processed, house, (available_map or {}).get(house))
        agg = df["aggregate_w"].to_numpy(dtype=float)
        pred = model.predict(agg)
        available = [a for a in APPS if df[f"{a}_w"].notna().any() and a in pred]
        pred_df = pd.DataFrame(index=df.index)
        for app in available:
            pred_df[f"{app}_w"] = pred[app]
        parts = pred_df.sum(axis=1) if available else 0.0
        pred_df["other_w"] = np.where(np.isnan(agg), np.nan, np.clip(agg - parts, 0.0, None))
        for row in evaluate_house(house, df, pred_df, appliances=available + ["other"]):
            rows.append({"model": name, **row})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--split", choices=["val", "test"], default="test", help="which houses to score (use val while developing; test only for the final evaluation)")
    parser.add_argument("--max-test-houses", type=int, help="only for a quick trial")
    args = parser.parse_args(argv)

    splits = json.loads(Path(args.splits).read_text())
    avail = splits.get("available") or {}
    train_frames = [load_house(args.processed, h, avail.get(h)).iloc[::TRAIN_STRIDE] for h in splits["train"]]
    test_houses = splits[args.split][: args.max_test_houses] if args.max_test_houses else splits[args.split]
    suffix = "" if args.split == "test" else f"_{args.split}"

    models = {
        "mean_share": MeanShare().fit(train_frames),
        "co": CombinatorialOptimisation(baseload=False).fit(train_frames),
        "co_baseload": CombinatorialOptimisation(baseload=True).fit(train_frames),
    }
    rows = []
    for name, model in models.items():
        print(f"scoring {name} on {len(test_houses)} {args.split} houses ...")
        rows += evaluate_model(name, model, test_houses, args.processed, avail)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    by_house = pd.DataFrame(rows)
    by_house.to_csv(out / f"baselines{suffix}_by_house.csv", index=False)
    summaries = []
    for name in models:
        s = summarize_results(by_house[by_house.model == name].to_dict("records"))
        s.insert(0, "model", name)
        summaries.append(s)
    summary = pd.concat(summaries, ignore_index=True)
    summary.to_csv(out / f"baselines{suffix}_summary.csv", index=False)
    (out / f"baselines{suffix}_states.json").write_text(
        json.dumps({"mean_share": models["mean_share"].shares, "co_states_w": {a: s.round(1).tolist() for a, s in models["co"].states.items()}}, indent=2)
    )

    print(f"\n| Model | Appliance | {args.split.capitalize()} houses | MAE (W) | F1 | Houses within 10% kWh |")
    print("| --- | --- | --- | --- | --- | --- |")
    for r in summary.itertuples():
        print(f"| {r.model} | {r.appliance} | {r.n_houses} | {r.mae_w_mean:.1f} | {r.f1_mean:.2f} | {r.share_within_10pct:.0%} |")
    print(f"\nSaved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
