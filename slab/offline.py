"""Run the slab engine on a CSV without MQTT (Member 3). Used for the first version and the backtest.

    python -m slab.offline samples/h01_30days_estimated.csv                 # model estimates (as from the edge)
    python -m slab.offline samples/h01_30days_estimated.csv --source true    # the metered appliance channels
    python -m slab.offline samples/h01_30days_estimated.csv --meter-total    # units from aggregate_w
    python -m slab.offline samples/h01_30days.csv --source true --meter-total --what-if ac=-30 --at 2018-06-10

Prints one line per day (the projection at the end of each day) and the month-end result.

Sources of appliance watts:
  est   ac_est_w, fridge_est_w, water_pump_est_w, other_est_w  (what Member 2's appliances messages carry)
  true  ac_w, fridge_w, other_w                                  (the real sub-meters)
"""
import argparse
import sys

import numpy as np
import pandas as pd

from slab.api import SlabEngine
from slab.tariff import DEFAULT_TARIFF

SOURCES = {
    "est": {"ac": "ac_est_w", "fridge": "fridge_est_w", "water_pump": "water_pump_est_w", "other": "other_est_w"},
    "true": {"ac": "ac_w", "fridge": "fridge_w", "water_pump": "water_pump_w", "other": "other_w"},
}


def appliance_columns(frame, source):
    """{appliance: column} for the columns that exist in the frame."""
    return {name: col for name, col in SOURCES[source].items() if col in frame.columns}


def run_frame(frame, engine=None, source="est", meter_total=False, every_min=15, tariff=DEFAULT_TARIFF):
    """Feed every row of `frame` (columns ts, aggregate_w and the appliance columns) to a SlabEngine.

    Returns (engine, projections), with one Projection every `every_min` simulated minutes (at readings whose
    minute is a multiple of every_min, like the runner) plus the last reading. Watts become kWh as W / 60 / 1000.
    Rows with a missing value are skipped, like a minute the meter missed.
    """
    engine = engine or SlabEngine(tariff)
    columns = appliance_columns(frame, source)
    if "other" not in columns:
        raise ValueError(f"no 'other' column for source {source!r}")
    ts = frame["ts"].astype(str).to_numpy()
    watts = {name: frame[col].to_numpy(dtype=float) for name, col in columns.items()}
    aggregate = frame["aggregate_w"].to_numpy(dtype=float) if "aggregate_w" in frame else None
    minute = pd.to_datetime(frame["ts"], utc=True).dt.minute.to_numpy()

    projections = []
    last = None
    for i in range(len(frame)):
        row = {name: values[i] for name, values in watts.items()}
        if any(not np.isfinite(v) for v in row.values()):
            continue
        kwh = {name: max(0.0, w) / 60 / 1000 for name, w in row.items()}
        power = total = None
        if meter_total:
            if aggregate is None or not np.isfinite(aggregate[i]):
                continue
            power = max(0.0, aggregate[i])
            total = power / 60 / 1000
        p = engine.update(ts[i], kwh, power_w=power, total_kwh=total)
        if p is None:
            continue
        last = p
        if minute[i] % every_min == 0:
            projections.append(p)
    if last is not None and (not projections or projections[-1] is not last):
        projections.append(last)
    return engine, projections


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the slab engine on a CSV (no MQTT).")
    parser.add_argument("csv")
    parser.add_argument("--source", choices=sorted(SOURCES), default="est")
    parser.add_argument("--meter-total", action="store_true", help="take units and peak power from aggregate_w")
    parser.add_argument("--tariff", default=str(DEFAULT_TARIFF))
    parser.add_argument("--what-if", nargs="*", default=[], metavar="APPLIANCE=PERCENT",
                        help="e.g. ac=-30: the AC uses 30%% less for the rest of the month (from --at)")
    parser.add_argument("--at", default=None, help="stop at the end of this date (YYYY-MM-DD) for --what-if")
    args = parser.parse_args(argv)

    frame = pd.read_csv(args.csv)
    if args.at:
        frame = frame[frame["ts"].astype(str).str[:10] <= args.at]
    house = str(frame["house"].iloc[0]) if "house" in frame else "h01"
    engine, projections = run_frame(frame, source=args.source, meter_total=args.meter_total, tariff=args.tariff)
    print(f"{house}: source={args.source}, units from {'meter (aggregate_w)' if args.meter_total else 'appliance sum'}")
    print(f"{'end of day':<12}{'mtd kWh':>9}{'projected':>11}{'margin':>9}  {'cross date':<11}{'top':<11}"
          f"{'share':>6}{'bill PKR':>10}  level")
    by_day = {}
    for p in projections:
        by_day[p.ts[:10]] = p   # keep the last projection of each day
    for day, p in by_day.items():
        print(f"{day:<12}{p.mtd_kwh:>9.1f}{p.projected_kwh:>11.1f}{p.margin_kwh:>9.1f}  {str(p.cross_date):<11}"
              f"{p.top_appliance:<11}{p.top_share:>6.2f}{p.est_bill_pkr:>10.0f}  {p.level or '-'}")
    final = projections[-1]
    print(f"\nat {final.ts}: {final.mtd_kwh:.1f} kWh so far, {final.projected_kwh:.1f} projected, "
          f"peak load {final.load_kw:.2f} kW, "
          f"{'protected' if final.protected else 'non-protected'}, projected bill {final.est_bill_pkr:.0f} PKR (no taxes)")
    print("per appliance kWh:", {k: round(v, 1) for k, v in final.kwh_by_appliance.items()})
    if final.top_cut_needed is not None:
        print(f"to stay at 200: use the {final.top_appliance} {final.top_cut_needed:.0%} less for the rest of the month")
    if args.what_if:
        changes = {}
        for item in args.what_if:
            name, _, percent = item.partition("=")
            changes[name] = float(percent) / 100
        result = engine.what_if(changes)
        print(f"what if {changes}: {result['projected_kwh']:.1f} kWh, "
              f"{'protected' if result['protected'] else 'non-protected'}, bill {result['est_bill_pkr']:.0f} PKR, "
              f"saving {result['saving_pkr']:.0f} PKR")
    return 0


if __name__ == "__main__":
    sys.exit(main())
