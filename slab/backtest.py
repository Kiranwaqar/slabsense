"""Backtest of the slab engine (Member 3): how early and how reliably does it warn, how good is the projection?

    python -m slab.backtest                                   # all houses in data/processed/ (or the sample)
    python -m slab.backtest samples/h01_30days.csv
    python -m slab.backtest data/processed --sweep            # also try other warning settings

Writes
    results/slab_backtest.csv           one row per house-month
    results/slab_backtest_summary.csv   the totals (also printed)
    results/slab_backtest_sweep.csv     with --sweep: the totals for each warning setting tried

Method: each house's real meter readings (aggregate_w) are fed to the same SlabEngine the runner uses, in
15-minute blocks (the runner publishes every 15 simulated minutes, so warnings are checked at the same moments).
Units come from the meter, as in the runner with --units auto. Only months with at least --min-coverage of
their minutes are scored, so a month with a dead meter does not count.

Per house-month (results/slab_backtest.csv):
    actual_kwh       the month's units (measured, plus missed minutes at the month's average rate)
    crossed          actual_kwh > 200
    cross_ts         when the running total went above 200
    first_warn_ts    first check with level warn or critical
    lead_days        cross_ts - first_warn_ts, when the warning came before the crossing
    missed           crossed, but no warning before the crossing
    false_alarm      warned, but the month ended at or under 200
    alerts           how many times the level changed to warn or critical (more than 2 = flickering)
    err_dayN_pct     (projection at the end of day N - actual) / actual x 100
Totals (results/slab_backtest_summary.csv):
    detection_rate     crossed months warned in time / crossed months
    false_alarm_rate   false alarms / months with a warning
    false_alarm_share  false alarms / months that did not cross
    lead_days_median, lead_days_mean
    within10_dayN      share of months whose day-N projection is within 10% of the actual (project target)
    mape_dayN          mean absolute percentage error of the day-N projection
"""
import argparse
import csv
import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from slab.api import SlabEngine
from slab.tariff import DEFAULT_TARIFF, ROOT, Tariff

RESULTS = ROOT / "results"
CHECK_DAYS = (5, 10, 15, 20)
BLOCK_MIN = 15


def load_source(spec):
    """A CSV (ts, aggregate_w, optional house), a processed house FOLDER:HOUSE, or a folder of processed houses.
    Returns a list of (house, frame indexed by UTC ts with column aggregate_w)."""
    path = Path(spec)
    if path.is_dir():
        files = sorted(list(path.glob("*.parquet")) + list(path.glob("*.csv.gz")))
        houses = sorted({f.name.split(".")[0] for f in files})
        return [h for name in houses for h in load_source(f"{path}:{name}")]
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(path)
        house = str(frame["house"].iloc[0]) if "house" in frame else path.stem
        frame = frame.assign(ts=pd.to_datetime(frame["ts"], utc=True)).set_index("ts")
        return [(house, frame[["aggregate_w"]])]
    folder, sep, house = spec.rpartition(":")
    if not sep:
        raise ValueError(f"{spec}: not a CSV, a folder or FOLDER:HOUSE")
    from data.preprocess import load_house

    frame = load_house(folder, house)[["aggregate_w"]]
    frame.index = pd.to_datetime(frame.index, utc=True)
    return [(house, frame)]


def blocks(frame):
    """15-minute blocks: kWh, minutes with a reading, peak watts. Missing minutes add nothing."""
    watts = frame["aggregate_w"].astype(float).clip(lower=0)
    watts = watts[~watts.index.duplicated()].sort_index()
    grouped = watts.resample(f"{BLOCK_MIN}min")
    out = pd.DataFrame({"kwh": grouped.sum(min_count=1) / 60 / 1000, "minutes": grouped.count(),
                        "peak_w": grouped.max()})
    return out[out["minutes"] > 0]


def month_coverage(frame):
    watts = frame["aggregate_w"]
    counts = watts.notna().groupby(watts.index.strftime("%Y-%m")).sum()
    out = {}
    for month, count in counts.items():
        start = pd.Timestamp(month + "-01", tz="UTC")
        out[month] = count / (start.days_in_month * 1440)
    return out


