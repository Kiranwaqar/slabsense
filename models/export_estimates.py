"""Adds the model's appliance estimates to a CSV of whole-house power (Member 1), so the others can use real model output without PyTorch.

The input CSV needs an `aggregate_w` column (one row per minute, in time order). The output has the same columns plus
`<appliance>_est_w` for every appliance the model estimates (for the real model: ac, fridge, water_pump, other).

Usage (needs PyTorch, so run it in Colab):
    python models/export_estimates.py --input samples/h01_30days.csv --model models/cnn.pt --out samples/h01_30days_estimated.csv
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def add_estimates(df, model):
    """df with an aggregate_w column -> the same frame with <appliance>_est_w columns added."""
    estimates = model.predict(df["aggregate_w"].to_numpy(dtype=float))
    out = df.copy()
    for name, values in estimates.items():
        out[f"{name}_est_w"] = np.round(values, 1)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True)
    parser.add_argument("--model", required=True, help="path to a trained cnn.pt")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    from nilm.cnn import CNNDisaggregator  # needs torch

    df = pd.read_csv(args.input)
    result = add_estimates(df, CNNDisaggregator.load(args.model))
    result.to_csv(args.out, index=False)
    print(f"{len(result)} rows written to {args.out}; new columns: {[c for c in result.columns if c.endswith('_est_w')]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
