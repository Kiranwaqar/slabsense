"""Tests for the slab service (Member 3) without a broker: messages in -> projection, alert, command out.

Run from the repo root with:  pytest tests/test_slab_runner.py
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from slab.messages import errors
from slab.runner import SlabService

ROOT = Path(__file__).resolve().parent.parent
START = datetime(2026, 6, 1, tzinfo=timezone.utc)


def ts(minute):
    return (START + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")


def appliances(minute, watts, house="h01"):
    return f"slabsense/{house}/appliances", json.dumps({"ts": ts(minute), "house": house, "watts": watts})


def aggregate(minute, p_w, house="h01"):
    return f"slabsense/{house}/aggregate", json.dumps({"ts": ts(minute), "house": house, "p_w": p_w})


def make(**kw):
    sent = []
    service = SlabService(publish=lambda t, p: sent.append((t, json.loads(p))), log=lambda s: None, **kw)
    return service, sent


def run(service, minutes, watts, start=0, step=1, meter=None):
    for m in range(start, start + minutes, step):
        if meter is not None:
            service.handle(*aggregate(m, meter))
        service.handle(*appliances(m, watts))


def of_kind(sent, kind):
    return [msg for t, msg in sent if t.endswith("/" + kind)]


def test_projection_every_15_minutes_at_the_window_end():
    service, sent = make()
    run(service, 46, {"ac": 1000.0, "other": 200.0})      # minutes 0..45: windows 0, 15, 30 finished
    projections = of_kind(sent, "projection")
    assert [p["ts"] for p in projections] == [ts(15), ts(30), ts(45)]
    assert projections[0]["mtd_kwh"] == pytest.approx(15 * 1.2 / 60, abs=0.01)
    for p in projections:
        assert errors("projection", p) == []
    service.flush()                                         # end of replay: the open window (45..59)
    assert of_kind(sent, "projection")[-1]["ts"] == ts(60)
    service.flush()
    assert len(of_kind(sent, "projection")) == 4            # not published twice


def test_units_come_from_the_meter_when_it_is_there():
    service, sent = make()
    run(service, 16, {"ac": 1000.0, "other": 200.0}, meter=600.0)   # estimates say 1200 W, meter 600 W
    p = of_kind(sent, "projection")[0]
    assert p["mtd_kwh"] == pytest.approx(15 * 0.6 / 60, abs=0.01)
    assert p["top_appliance"] == "ac" and p["top_share"] == pytest.approx(1000 / 1200, abs=0.001)
    assert service.houses["h01"].meter_minutes == 16


def test_units_from_appliances_when_told_so():
    service, sent = make(units="appliances")
    run(service, 16, {"ac": 1000.0, "other": 200.0}, meter=600.0)
    assert of_kind(sent, "projection")[0]["mtd_kwh"] == pytest.approx(15 * 1.2 / 60, abs=0.01)


def test_alerts_only_when_the_level_changes_and_plug_commands():
    service, sent = make()
    # 400 W -> 9.6 kWh/day, 288 kWh pace: warn after 2 days, critical near the cross date (~21st)
    run(service, 30 * 1440, {"ac": 300.0, "other": 100.0}, step=5)
    alerts = of_kind(sent, "alert")
    assert [a["level"] for a in alerts] == ["warn", "critical"]
    assert alerts[0]["ts"] == ts(2 * 1440 + 15)              # first window that ends after 2 full days
    assert alerts[0]["message"].startswith("At this pace you cross 200 units on the ")
    for a in alerts:
        assert errors("alert", a) == []
    commands = of_kind(sent, "command")
    assert [(c["appliance"], c["action"]) for c in commands] == [("ac", "limit")]
    assert commands[0]["ts"] == alerts[1]["ts"]
    assert errors("command", commands[0]) == []


def test_restore_when_a_new_month_starts():
    service, sent = make()
    run(service, 30 * 1440, {"ac": 300.0, "other": 100.0}, step=30)
    run(service, 3 * 1440, {"ac": 10.0, "other": 100.0}, start=30 * 1440, step=30)   # July, low use
    commands = of_kind(sent, "command")
    assert [c["action"] for c in commands] == ["limit", "restore"]
    assert commands[1]["ts"].startswith("2026-07-01")


def test_the_fridge_is_never_limited():
    service, sent = make()
    run(service, 30 * 1440, {"fridge": 300.0, "ac": 50.0, "other": 50.0}, step=30)
    p = service.houses["h01"].last
    assert p.top_appliance == "fridge"
    assert [(c["appliance"], c["action"]) for c in of_kind(sent, "command")] == [("ac", "limit")]


def test_no_limit_when_nothing_can_be_limited():
    service, sent = make()
    run(service, 30 * 1440, {"fridge": 350.0, "other": 50.0}, step=30)
    assert of_kind(sent, "alert") and not of_kind(sent, "command")


def test_meter_readings_wait_for_a_slow_edge():
    service, sent = make()
    for m in range(3000):                                    # the replayer runs far ahead of the edge
        service.handle(*aggregate(m, 600.0))
    for m in range(3000):
        service.handle(*appliances(m, {"ac": 1000.0, "other": 200.0}))
    assert service.houses["h01"].meter_minutes == 3000
    assert service.houses["h01"].last.mtd_kwh == pytest.approx(3000 * 0.6 / 60)


def test_no_commands_option():
    service, sent = make(commands=False)
    run(service, 30 * 1440, {"ac": 300.0, "other": 100.0}, step=30)
    assert of_kind(sent, "alert") and not of_kind(sent, "command")


def test_bad_and_repeated_messages_are_skipped():
    service, sent = make()
    service.handle("slabsense/h01/appliances", b"not json")
    service.handle("slabsense/h01/appliances", json.dumps({"ts": ts(0), "house": "h01", "watts": {"ac": 5.0}}))
    service.handle("slabsense/h02/appliances", json.dumps({"ts": ts(0), "house": "h01", "watts": {"other": 5.0}}))
    assert service.rejected == 3 and not service.houses
    service.handle(*appliances(5, {"other": 600.0}))
    service.handle(*appliances(5, {"other": 600.0}))
    service.handle(*appliances(3, {"other": 600.0}))
    assert service.houses["h01"].readings == 1 and service.houses["h01"].engine.ignored == 2


def test_houses_are_separate():
    service, sent = make()
    for m in range(16):
        service.handle(*appliances(m, {"ac": 1000.0, "other": 0.0}, house="h01"))
        service.handle(*appliances(m, {"ac": 600.0, "other": 0.0}, house="h02"))
    by_house = {msg["house"]: msg["mtd_kwh"] for msg in of_kind(sent, "projection")}
    assert by_house == {"h01": pytest.approx(0.25), "h02": pytest.approx(0.15)}


def test_state_survives_a_restart(tmp_path):
    first, _ = make()
    run(first, 600, {"ac": 300.0, "other": 100.0})
    first.save(tmp_path / "state.pkl")
    second, sent = make()
    second.load(tmp_path / "state.pkl")
    run(second, 20, {"ac": 300.0, "other": 100.0}, start=600)
    first_after = of_kind(sent, "projection")[0]      # the window that was still open at the restart
    assert first_after["ts"] == ts(600) and first_after["mtd_kwh"] == pytest.approx(600 * 0.4 / 60)
    assert of_kind(sent, "projection")[1]["mtd_kwh"] == pytest.approx(615 * 0.4 / 60, abs=0.01)


def test_whole_chain_replayer_edge_slab_without_broker():
    """Real sample house -> Member 2's edge logic (mock model) -> slab service, all messages valid."""
    from edge.core import HouseEdge
    from nilm.api import MockDisaggregator

    frame = pd.read_csv(ROOT / "samples" / "h01_30days.csv", nrows=3 * 1440)
    edge = HouseEdge("h01", MockDisaggregator())
    service, sent = make()
    for row in frame.itertuples():
        service.handle(*aggregate_row(row))
        for kind, msg in edge.handle(row.ts, row.aggregate_w):
            if kind == "appliances":
                service.handle(f"slabsense/h01/{kind}", json.dumps(msg))
    service.flush()
    projections = of_kind(sent, "projection")
    assert len(projections) == 3 * 24 * 4
    assert projections[-1]["mtd_kwh"] == pytest.approx(frame["aggregate_w"].sum() / 60000, rel=1e-3)
    for kind in ("projection", "alert", "command"):
        for msg in of_kind(sent, kind):
            assert errors(kind, msg) == []


def aggregate_row(row):
    return "slabsense/h01/aggregate", json.dumps({"ts": row.ts, "house": "h01", "p_w": float(row.aggregate_w)})
