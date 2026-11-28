"""Splits houses into train / validation / test (Member 1).

Whole houses go to one split only, so test houses are never seen in training.
Houses are grouped by which appliances they have (for example "ac+fridge"), and each group is
split about 70/10/20 with a fixed seed. Afterwards every appliance is checked to have at least
2 test houses; if not, a training house with that appliance is moved to test.
Houses with no usable appliance channel go to "unlabeled" (usable for replay and the edge tests,
not for training or scoring appliance models).

Usage:
    python data/make_splits.py --summary <processed folder>/summary.csv --out data/splits.json
"""
import argparse
import json
import random
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so "data" and "nilm" import when run as a script

APPLIANCES = ["ac", "fridge", "water_pump"]
SEED = 42
MIN_TEST_HOUSES = 2
MIN_TRAIN_HOUSES = 3


def split_group(houses, rng):
    houses = sorted(houses)
    rng.shuffle(houses)
    n = len(houses)
    if n == 1:
        return houses, [], []
    if n == 2:
        return houses[:1], [], houses[1:]
    n_test = max(1, round(0.2 * n))
    n_val = round(0.1 * n)
    if n >= 6:
        n_val = max(1, n_val)
    test = houses[:n_test]
    val = houses[n_test : n_test + n_val]
    train = houses[n_test + n_val :]
    return train, val, test


def compute_activity(processed, summary):
    """{(house, appliance): True/False} using nilm.metrics.channel_is_active on the processed files."""
    from data.preprocess import load_house
    from nilm.metrics import channel_is_active

    active = {}
    for r in summary[summary["usable"].astype(bool)].itertuples():
        apps = [a for a in str(r.appliances).split(";") if a]
        if apps:
            df = load_house(processed, r.house)
            for a in apps:
                active[(r.house, a)] = channel_is_active(a, df[f"{a}_w"].to_numpy())
    return active


def make_splits(summary, seed=SEED, active=None):
    """summary: DataFrame with columns house, usable, appliances (semicolon list).
    active: optional {(house, appliance): bool}; appliances marked False (dead channels) are dropped for that house."""
    rng = random.Random(seed)
    usable = summary[summary["usable"].astype(bool)].copy()
    usable["appliances"] = usable["appliances"].fillna("")
    avail = {r.house: [a for a in str(r.appliances).split(";") if a] for r in usable.itertuples()}
    dropped = {}
    if active is not None:
        for house, apps in avail.items():
            keep = [a for a in apps if active.get((house, a), True)]
            if len(keep) != len(apps):
                dropped[house] = [a for a in apps if a not in keep]
            avail[house] = keep
    unlabeled = sorted(h for h, apps in avail.items() if not apps)
    groups = {}
    for house, apps in avail.items():
        if apps:
            groups.setdefault("+".join(sorted(apps)), []).append(house)

    train, val, test = [], [], []
    for key in sorted(groups):
        a, b, c = split_group(groups[key], rng)
        train += a
        val += b
        test += c

    warnings = []
    for app in APPLIANCES:
        while sum(app in avail[h] for h in test) < MIN_TEST_HOUSES:
            movable = sorted(h for h in train if app in avail[h])
            if sum(app in avail[h] for h in train) <= MIN_TRAIN_HOUSES or not movable:
                warnings.append(f"{app}: only {sum(app in avail[h] for h in test)} test house(s) possible")
                break
            test.append(rng.choice(movable))
            train.remove(test[-1])
    counts = {
        name: {app: sum(app in avail[h] for h in houses) for app in APPLIANCES}
        for name, houses in (("train", train), ("val", val), ("test", test))
    }
    return {
        "seed": seed,
        "train": sorted(train),
        "val": sorted(val),
        "test": sorted(test),
        "unlabeled": unlabeled,
        "appliance_houses_per_split": counts,
        "available": {h: sorted(a) for h, a in sorted(avail.items())},
        "dropped_dead_channels": dropped,
        "warnings": warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "splits.json"))
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--processed", help="processed folder; if given, dead appliance channels are dropped (see nilm.metrics.channel_is_active)")
    args = parser.parse_args(argv)
    summary = pd.read_csv(args.summary, keep_default_na=False)
    active = compute_activity(args.processed, summary) if args.processed else None
    result = make_splits(summary, seed=args.seed, active=active)
    Path(args.out).write_text(json.dumps(result, indent=2))
    print(f"train {len(result['train'])}, val {len(result['val'])}, test {len(result['test'])}, unlabeled {len(result['unlabeled'])}")
    print("Houses per appliance in each split:")
    print("| Split | " + " | ".join(APPLIANCES) + " |")
    print("| --- |" + " --- |" * len(APPLIANCES))
    for name, c in result["appliance_houses_per_split"].items():
        print(f"| {name} | " + " | ".join(str(c[a]) for a in APPLIANCES) + " |")
    if result["dropped_dead_channels"]:
        print("Dead channels dropped (house: appliances):", result["dropped_dead_channels"])
    for w in result["warnings"]:
        print("WARNING:", w)
    print(f"Saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
