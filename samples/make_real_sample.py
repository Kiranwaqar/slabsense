"""Makes samples/h01_30days.csv from REAL PRECON data (Member 1).

It looks at every PRECON house that has its own AC channel(s) and its own fridge channel
(from data/appliance_map.csv), cuts 30 days (1 to 30 June 2018) at 1-minute resolution,
and keeps the house whose month total is closest to 200 units (kWh), so a month-end
crossing of the 200-unit limit can be tested. Use --house to force a different house.

Output columns are the same as the synthetic placeholder:
    ts, house, aggregate_w, ac_w, fridge_w, other_w
  - ts is the house's local clock time written with a trailing Z. It is simulated time,
    so month boundaries stay at local midnight.
  - ac_w is the sum of all of the house's AC channels, fridge_w is its fridge channel
  - other_w is aggregate minus ac minus fridge, never below zero
  - the house is always labelled h01 here; the real source house is written to
    samples/h01_30days.source.txt

Run from the repo root (build the appliance map first):
    python data/build_appliance_map.py --precon <precon houses> --rewdp <rewdp folder>
    python samples/make_real_sample.py --precon <precon houses>
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "h01_30days.csv"
DAYS = 30
START = "2018-06-01"
MIN_COVERAGE = 0.99
TARGET_KWH = 200.0


def load_window(path, columns, start=START, days=DAYS):
    """Read one house, return a DataFrame (watts) with one row per minute of the window,
    or None if the window is missing too much data. Columns: the given names."""
    raw = pd.read_csv(path)
    tcol = next((c for c in raw.columns if "time" in str(c).lower() or "date" in str(c).lower()), raw.columns[0])
    times = pd.to_datetime(raw[tcol], errors="coerce")
    if times.isna().mean() > 0.01:
        times = pd.to_datetime(raw[tcol], errors="coerce", dayfirst=True)
    raw = raw.assign(_t=times).dropna(subset=["_t"]).drop_duplicates("_t").set_index("_t").sort_index()
    index = pd.date_range(start, periods=days * 24 * 60, freq="min")
    data = raw[columns].apply(pd.to_numeric, errors="coerce").reindex(index)
    coverage = data.notna().mean().min()
    if coverage < MIN_COVERAGE:
        return None
    data = data.ffill(limit=5).fillna(0.0).clip(lower=0.0) * 1000.0  # kW -> W
    return data


def build_sample(path, aggregate_col, ac_cols, fridge_cols):
    cols = [aggregate_col] + list(ac_cols) + list(fridge_cols)
    data = load_window(path, cols)
    if data is None:
        return None
    aggregate = data[aggregate_col].to_numpy()
    ac = data[list(ac_cols)].sum(axis=1).to_numpy()
    fridge = data[list(fridge_cols)].sum(axis=1).to_numpy()
    other = np.clip(aggregate - ac - fridge, 0, None)
    return pd.DataFrame(
        {
            "ts": data.index.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "house": "h01",
            "aggregate_w": aggregate.round(1),
            "ac_w": ac.round(1),
            "fridge_w": fridge.round(1),
            "other_w": other.round(1),
        }
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--precon", required=True, help="folder holding PRECON House1.csv ... House42.csv")
    parser.add_argument("--map", default=str(ROOT / "data" / "appliance_map.csv"))
    parser.add_argument("--house", help="force a house id such as h07")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)

    amap = pd.read_csv(args.map, keep_default_na=False)
    amap = amap[(amap.dataset == "precon") & (amap.ac_status == "clean") & (amap.fridge_status == "clean") & (amap.aggregate_col != "")]
    if args.house:
        amap = amap[amap.house == args.house]
    if amap.empty:
        print("no PRECON house has both a clean AC and a clean fridge channel", file=sys.stderr)
        return 1

    folder = Path(args.precon)
    candidates = []
    for _, row in amap.iterrows():
        matches = list(folder.rglob(row["file"]))
        if not matches:
            continue
        df = build_sample(matches[0], row["aggregate_col"], row["ac_cols"].split(";"), row["fridge_cols"].split(";"))
        if df is None:
            print(f"{row['house']}: skipped (too much missing data in the 30 days)")
            continue
        kwh = df["aggregate_w"].sum() / 60 / 1000
        share = df["ac_w"].sum() / max(df["aggregate_w"].sum(), 1)
        print(f"{row['house']}: month total {kwh:6.1f} kWh, AC share {share:4.2f}")
        candidates.append((abs(kwh - TARGET_KWH), row, df, kwh, share))
    if not candidates:
        print("no usable house found", file=sys.stderr)
        return 1

    _, row, df, kwh, share = min(candidates, key=lambda c: c[0])
    df.to_csv(args.out, index=False)
    note = (
        f"Real sample from PRECON {row['house']} ({row['file']}), 1 to 30 June 2018, 1-minute data.\n"
        f"Aggregate column: {row['aggregate_col']}\nAC columns: {row['ac_cols']}\nFridge columns: {row['fridge_cols']}\n"
        f"Month total {kwh:.1f} kWh, AC share {share:.2f}. Labelled h01 in the file.\n"
    )
    Path(args.out).with_suffix(".source.txt").write_text(note)
    print("\nChosen:", row["house"], f"({kwh:.1f} kWh)")
    print(f"Wrote {args.out} ({len(df)} rows) and {Path(args.out).with_suffix('.source.txt').name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