def backtest_house(house, frame, tariff, min_coverage=0.9):
    """Rows (dicts) for each scored month of one house."""
    coverage = month_coverage(frame)
    engine = SlabEngine(tariff, interval_min=BLOCK_MIN)
    limit = tariff.limit
    rows, month, state = [], None, None

    def finish():
        if state is None or coverage.get(month, 0) < min_coverage:
            return
        actual = engine._projected()
        crossed = actual > limit
        cross_ts = state["cross_ts"] or (state["last_end"] if crossed else None)
        warn_ts = state["first_warn"]
        warned_in_time = warn_ts is not None and (not crossed or warn_ts < cross_ts)
        row = {
            "house": house, "month": month, "coverage": round(coverage[month], 4),
            "actual_kwh": round(actual, 2), "crossed": crossed,
            "cross_ts": cross_ts.isoformat() if cross_ts is not None else "",
            "first_warn_ts": warn_ts.isoformat() if warn_ts is not None else "",
            "first_critical_ts": state["first_critical"].isoformat() if state["first_critical"] is not None else "",
            "lead_days": round((cross_ts - warn_ts).total_seconds() / 86400, 2) if crossed and warned_in_time else "",
            "missed": crossed and not warned_in_time,
            "false_alarm": (not crossed) and warn_ts is not None,
            "alerts": state["alerts"],
            "est_bill_pkr": round(tariff.bill(actual, engine.protected_at_start and actual <= limit,
                                              engine.peak_w / 1000), 0),
        }
        for day in CHECK_DAYS:
            projected = state["day_projection"].get(day)
            row[f"err_day{day}_pct"] = round((projected - actual) / actual * 100, 2) if projected and actual else ""
        rows.append(row)

    for start, block in blocks(frame).iterrows():
        key = start.strftime("%Y-%m")
        if key != month:
            finish()
            month = key
            state = {"cross_ts": None, "first_warn": None, "first_critical": None, "alerts": 0, "level": None,
                     "day_projection": {}, "last_end": None}
        end = start + pd.Timedelta(minutes=BLOCK_MIN)
        p = engine.update(start.to_pydatetime(), {"other": block.kwh}, power_w=block.peak_w,
                          total_kwh=block.kwh, minutes=block.minutes)
        if p is None:
            continue
        state["last_end"] = end
        if state["cross_ts"] is None and p.mtd_kwh > limit:
            state["cross_ts"] = end
        if p.level is not None and p.level != state["level"]:
            state["alerts"] += 1
        state["level"] = p.level
        if p.level is not None and state["first_warn"] is None:
            state["first_warn"] = end
        if p.level == "critical" and state["first_critical"] is None:
            state["first_critical"] = end
        day = (end - pd.Timestamp(month + "-01", tz="UTC")).total_seconds() / 86400
        for check in CHECK_DAYS:   # the first projection at or after the end of day N
            if day >= check and check not in state["day_projection"]:
                state["day_projection"][check] = p.projected_kwh
    finish()
    return rows


def summarize(rows, setting=None):
    frame = pd.DataFrame(rows)
    out = dict(setting or {})
    out["house_months"] = len(frame)
    out["houses"] = frame["house"].nunique() if len(frame) else 0
    if not len(frame):
        return out
    crossed = frame[frame["crossed"]]
    warned = frame[frame["first_warn_ts"] != ""]
    not_crossed = frame[~frame["crossed"]]
    leads = pd.to_numeric(crossed["lead_days"], errors="coerce").dropna()
    out.update({
        "crossed_months": len(crossed),
        "detected": int((~crossed["missed"]).sum()),
        "detection_rate": round(float((~crossed["missed"]).mean()), 3) if len(crossed) else "",
        "missed": int(crossed["missed"].sum()),
        "false_alarms": int(frame["false_alarm"].sum()),
        "false_alarm_rate": round(float(frame["false_alarm"].sum() / len(warned)), 3) if len(warned) else "",
        "false_alarm_share": round(float(not_crossed["false_alarm"].mean()), 3) if len(not_crossed) else "",
        "lead_days_median": round(float(leads.median()), 2) if len(leads) else "",
        "lead_days_mean": round(float(leads.mean()), 2) if len(leads) else "",
        "alerts_per_month": round(float(frame["alerts"].mean()), 2),
    })
    for day in CHECK_DAYS:
        err = pd.to_numeric(frame[f"err_day{day}_pct"], errors="coerce").dropna()
        out[f"within10_day{day}"] = round(float((err.abs() <= 10).mean()), 3) if len(err) else ""
        out[f"mape_day{day}"] = round(float(err.abs().mean()), 2) if len(err) else ""
    return out


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0].keys()) if rows else []
    for row in rows[1:]:
        fields += [k for k in row if k not in fields]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run(sources, tariff, min_coverage=0.9, log=print):
    rows = []
    for spec in sources:
        for house, frame in load_source(spec):
            house_rows = backtest_house(house, frame, tariff, min_coverage)
            log(f"{house}: {len(house_rows)} month(s) scored")
            rows += house_rows
    return rows


def default_sources():
    processed = ROOT / "data" / "processed"
    if processed.is_dir() and any(processed.iterdir()):
        return [str(processed)]
    return [str(ROOT / "samples" / "h01_30days.csv")]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Backtest the slab engine on real meter data.")
    parser.add_argument("sources", nargs="*", help="CSV files, data/processed, or data/processed:h115 "
                                                   "(default: data/processed if downloaded, else the sample)")
    parser.add_argument("--tariff", default=str(DEFAULT_TARIFF))
    parser.add_argument("--min-coverage", type=float, default=0.9, help="score months with at least this "
                                                                        "share of minutes")
    parser.add_argument("--out", default=str(RESULTS / "slab_backtest.csv"))
    parser.add_argument("--sweep", action="store_true", help="also try other warning settings")
    args = parser.parse_args(argv)

    sources = args.sources or default_sources()
    base = Tariff.load(args.tariff)
    rows = run(sources, base, args.min_coverage)
    out = Path(args.out)
    write_csv(out, rows)
    summary = summarize(rows, {"sources": " ".join(sources)})
    write_csv(out.with_name(out.stem + "_summary.csv"), [summary])
    print(f"\nwrote {out} ({len(rows)} house-months)")
    for key, value in summary.items():
        print(f"  {key}: {value}")

    if args.sweep:
        results = []
        for min_days, critical, hysteresis in product((1, 2, 3, 5), (2, 3, 5), (0, 5, 10)):
            config = dict(base.config, warnings={"min_days": min_days, "critical_within_days": critical,
                                                 "hysteresis_kwh": hysteresis})
            rows = run(sources, Tariff(config), args.min_coverage, log=lambda s: None)
            results.append(summarize(rows, {"min_days": min_days, "critical_within_days": critical,
                                            "hysteresis_kwh": hysteresis}))
        sweep = out.with_name(out.stem + "_sweep.csv")
        write_csv(sweep, results)
        print(f"wrote {sweep} ({len(results)} settings)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
