"""Builds the appliance map (Member 1): which houses have which appliance channels.

It reads ONLY the header line of every house CSV in the PRECON and REWDP folders, so it
runs in seconds. For every house it decides, for each appliance:
  clean = the house has its own channel for it (for example "Refrigerator_kW")
  mixed = the appliance only appears inside a combined channel (for example
          "Fridge + Water Pump (kW)"), so its power cannot be separated: do not use it
  none  = no channel for it

House ids follow the schema pattern: PRECON house N -> h<N, 2 digits> (h01 to h42),
REWDP house N -> h<100+N> (h101 to h159).

REWDP contains each Peshawar house twice (House21.csv and peshawar_House21.csv).
The copy without a city prefix is skipped.

Usage (from the repo root):
    python data/build_appliance_map.py --precon <precon houses folder> --rewdp <rewdp folder>
Writes data/appliance_map.csv and prints a summary plus a suggested target list.
"""
import argparse
import re
import sys
from pathlib import Path

import pandas as pd

CATEGORIES = ["ac", "fridge", "water_pump", "washing_machine", "geyser", "iron", "ups"]
TARGET_CANDIDATES = ["ac", "fridge", "water_pump", "washing_machine"]
MIN_HOUSES_TOTAL = 8  # an appliance needs this many clean houses in total ...
MIN_HOUSES_EACH = 3  # ... and at least this many in each dataset
FILE_RE = re.compile(r"^(?:(?P<city>[A-Za-z]+)_)?House(?P<n>\d+)\.csv$", re.IGNORECASE)


def tokens(name):
    """Lower-case words of a column name. A trailing .1 or .2 (added by pandas to
    repeated column names) is dropped."""
    cleaned = re.sub(r"\.\d+$", "", str(name))
    return re.findall(r"[a-z0-9]+", cleaned.lower())


def categories(name):
    """Which appliances a column name mentions."""
    t = set(tokens(name))
    found = set()
    if "ac" in t:
        found.add("ac")
    if t & {"fridge", "refrigerator", "regrigerator"}:
        found.add("fridge")
    if t & {"wp", "pump"}:
        found.add("water_pump")
    if ("washing" in t and "machine" in t) or "wd" in t:
        found.add("washing_machine")
    if "geyser" in t:
        found.add("geyser")
    if "iron" in t:
        found.add("iron")
    if "ups" in t:
        found.add("ups")
    return found


def is_aggregate(name):
    t = tokens(name)
    return bool(t) and t[0] == "usage"


def classify_columns(columns):
    """Return (aggregate_column, {category: (status, [columns])})."""
    aggregate = next((c for c in columns if is_aggregate(c)), None)
    singles = {c: [] for c in CATEGORIES}
    mixed = {c: [] for c in CATEGORIES}
    for col in columns:
        if is_aggregate(col):
            continue
        cats = categories(col)
        combined = "+" in str(col) or len(cats) > 1
        for cat in cats:
            (mixed if combined else singles)[cat].append(col)
    result = {}
    for cat in CATEGORIES:
        if mixed[cat]:
            result[cat] = ("mixed", mixed[cat] + singles[cat])
        elif singles[cat]:
            result[cat] = ("clean", singles[cat])
        else:
            result[cat] = ("none", [])
    return aggregate, result


def house_files(folder, dataset):
    """Return [(house_id, path), ...] for each house CSV, skipping the REWDP duplicates."""
    matches = []
    for path in sorted(Path(folder).rglob("*.csv")):
        m = FILE_RE.match(path.name)
        if m:
            matches.append((path, int(m.group("n")), m.group("city") is not None))
    prefixed_numbers = {n for _, n, prefixed in matches if prefixed}
    found = {}
    for path, n, prefixed in matches:
        if dataset == "rewdp" and not prefixed and n in prefixed_numbers:
            continue  # duplicate copy of a house that also exists as <city>_HouseN.csv
        house_id = f"h{n:02d}" if dataset == "precon" else f"h{100 + n}"
        found.setdefault(house_id, path)
    return sorted(found.items())


def build_map(precon=None, rewdp=None):
    rows = []
    for dataset, folder in (("precon", precon), ("rewdp", rewdp)):
        if not folder:
            continue
        for house_id, path in house_files(folder, dataset):
            columns = [str(c) for c in pd.read_csv(path, nrows=0).columns]
            aggregate, result = classify_columns(columns)
            row = {"dataset": dataset, "house": house_id, "file": path.name, "aggregate_col": aggregate or ""}
            for cat in CATEGORIES:
                status, cols = result[cat]
                row[f"{cat}_status"] = status
                row[f"{cat}_cols"] = ";".join(cols)
            rows.append(row)
    return pd.DataFrame(rows)


def summarize(df):
    """Return (summary table, suggested target list)."""
    lines = []
    suggested = []
    for cat in CATEGORIES:
        clean = df[df[f"{cat}_status"] == "clean"]
        n_precon = int((clean["dataset"] == "precon").sum())
        n_rewdp = int((clean["dataset"] == "rewdp").sum())
        n_mixed = int((df[f"{cat}_status"] == "mixed").sum())
        total = n_precon + n_rewdp
        ok = cat in TARGET_CANDIDATES and total >= MIN_HOUSES_TOTAL and min(n_precon, n_rewdp) >= MIN_HOUSES_EACH
        if ok:
            suggested.append(cat)
        lines.append((cat, n_precon, n_rewdp, total, n_mixed, "yes" if ok else ""))
    return lines, suggested


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--precon", help="folder holding PRECON House1.csv ... House42.csv")
    parser.add_argument("--rewdp", help="folder holding the REWDP house CSVs")
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "appliance_map.csv"))
    args = parser.parse_args(argv)
    if not args.precon and not args.rewdp:
        print("give at least one of --precon / --rewdp", file=sys.stderr)
        return 1
    for folder in (args.precon, args.rewdp):
        if folder and not Path(folder).exists():
            print(f"folder not found: {folder}", file=sys.stderr)
            return 1

    df = build_map(args.precon, args.rewdp)
    if df.empty:
        print("no House*.csv files found", file=sys.stderr)
        return 1
    df.to_csv(args.out, index=False)

    print(f"\nHouses found: PRECON {int((df.dataset == 'precon').sum())}, REWDP {int((df.dataset == 'rewdp').sum())}")
    print(f"Houses without a whole-house 'Usage' channel: {int((df.aggregate_col == '').sum())}")
    print("\n### Houses with a clean channel per appliance\n")
    print("| Appliance | PRECON | REWDP | Total | Houses where it is mixed into a combined channel | Meets the rule |")
    print("| --- | --- | --- | --- | --- | --- |")
    lines, suggested = summarize(df)
    for cat, a, b, total, mixed, ok in lines:
        print(f"| {cat} | {a} | {b} | {total} | {mixed} | {ok} |")
    print(f"\nRule: an appliance needs at least {MIN_HOUSES_TOTAL} clean houses in total and at least {MIN_HOUSES_EACH} in each dataset.")
    print("Suggested target appliances:", ", ".join(suggested) if suggested else "(none met the rule)", "+ other")
    print(f"\nPer-house table saved to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
