"""Preprocessing (Member 1): turns the raw house CSVs into one clean file per house.

For every house in data/appliance_map.csv it
  1. reads the whole-house channel and the CLEAN appliance channels (ac, fridge, water_pump),
  2. parses timestamps (REWDP mixes "2023-11-01" and "2023-11-01 00:01:00", so ISO8601 parsing is used),
  3. puts the house on an exact 1-minute grid (drops duplicate minutes, adds missing minutes),
  4. fills gaps of up to 5 minutes with the last value; longer gaps stay empty (NaN),
  5. converts kW to W and sets negative values to 0,
  6. computes other_w = aggregate - the appliances this house has, never below 0.

An appliance that is not clean in a house is left empty (NaN) for that house.
Timestamps are the house's local clock time (no time zone), treated as simulated time.

Output folder gets <house>.parquet (or .csv.gz if pyarrow is missing; columns ts, aggregate_w, ac_w, fridge_w, water_pump_w, other_w)
and summary.csv (one row per house: coverage, kWh, which appliances are available, usable yes/no).

Usage:
    python data/preprocess.py --precon <precon houses> --rewdp <rewdp folder> --out <output folder>
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

APPLIANCES = ["ac", "fridge", "water_pump"]
MAX_FILL_MINUTES = 5
MIN_COVERAGE = 0.5  # a house is "usable" if at least half of its minutes have a whole-house value


def parse_times(series):
    """Parse a timestamp column, trying ISO8601 first, then mixed formats."""
    attempts = [
        dict(format="ISO8601"),
        dict(format="mixed"),
        dict(format="mixed", dayfirst=True),
    ]
    best = None
    for kwargs in attempts:
        try:
            parsed = pd.to_datetime(series, errors="coerce", **kwargs)
        except (ValueError, TypeError):
            continue
        if best is None or parsed.isna().sum() < best.isna().sum():
            best = parsed
        if parsed.isna().mean() <= 0.01:
            return parsed
    return best if best is not None else pd.to_datetime(series, errors="coerce")


def find_time_column(columns):
    for col in columns:
        low = str(col).lower()
        if "time" in low or "date" in low:
            return col
    return columns[0]


def process_house(path, aggregate_col, appliance_cols):
    """appliance_cols: {"ac": [col, ...], "fridge": [...], ...} for CLEAN appliances only.
    Returns a DataFrame indexed by minute with columns aggregate_w, ac_w, fridge_w, water_pump_w, other_w."""
    header = list(pd.read_csv(path, nrows=0).columns)
    tcol = find_time_column(header)
    wanted = [aggregate_col] + [c for cols in appliance_cols.values() for c in cols]
    raw = pd.read_csv(path, usecols=[tcol] + wanted)
    raw["_t"] = parse_times(raw[tcol])
    raw = raw.dropna(subset=["_t"]).drop_duplicates("_t").set_index("_t").sort_index()
    grid = pd.date_range(raw.index.min().floor("min"), raw.index.max().floor("min"), freq="min")
    data = raw[wanted].apply(pd.to_numeric, errors="coerce")
    data.index = data.index.floor("min")
    data = data[~data.index.duplicated()].reindex(grid)
    data = data.ffill(limit=MAX_FILL_MINUTES).clip(lower=0.0) * 1000.0  # kW -> W

    out = pd.DataFrame(index=grid)
    out["aggregate_w"] = data[aggregate_col]
    present = []
    for app in APPLIANCES:
        cols = appliance_cols.get(app, [])
        if cols:
            out[f"{app}_w"] = data[cols].sum(axis=1, min_count=len(cols))
            present.append(f"{app}_w")
        else:
            out[f"{app}_w"] = np.nan
    parts = out[present].sum(axis=1, min_count=1) if present else 0.0
    other = (out["aggregate_w"] - parts).clip(lower=0.0)
    if present:
        other = other.where(out[present].notna().all(axis=1))
    out["other_w"] = other
    out.index.name = "ts"
    return out


def save_house(df, folder, house):
    """Save one processed house. Uses parquet; falls back to .csv.gz if pyarrow is missing."""
    frame = df.reset_index().astype({c: "float32" for c in df.columns})
    try:
        frame.to_parquet(Path(folder) / f"{house}.parquet", index=False)
        return "parquet"
    except ImportError:
        frame.to_csv(Path(folder) / f"{house}.csv.gz", index=False)
        return "csv.gz"


def load_house(folder, house, available=None):
    """Load a processed house (parquet or csv.gz) as a DataFrame indexed by ts.
    available: optional list of appliances to keep (from data/splits.json); the others are set to NaN."""
    folder = Path(folder)
    parquet = folder / f"{house}.parquet"
    if parquet.exists():
        frame = pd.read_parquet(parquet)
    else:
        frame = pd.read_csv(folder / f"{house}.csv.gz", parse_dates=["ts"])
    frame = frame.set_index("ts")
    if available is not None:
        for app in APPLIANCES:
            if app not in available:
                frame[f"{app}_w"] = np.nan
    return frame


def summarize_house(house, dataset, df):
    cov = float(df["aggregate_w"].notna().mean()) if len(df) else 0.0
    kwh = float(df["aggregate_w"].fillna(0).sum() / 60 / 1000)
    row = {
        "house": house,
        "dataset": dataset,
        "rows": len(df),
        "start": str(df.index.min()),
        "end": str(df.index.max()),
        "coverage": round(cov, 4),
        "kwh_total": round(kwh, 1),
    }
    available = []
    for app in APPLIANCES:
        c = float(df[f"{app}_w"].notna().mean()) if len(df) else 0.0
        row[f"{app}_coverage"] = round(c, 4)
        if c >= MIN_COVERAGE:
            available.append(app)
    row["appliances"] = ";".join(available)
    row["usable"] = bool(cov >= MIN_COVERAGE)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--precon", help="folder with PRECON House*.csv")
    parser.add_argument("--rewdp", help="folder with REWDP house CSVs")
    parser.add_argument("--map", default=str(Path(__file__).resolve().parent / "appliance_map.csv"))
    parser.add_argument("--out", required=True, help="output folder (use the slabsense-outputs/processed folder in Drive)")
    args = parser.parse_args(argv)

    amap = pd.read_csv(args.map, keep_default_na=False)
    folders = {"precon": args.precon, "rewdp": args.rewdp}
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = []
    for _, row in amap.iterrows():
        folder = folders.get(row["dataset"])
        if not folder:
            continue
        found = list(Path(folder).rglob(row["file"]))
        if not found or not row["aggregate_col"]:
            print(f"{row['house']}: skipped (file or whole-house channel not found)")
            continue
        cols = {a: row[f"{a}_cols"].split(";") for a in APPLIANCES if row[f"{a}_status"] == "clean"}
        try:
            df = process_house(found[0], row["aggregate_col"], cols)
        except Exception as err:  # keep going; report the house
            print(f"{row['house']}: FAILED ({err})")
            continue
        fmt = save_house(df, out_dir, row["house"])
        info = summarize_house(row["house"], row["dataset"], df)
        summary.append(info)
        print(f"{row['house']}: {info['rows']} minutes, coverage {info['coverage']:.2f}, {info['kwh_total']} kWh, appliances: {info['appliances'] or '-'}")

    pd.DataFrame(summary).to_csv(out_dir / "summary.csv", index=False)
    usable = sum(1 for s in summary if s["usable"])
    if summary and fmt == "csv.gz":
        print("NOTE: pyarrow is not installed, so houses were saved as .csv.gz instead of .parquet")
    print(f"\nProcessed {len(summary)} houses, {usable} usable. Summary: {out_dir / 'summary.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
