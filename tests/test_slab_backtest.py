"""Tests for the slab backtest (Member 3). The frames here are tiny made-up test inputs, not data.

Run from the repo root with:  pytest tests/test_slab_backtest.py
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from slab.backtest import backtest_house, blocks, load_source, summarize
from slab.tariff import DEFAULT_TARIFF, Tariff

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def tariff():
    return Tariff.load(DEFAULT_TARIFF)


def steady(watts, start="2026-06-01", days=30):
    index = pd.date_range(start, periods=days * 1440, freq="min", tz="UTC")
    return pd.DataFrame({"aggregate_w": np.full(len(index), float(watts))}, index=index)


def test_blocks_add_energy_and_count_minutes():
    frame = steady(600, days=1)
    frame.iloc[:5] = np.nan
    b = blocks(frame)
    assert len(b) == 96
    assert b["minutes"].iloc[0] == 10 and b["kwh"].iloc[0] == pytest.approx(0.1)
    assert b["peak_w"].max() == 600


def test_month_over_the_line_is_detected(tariff):
    [row] = backtest_house("h01", steady(300), tariff)          # 7.2 kWh/day, 216 kWh in June
    assert row["actual_kwh"] == pytest.approx(216)
    assert row["crossed"] and not row["missed"] and not row["false_alarm"]
    assert row["first_warn_ts"].startswith("2026-06-03T00:00")  # after min_days (2)
    assert row["cross_ts"].startswith("2026-06-28")
    assert row["lead_days"] == pytest.approx(25.78, abs=0.02)  # cross 28 June 18:40, warn 3 June 00:00
    assert row["err_day10_pct"] == pytest.approx(0)
    assert row["alerts"] == 2                                   # warn, then critical


def test_month_under_the_line_gets_no_warning(tariff):
    [row] = backtest_house("h01", steady(250), tariff)          # 180 kWh
    assert not row["crossed"] and row["first_warn_ts"] == "" and not row["false_alarm"]


def test_late_month_jump_is_missed_or_late(tariff):
    frame = steady(200)                                         # 144 kWh pace ...
    frame.loc["2026-06-25":, "aggregate_w"] = 3000.0            # ... then a heavy last week
    [row] = backtest_house("h01", frame, tariff)
    assert row["crossed"]
    assert row["lead_days"] == "" or row["lead_days"] < 2


def test_early_spike_then_low_is_a_false_alarm(tariff):
    frame = steady(150)
    frame.loc[:"2026-06-04", "aggregate_w"] = 1000.0            # 4 hot days (96 kWh), then low use: 189.6 kWh
    [row] = backtest_house("h01", frame, tariff)
    assert not row["crossed"] and row["false_alarm"]


def test_months_with_too_few_minutes_are_skipped(tariff):
    frame = steady(300)
    frame.iloc[: 20 * 1440] = np.nan                            # only 10 of 30 days
    assert backtest_house("h01", frame, tariff) == []
    assert len(backtest_house("h01", frame, tariff, min_coverage=0.3)) == 1


def test_missing_minutes_are_filled_at_the_average(tariff):
    frame = steady(300)
    frame.iloc[::10] = np.nan                                   # 10% of minutes missing
    [row] = backtest_house("h01", frame, tariff)
    assert row["actual_kwh"] == pytest.approx(216, rel=1e-3)


def test_summary_rates(tariff):
    rows = (backtest_house("h01", steady(300), tariff) + backtest_house("h02", steady(250), tariff)
            + backtest_house("h03", steady(150).assign(aggregate_w=lambda f: np.where(
                f.index < pd.Timestamp("2026-06-05", tz="UTC"), 1000.0, 150.0)), tariff))
    s = summarize(rows)
    assert s["house_months"] == 3 and s["crossed_months"] == 1 and s["detection_rate"] == 1.0
    assert s["false_alarms"] == 1
    assert s["false_alarm_rate"] == 0.5                         # 1 of the 2 warned months
    assert s["false_alarm_share"] == 0.5                        # 1 of the 2 months that did not cross


def test_real_sample_house(tariff):
    [(house, frame)] = load_source(str(ROOT / "samples" / "h01_30days.csv"))
    [row] = backtest_house(house, frame, tariff)
    assert row["actual_kwh"] == pytest.approx(frame["aggregate_w"].sum() / 60000, rel=1e-3)
    assert row["crossed"] and not row["missed"] and row["lead_days"] > 10


def test_run_scores_every_setting_once_per_house(tmp_path, tariff):
    from slab.backtest import run

    csv = tmp_path / "h05.csv"
    frame = steady(300).reset_index().rename(columns={"index": "ts"})
    frame["ts"] = frame["ts"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    frame.assign(house="h05").to_csv(csv, index=False)
    late = Tariff(dict(tariff.config, warnings=dict(tariff.config["warnings"], min_days=5)))
    rows = run([str(csv)], {"base": tariff, "late": late}, log=lambda s: None)
    assert rows["base"][0]["first_warn_ts"].startswith("2026-06-03")
    assert rows["late"][0]["first_warn_ts"].startswith("2026-06-06")


def test_empty_months_are_not_scored(tariff):
    assert backtest_house("h01", steady(5), tariff) == []          # 3.6 kWh: dead meter or empty house


def test_summary_groups(tariff):
    from slab.backtest import groups

    rows = backtest_house("h01", steady(300), tariff) + backtest_house("h02", steady(1000), tariff)
    g = groups(rows)
    assert [len(v) for v in g.values()] == [2, 1]                 # 216 kWh is near the line, 720 kWh is not
