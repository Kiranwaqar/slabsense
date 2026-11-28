"""Re-chooses the on/off decision offsets of a trained CNN so that the final power has the lowest MAE on the VALIDATION windows
(Member 1). No retraining: the weights stay the same, only config["on_bias"] changes. The model must have been trained with
the on-state power head (it has config["off_w"]).

Usage:
    python models/recalibrate.py --model <models folder>/cnn.pt --processed <processed folder> --splits data/splits.json --out <new models folder>
Writes cnn.pt (with the new offsets) to --out and prints the validation table. Test houses are never used.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from models.run_baselines import evaluate_model  # noqa: E402
from models.train_cnn import load_frames  # noqa: E402
from nilm.cnn import CNNDisaggregator, Seq2PointCNN, _tensors, calibrate_on_bias_mae, save_checkpoint  # noqa: E402
from nilm.metrics import summarize_results  # noqa: E402
from nilm.windows import WindowData  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True)
    parser.add_argument("--processed", required=True)
    parser.add_argument("--splits", default="data/splits.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--val-samples", type=int, default=40000)
    args = parser.parse_args(argv)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    ckpt = torch.load(args.model, map_location=device)
    cfg = ckpt["config"]
    if not cfg.get("off_w"):
        raise SystemExit("this model has no on-state power head (no off_w); retrain with the current code first")
    apps = cfg["apps"]
    model = Seq2PointCNN(cfg["window"], len(apps)).to(device)
    model.load_state_dict(ckpt["state_dict"])

    splits = json.loads(Path(args.splits).read_text())
    avail = splits.get("available") or {}
    val_data = WindowData(load_frames(args.processed, splits["val"], avail), apps, cfg["window"], cfg["lookahead"])
    scales = np.array([cfg["out_scales"][a] for a in apps], dtype=np.float32)
    thr = np.array([cfg["on_thresholds"][a] for a in apps], dtype=np.float32)
    off_w = np.array([cfg["off_w"][a] for a in apps], dtype=np.float32)
    xv, yv, mv, _ = _tensors(*val_data.batch(np.random.default_rng(args.seed + 1), args.val_samples), cfg["in_mean"], cfg["in_std"], scales, thr, device)

    old = cfg.get("on_bias")
    cfg["on_bias"] = calibrate_on_bias_mae(model, xv, yv, mv, scales, thr, off_w)
    print("on/off offsets  before:", old, " after (lowest MAE):", cfg["on_bias"])

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    save_checkpoint(model, cfg, out / "cnn.pt")
    cnn = CNNDisaggregator.load(out / "cnn.pt")
    summary = summarize_results(evaluate_model("cnn", cnn, splits["val"], args.processed, avail))
    summary.to_csv(out / "cnn_val_metrics.csv", index=False)
    print("\n| Appliance | Val houses | MAE (W) | F1 | Houses within 10% kWh |")
    print("| --- | --- | --- | --- | --- |")
    for r in summary.itertuples():
        print(f"| {r.appliance} | {r.n_houses} | {r.mae_w_mean:.1f} | {r.f1_mean:.2f} | {r.share_within_10pct:.0%} |")
    print(f"\nSaved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
