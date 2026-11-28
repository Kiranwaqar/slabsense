"""Trains the CNN on the training houses and checks it on the VALIDATION houses (Member 1).

The test houses are deliberately not touched here; they are used once, in the final evaluation (Task 7).

Usage (Colab, GPU runtime recommended):
    python models/train_cnn.py --processed <processed folder> --splits data/splits.json --out <models folder>
    python models/train_cnn.py ... --smoke        # a 1-minute trial run to check that everything works

Writes to --out: cnn.pt (weights plus settings), training_log.csv, cnn_val_metrics.csv.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json  # noqa: E402

from data.label_checks import inconsistent_channels  # noqa: E402
from data.preprocess import load_house  # noqa: E402
from models.diagnose_val import dirty_ac_houses  # noqa: E402
from models.run_baselines import evaluate_model  # noqa: E402
from nilm.baselines import APPS  # noqa: E402
from nilm.cnn import CNNDisaggregator, save_checkpoint, train  # noqa: E402
from nilm.metrics import summarize_results  # noqa: E402
from nilm.windows import WindowData  # noqa: E402


def load_frames(processed, houses, available=None):
    cols = ["aggregate_w"] + [f"{a}_w" for a in APPS]
    available = available or {}
    return {h: load_house(processed, h, available.get(h))[cols] for h in houses}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--window", type=int, default=240)
    parser.add_argument("--lookahead", type=int, default=0)
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--steps", type=int, default=300)
    parser.add_argument("--batch", type=int, default=512)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--patience", type=int, default=15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--augment", action="store_true", help="random house-size scaling and background-load offsets during training")
    parser.add_argument(
        "--ac-max-contamination",
        type=float,
        help="training houses whose AC label is incomplete (share of AC-off minutes with a 1000 W+ load outside the AC channel is above this value, "
        "for example 0.15) do not contribute to the AC loss; they still train the other appliances. Validation and test houses are never changed.",
    )
    parser.add_argument(
        "--max-inconsistent",
        type=float,
        help="training channels that exceed the whole-house meter by more than 100 W in more than this share of their on-minutes (for example 0.2) "
        "are physically impossible labels and are ignored for that house (see data/label_checks.py).",
    )
    parser.add_argument("--smoke", action="store_true", help="tiny run: 2 epochs of 20 steps on 6 training houses")
    args = parser.parse_args(argv)

    splits = json.loads(Path(args.splits).read_text())
    train_houses, val_houses = splits["train"], splits["val"]
    avail = splits.get("available") or {}
    if args.smoke:
        args.epochs, args.steps, train_houses, val_houses = 2, 20, train_houses[:6], val_houses[:2]

    train_avail = dict(avail)
    if args.ac_max_contamination is not None:
        dirty = dirty_ac_houses(train_houses, args.processed, avail, args.ac_max_contamination)
        for h in dirty:
            train_avail[h] = [a for a in avail[h] if a != "ac"]
        print(f"AC label incomplete in {len(dirty)} training houses (limit {args.ac_max_contamination}); AC loss ignores them: {dirty}")

    impossible = {}
    if args.max_inconsistent is not None:
        impossible = inconsistent_channels(train_houses, args.processed, avail, args.max_inconsistent)
        for h, apps in impossible.items():
            current = train_avail[h] if train_avail.get(h) is not None else list(APPS)
            train_avail[h] = [a for a in current if a not in apps]
        print(f"channels above the whole-house meter in {len(impossible)} training houses (limit {args.max_inconsistent}); they are ignored: {impossible}")

    print(f"loading {len(train_houses)} training and {len(val_houses)} validation houses ...")
    train_data = WindowData(load_frames(args.processed, train_houses, train_avail), APPS, args.window, args.lookahead)
    val_data = WindowData(load_frames(args.processed, val_houses, avail), APPS, args.window, args.lookahead)
    print(f"usable training houses: {len(train_data.houses)} (skipped {len(train_data.skipped)}); validation: {len(val_data.houses)}")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model, config, rows = train(
        train_data,
        val_data,
        epochs=args.epochs,
        steps=args.steps,
        batch=args.batch,
        lr=args.lr,
        patience=args.patience,
        seed=args.seed,
        augment=args.augment,
        checkpoint_path=out / "cnn.pt",  # saved after every improving epoch, so a Colab disconnect loses little
    )
    save_checkpoint(model, config, out / "cnn.pt")  # final save, now including the calibrated on/off biases
    pd.DataFrame(rows).to_csv(out / "training_log.csv", index=False)
    if args.ac_max_contamination is not None or args.max_inconsistent is not None:
        (out / "excluded_training_labels.json").write_text(
            json.dumps({"ac_contamination_limit": args.ac_max_contamination, "ac_contaminated_houses": dirty if args.ac_max_contamination is not None else [], "inconsistent_limit": args.max_inconsistent, "inconsistent_channels": impossible}, indent=2)
        )
    if args.ac_max_contamination is not None:
        (out / "ac_excluded_houses.json").write_text(json.dumps({"limit": args.ac_max_contamination, "houses": dirty}, indent=2))
    n_params = sum(p.numel() for p in model.parameters())
    print(f"\nmodel: {n_params:,} parameters, file size {(out / 'cnn.pt').stat().st_size / 1e6:.1f} MB")

    print("\nscoring the validation houses (full time series) ...")
    cnn = CNNDisaggregator.load(out / "cnn.pt")
    result_rows = evaluate_model("cnn", cnn, val_houses, args.processed, avail)
    summary = summarize_results(result_rows)
    summary.to_csv(out / "cnn_val_metrics.csv", index=False)
    print("\n| Appliance | Val houses | MAE (W) | F1 | Houses within 10% kWh |")
    print("| --- | --- | --- | --- | --- |")
    for r in summary.itertuples():
        print(f"| {r.appliance} | {r.n_houses} | {r.mae_w_mean:.1f} | {r.f1_mean:.2f} | {r.share_within_10pct:.0%} |")
    print(f"\nSaved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
