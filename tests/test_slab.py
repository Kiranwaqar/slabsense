"""Tests for the slab engine (Member 3): tariff rules, projection, warnings, messages.

Run from the repo root with:  pytest tests/test_slab.py
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from slab.api import SlabEngine, month_bounds, parse_ts
from slab.messages import errors
from slab.offline import run_frame
from slab.tariff import DEFAULT_TARIFF, Tariff

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "h01_30days.csv"     # the REAL sample house (PRECON), June 2018


@pytest.fixture(scope="module")
def tariff():
    return Tariff.load(DEFAULT_TARIFF)


def feed(engine, start, minutes, watts, step=1):
    """Send `minutes` readings of constant `watts` ({appliance: W}) every `step` minutes from `start`."""
    moment = parse_ts(start)
    last = None
    for i in range(0, minutes, step):
        ts = (moment + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out = engine.update(ts, {k: w / 60 / 1000 for k, w in watts.items()})
        last = out or last
    return last


# ----- tariff -----
def test_tariff_numbers_from_the_sro(tariff):
    assert [s.rate for s in tariff.protected] == [10.54, 13.01]
    assert [s.rate for s in tariff.non_protected[:3]] == [22.44, 28.91, 33.10]
    assert [s.fixed_per_kw for s in tariff.protected] == [200, 300]
    assert [s.fixed_per_kw for s in tariff.non_protected[:3]] == [275, 300, 350]


def test_protected_bill_uses_previous_slab(tariff):
    # 100 x 10.54 + 50 x 13.01, plus 300 Rs/kW x 2 kW
    assert tariff.bill(150, protected=True, load_kw=2) == pytest.approx(1054 + 650.5 + 600)
    assert tariff.bill(80, protected=True, load_kw=1) == pytest.approx(80 * 10.54 + 200)


def test_non_protected_bill_has_no_slab_benefit(tariff):
    assert tariff.bill(150, protected=False, load_kw=2) == pytest.approx(150 * 28.91 + 300 * 2)
    assert tariff.bill(250, protected=False, load_kw=1) == pytest.approx(250 * 33.10 + 350)


def test_crossing_200_is_a_cliff(tariff):
    at_200 = tariff.bill(200, protected=True, load_kw=1)
    at_201 = tariff.bill(201, protected=True, load_kw=1)   # above the limit: billed non-protected
    assert at_200 == pytest.approx(100 * 10.54 + 100 * 13.01 + 300)
    assert at_201 == pytest.approx(201 * 33.10 + 350)
    assert at_201 > 2.5 * at_200


def test_six_month_memory(tariff):
    assert tariff.is_protected([])
    assert not tariff.is_protected([250])
    assert not tariff.is_protected([250, 150, 150, 150, 150, 150])
    assert tariff.is_protected([250, 150, 150, 150, 150, 150, 150])   # the 250 month is now 7 months ago


def test_single_month_mode(tariff):
    config = dict(tariff.config, rule_mode="single_month")
    assert Tariff(config).is_protected([250, 300])


def test_null_rate_is_refused(tariff):
    config = dict(tariff.config)
    config["non_protected"] = [dict(r) for r in tariff.config["non_protected"]]
    config["non_protected"][-1]["rate_pkr_per_unit"] = None
    with pytest.raises(ValueError):
        Tariff(config)


def test_sanctioned_load_overrides_peak(tariff):
    t = Tariff(dict(tariff.config, sanctioned_load_kw=3))
    assert t.fixed_charge(150, protected=True, load_kw=1) == pytest.approx(900)


# ----- projection -----
def test_month_bounds():
    start, end = month_bounds(datetime(2026, 12, 15, tzinfo=timezone.utc))
    assert (start.month, end.year, end.month) == (12, 2027, 1)


def test_steady_use_under_the_line():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 150, "other": 100})   # 6 kWh/day
    assert p.mtd_kwh == pytest.approx(18.0)
    assert p.projected_kwh == pytest.approx(180.0)
    assert p.margin_kwh == pytest.approx(20.0)
    assert p.cross_date is None and p.level is None and p.protected


def test_steady_use_over_the_line():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 200, "other": 100})   # 7.2 kWh/day
    assert p.projected_kwh == pytest.approx(216.0)
    assert p.margin_kwh == pytest.approx(-16.0)
    assert p.cross_date == "2026-06-28"         # 200 / 7.2 = 27.8 days -> during the 28th
    assert p.level == "warn" and not p.protected


def test_missing_minutes_count_at_the_average_rate():
    full = feed(SlabEngine(), "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 200, "other": 100})
    gappy = feed(SlabEngine(), "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 200, "other": 100}, step=3)
    assert gappy.mtd_kwh == pytest.approx(full.mtd_kwh / 3)
    assert gappy.projected_kwh == pytest.approx(full.projected_kwh)


def test_top_appliance_excludes_other():
    p = feed(SlabEngine(), "2026-06-01T00:00:00Z", 60, {"ac": 100, "fridge": 50, "other": 600})
    assert p.top_appliance == "ac"
    assert p.top_share == pytest.approx(100 / 750)


def test_old_or_repeated_ts_is_ignored():
    engine = SlabEngine()
    engine.update("2026-06-01T00:05:00Z", {"other": 0.01})
    assert engine.update("2026-06-01T00:05:00Z", {"other": 0.01}) is None
    assert engine.update("2026-06-01T00:04:00Z", {"other": 0.01}) is None
    assert engine.projection().mtd_kwh == pytest.approx(0.01)
    assert engine.ignored == 2


def test_meter_total_gives_units_appliances_give_shares():
    engine = SlabEngine()
    p = engine.update("2026-06-01T00:00:00Z", {"ac": 0.03, "other": 0.01}, power_w=1200, total_kwh=0.02)
    assert p.mtd_kwh == pytest.approx(0.02)
    assert p.top_share == pytest.approx(0.75)
    assert p.load_kw == pytest.approx(1.2)


def test_new_month_resets_and_remembers_crossing():
    engine = SlabEngine()
    feed(engine, "2026-06-01T00:00:00Z", 30 * 1440, {"ac": 200, "other": 100}, step=10)   # 216 kWh month
    p = feed(engine, "2026-07-01T00:00:00Z", 1440, {"ac": 100, "other": 100})             # 148.8 kWh pace
    assert engine.history == [pytest.approx(216.0)]
    assert p.mtd_kwh == pytest.approx(4.8)
    assert not p.protected          # six-month memory: June went above 200


# ----- warning levels -----
def test_no_warning_in_the_first_days():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 1440, {"ac": 400, "other": 100})
    assert p.projected_kwh > 200 and p.level is None


def test_mid_month_start_also_waits_for_two_days_of_data():
    engine = SlabEngine()
    p = feed(engine, "2026-06-15T00:00:00Z", 60, {"ac": 2000, "other": 100})
    assert p.projected_kwh > 200 and p.level is None          # 1 hour of data is not enough to warn
    p = feed(engine, "2026-06-15T01:00:00Z", 2 * 1440, {"ac": 2000, "other": 100})
    assert p.level in ("warn", "critical")


def test_critical_close_to_the_cross_date_and_after_crossing():
    engine = SlabEngine(interval_min=10)          # one reading per 10 minutes
    levels = {}
    moment = parse_ts("2026-06-01T00:00:00Z")
    for i in range(0, 30 * 1440, 10):
        ts = (moment + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        p = engine.update(ts, {"ac": 200 * 10 / 60 / 1000, "other": 100 * 10 / 60 / 1000})   # 7.2 kWh/day
        levels[ts[:10]] = p.level
    assert levels["2026-06-01"] is None
    assert levels["2026-06-10"] == "warn"
    assert levels["2026-06-26"] == "critical"   # cross date 28th, 2 days away
    assert levels["2026-06-30"] == "critical"   # already crossed


def test_hysteresis_keeps_warning_near_the_line():
    engine = SlabEngine()
    feed(engine, "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 180, "other": 100})        # 201.6 pace: warn
    assert engine.level == "warn"
    p = feed(engine, "2026-06-04T00:00:00Z", 1440, {"ac": 160, "other": 100})        # drops just under 200
    assert 195 < p.projected_kwh <= 200 and p.level == "warn"
    p = feed(engine, "2026-06-05T00:00:00Z", 3 * 1440, {"ac": 50, "other": 100})     # clearly under
    assert p.projected_kwh < 195 and p.level is None


# ----- messages -----
def test_messages_follow_the_schemas():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 200, "fridge": 50, "other": 100})
    assert errors("projection", p.to_message("h01")) == []
    alert = p.alert_message("h01")
    assert errors("alert", alert) == []
    assert alert["message"].startswith("At this pace you cross 200 units on the ")
    quiet = feed(SlabEngine(), "2026-06-01T00:00:00Z", 60, {"other": 100})
    assert quiet.to_message("h01")["cross_date"] is None
    assert errors("projection", quiet.to_message("h01")) == []
    assert quiet.alert_message("h01") is None


# ----- what-if and the suggested cut -----
def test_what_if_less_ac():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 10 * 1440, {"ac": 200, "other": 100})   # 216 kWh pace
    same = engine.what_if({})
    assert same["projected_kwh"] == pytest.approx(p.projected_kwh) and same["saving_pkr"] == pytest.approx(0)
    less = engine.what_if({"ac": -0.5})
    # 10 days done (72 kWh); 20 days left: AC 96 -> 48 kWh, other 48 kWh
    assert less["projected_kwh"] == pytest.approx(72 + 48 + 48)
    assert less["protected"] and less["saving_pkr"] > 0
    with pytest.raises(ValueError):
        engine.what_if({"tv": -0.5})


def test_cut_needed_brings_the_month_to_200():
    engine = SlabEngine()
    p = feed(engine, "2026-06-01T00:00:00Z", 10 * 1440, {"ac": 200, "other": 100})
    assert p.top_cut_needed == pytest.approx(16 / 96)          # 16 kWh over, 96 kWh of AC still to come
    assert engine.what_if({"ac": -p.top_cut_needed})["projected_kwh"] == pytest.approx(200)
    assert "Using the AC 20% less for the rest of the month keeps you under 200 units." in p.alert_message("h01")["message"]


def test_blocks_give_the_same_projection_as_minutes():
    by_minute = feed(SlabEngine(), "2026-06-01T00:00:00Z", 3 * 1440, {"ac": 200, "other": 100})
    engine = SlabEngine()
    moment = parse_ts("2026-06-01T00:00:00Z")
    for i in range(0, 3 * 1440, 15):
        ts = (moment + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        by_block = engine.update(ts, {"ac": 200 * 15 / 60000, "other": 100 * 15 / 60000}, minutes=15)
    assert by_block.projected_kwh == pytest.approx(by_minute.projected_kwh)
    assert by_block.cross_date == by_minute.cross_date and by_block.level == by_minute.level
    assert by_block.load_kw == pytest.approx(0.3)


# ----- sample house (real data) -----
@pytest.mark.skipif(not SAMPLE.exists(), reason="sample file missing")
def test_sample_house_month():
    frame = pd.read_csv(SAMPLE)
    _, projections = run_frame(frame, source="true", meter_total=True)
    final = projections[-1]
    assert final.mtd_kwh == pytest.approx(frame["aggregate_w"].sum() / 60 / 1000)
    assert final.projected_kwh == pytest.approx(final.mtd_kwh, rel=1e-3)   # month complete, no gaps
    assert final.crossed and final.level == "critical" and not final.protected
    assert len(projections) == 30 * 24 * 4 + 1          # every 15 minutes, plus the last reading (23:59)
    for p in projections[::97]:
        assert errors("projection", p.to_message("h01")) == []


ESTIMATED = ROOT / "samples" / "h01_30days_estimated.csv"   # the same real house plus the model's estimates


@pytest.mark.skipif(not ESTIMATED.exists(), reason="estimated sample missing")
def test_model_estimates_over_count_so_units_come_from_the_meter():
    frame = pd.read_csv(ESTIMATED)
    meter = frame["aggregate_w"].sum() / 60000
    _, from_estimates = run_frame(frame, source="est")
    _, from_meter = run_frame(frame, source="est", meter_total=True)
    over = from_estimates[-1].mtd_kwh / meter - 1
    assert 0.03 < over < 0.10                                   # the estimates add up to about 6% too much
    assert from_meter[-1].mtd_kwh == pytest.approx(meter)       # the meter total gives the true month
    assert from_meter[-1].crossed and from_meter[-1].cross_date == "2018-06-19"
