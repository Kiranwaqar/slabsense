"""Dataset audit helper (Member 1).

Scans a folder of downloaded data and prints two Markdown tables you can paste into
data/README.md:
  1. one row per CSV file: rows, number of columns, first timestamp, time step
  2. a coverage table: for each column name, how many files contain it
     (with --full, also how many files have real data in it, not all zeros/empty)

Usage (from the repo root):
    python data/audit_dataset.py data/raw/rewdp
    python data/audit_dataset.py data/raw/rewdp --full

The column coverage answers: "which appliances have their own recorded channel, and in
how many houses?" which is the question the dataset audit has to answer.
XLSX files (such as the REWDP metadata) are only listed; open them in Excel.
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

import pandas as pd


def find_time_column(df):
    for col in df.columns:
        low = str(col).lower()
        if "time" in low or "date" in low:
            return col
    return df.columns[0]


def scan_file(path, full=False):
    """Return a dict describing one CSV file."""
    info = {"file": str(path), "rows": None, "columns": [], "first_ts": None, "step": None, "data_columns": None}
    try:
        head = pd.read_csv(path, nrows=2000)
    except Exception as err:  # unreadable or not a CSV
        info["error"] = str(err)
        return info
    info["columns"] = [str(c) for c in head.columns]
    with open(path, "rb") as handle:
        info["rows"] = max(sum(1 for _ in handle) - 1, 0)
    tcol = find_time_column(head)
    try:
        times = pd.to_datetime(head[tcol], errors="coerce").dropna()
        if len(times):
            info["first_ts"] = str(times.iloc[0])
        if len(times) > 1:
            info["step"] = str(times.diff().dropna().median())
    except Exception:
        pass
    if full:
        data = pd.read_csv(path)
        numeric = data.select_dtypes("number")
        info["data_columns"] = [str(c) for c in numeric.columns if numeric[c].fillna(0).abs().sum() > 0]
    return info


def audit(folder, full=False):
    files = sorted(Path(folder).rglob("*.csv"))
    results = [scan_file(f, full=full) for f in files]
    coverage = Counter()
    with_data = Counter()
    for r in results:
        coverage.update(r["columns"])
        if r["data_columns"] is not None:
            with_data.update(r["data_columns"])
    return results, coverage, with_data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--full", action="store_true", help="read every file completely (slower)")
    args = parser.parse_args(argv)

    folder = Path(args.folder)
    if not folder.exists():
        print(f"folder not found: {folder}", file=sys.stderr)
        return 1
    for xlsx in sorted(folder.rglob("*.xlsx")):
        print(f"(spreadsheet, open it yourself: {xlsx})")

    results, coverage, with_data = audit(folder, full=args.full)
    if not results:
        print("no CSV files found", file=sys.stderr)
        return 1

    print("\n### Files\n")
    print("| File | Rows | Columns | First timestamp | Time step |")
    print("| --- | --- | --- | --- | --- |")
    for r in results:
        if "error" in r:
            print(f"| {Path(r['file']).name} | unreadable: {r['error'][:40]} | | | |")
        else:
            print(f"| {Path(r['file']).name} | {r['rows']} | {len(r['columns'])} | {r['first_ts']} | {r['step']} |")

    print(f"\n### Column coverage ({len(results)} files)\n")
    header = "| Column | Files containing it |" + (" Files with real data |" if args.full else "")
    print(header)
    print("| --- | --- |" + (" --- |" if args.full else ""))
    for col, count in sorted(coverage.items(), key=lambda kv: (-kv[1], kv[0])):
        extra = f" {with_data.get(col, 0)} |" if args.full else ""
        print(f"| {col} | {count} |{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
