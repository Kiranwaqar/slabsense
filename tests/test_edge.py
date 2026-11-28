"""Tests the edge logic, the edge service and the virtual smart plug without a broker (Member 2)."""
import json
from pathlib import Path

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

from edge import mqttio
from edge.core import HouseEdge, format_minute, parse_minute
from edge.plug import VirtualPlugs
from edge.service import EdgeService
from nilm.api import MockDisaggregator

ROOT = Path(__file__).resolve().parent.parent


def schema(name):
    return Draft202012Validator(json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text()))


def ts(minute_of_day, day=1):
    return f"2026-06-{day:02d}T{minute_of_day // 60:02d}:{minute_of_day % 60:02d}:00Z"


class Recorder:
    """A model that remembers what it was given (to check gap handling), with a 3-minute window."""

    appliances = ["ac", "other"]
    window = 3

    def __init__(self):
        self.calls = []

    def predict(self, x):
        self.calls.append(list(x))
        return {"ac": x * 0.5, "other": x * 0.5}


class Negative:
    appliances = ["ac", "other"]
    window = 1

    def predict(self, x):
        return {"ac": x * 0 - 3.0, "other": x}


def test_time_helpers_round_trip():
    assert format_minute(parse_minute("2026-06-01T14:03:00Z")) == "2026-06-01T14:03:00Z"
    assert format_minute(parse_minute("2026-06-01T14:03:59Z")) == "2026-06-01T14:03:00Z"


def test_appliances_and_summary_follow_the_schemas():
    edge = HouseEdge("h01", MockDisaggregator(), window_min=15)
    out = []
    for m in range(31):
        out += edge.handle(ts(m), 600.0)
    out += edge.flush()
    kinds = [k for k, _ in out]
    assert kinds.count("appliances") == 31
    assert kinds.count("summary") == 3  # 00:15, 00:30 and the partial 00:45 window
    for kind, message in out:
        assert list(schema(kind).iter_errors(message)) == [], (kind, message)


def test_summary_energy_and_window_alignment():
    edge = HouseEdge("h01", MockDisaggregator({"ac": 0.5, "other": 0.5}), window_min=15)
    out = []
    for m in range(7, 22):  # readings 00:07 .. 00:21 at 1200 W
        out += edge.handle(ts(m), 1200.0)
    summaries = [msg for k, msg in out if k == "summary"]
    assert len(summaries) == 1
    first = summaries[0]
    assert first["ts"] == "2026-06-01T00:15:00Z"  # window 00:00-00:15, stamped with its end
    # 8 minutes (00:07..00:14) of 1200 W = 0.16 kWh, half each
    assert first["kwh"] == {"ac": pytest.approx(0.08), "other": pytest.approx(0.08)}
    # the summary comes before the appliances message of the minute that closed the window
    idx = [k for k, _ in out].index("summary")
    assert out[idx + 1][1]["ts"] == "2026-06-01T00:15:00Z"


def test_kwh_adds_up_to_the_watts():
    edge = HouseEdge("h01", MockDisaggregator(), window_min=15)
    watts_total, kwh_total = 0.0, 0.0
    for m in range(0, 240):
        for kind, msg in edge.handle(ts(m), 300.0 + m):
            if kind == "appliances":
                watts_total += sum(msg["watts"].values())
            else:
                kwh_total += sum(msg["kwh"].values())
    kwh_total += sum(sum(msg["kwh"].values()) for _, msg in edge.flush())
    assert kwh_total == pytest.approx(watts_total / 60 / 1000, rel=1e-4)


def test_repeated_and_old_readings_are_ignored():
    edge = HouseEdge("h01", MockDisaggregator())
    assert edge.handle(ts(5), 100.0)
    assert edge.handle(ts(5), 100.0) == []
    assert edge.handle(ts(3), 100.0) == []
    assert edge.stats.ignored == 2


def test_short_gap_is_passed_as_missing_minutes():
    model = Recorder()
    edge = HouseEdge("h01", model, max_gap_min=30)
    edge.handle(ts(0), 10.0)
    edge.handle(ts(3), 40.0)  # minutes 1 and 2 are missing
    last = model.calls[-1]
    assert last[-1] == 40.0 and all(v != v for v in last[:2])  # NaN, NaN, 40
    assert edge.stats.missing_min == 2


def test_long_gap_resets_the_history():
    model = Recorder()
    edge = HouseEdge("h01", model, max_gap_min=30)
    edge.handle(ts(0), 10.0)
    edge.handle(ts(1), 20.0)
    edge.handle(ts(100), 50.0)
    assert model.calls[-1] == [50.0]
    assert edge.stats.resets == 1


def test_negative_model_output_is_clamped():
    edge = HouseEdge("h01", Negative())
    [(_, msg)] = edge.handle(ts(0), 100.0)
    assert msg["watts"]["ac"] == 0.0
    assert list(schema("appliances").iter_errors(msg)) == []


def test_real_model_stream_on_the_sample():
    pytest.importorskip("torch")
    from nilm.cnn import CNNDisaggregator

    model = CNNDisaggregator.load(str(ROOT / "models" / "cnn.pt"))
    frame = pd.read_csv(ROOT / "samples" / "h01_30days_estimated.csv", nrows=300)
    edge = HouseEdge("h01", model)
    last = None
    for row in frame.itertuples():
        for kind, msg in edge.handle(row.ts, row.aggregate_w):
            assert list(schema(kind).iter_errors(msg)) == []
            if kind == "appliances":
                last = (msg, row)
    msg, row = last
    assert set(msg["watts"]) == {"ac", "fridge", "water_pump", "other"}
    # once warm, the streaming output matches the estimates Member 1 exported for the same minutes
    assert msg["watts"]["fridge"] == pytest.approx(row.fridge_est_w, abs=1.0)
    assert msg["watts"]["ac"] == pytest.approx(row.ac_est_w, abs=1.0)


# ----- service (MQTT left out: publish is a plain function) -----

def make_service(mode="edge", **kw):
    sent = []
    service = EdgeService(MockDisaggregator(), mode=mode, publish=lambda t, p: sent.append((t, json.loads(p))),
                          log=lambda s: None, **kw)
    return service, sent


def feed(service, minutes, house="h01"):
    for m in range(minutes):
        msg = {"ts": ts(m), "house": house, "p_w": 500.0}
        service.handle(mqttio.topic(house, "aggregate"), mqttio.encode(msg))


def test_service_publishes_on_contract_topics():
    service, sent = make_service()
    feed(service, 30, "h01")
    feed(service, 30, "h02")
    service.stop()
    topics = {t for t, _ in sent}
    assert topics == {f"slabsense/{h}/{k}" for h in ("h01", "h02") for k in ("appliances", "summary")}


def test_service_rejects_bad_messages():
    service, sent = make_service()
    service.handle("slabsense/h01/aggregate", b"not json")
    service.handle("slabsense/h01/aggregate", mqttio.encode({"ts": ts(0), "house": "h01", "p_w": -1}))
    service.handle("slabsense/h02/aggregate", mqttio.encode({"ts": ts(0), "house": "h01", "p_w": 1}))
    assert service.rejected == 3 and sent == []


def test_edge_sends_far_fewer_bytes_than_cloud_only():
    edge, _ = make_service("edge")
    cloud, _ = make_service("cloud_only")
    for s in (edge, cloud):
        feed(s, 600)
        s.stop()
    edge_bytes = sum(r["bytes_sent"] for r in edge.metric_rows)
    cloud_bytes = sum(r["bytes_sent"] for r in cloud.metric_rows)
    assert all(r["readings"] == 15 for r in edge.metric_rows + cloud.metric_rows)  # each reading in its own window
    assert all(r["uplink_messages"] == 15 for r in cloud.metric_rows)
    assert sum(r["uplink_messages"] for r in edge.metric_rows) == 40       # 600 min / 15
    assert sum(r["uplink_messages"] for r in cloud.metric_rows) == 600     # every reading
    assert 0 < edge_bytes < cloud_bytes / 5


def test_publish_size_counts_the_mqtt_header():
    payload = mqttio.encode({"ts": ts(0), "house": "h01", "p_w": 1.0})
    name = "slabsense/h01/aggregate"
    assert mqttio.publish_size(name, payload, qos=1) == 2 + 2 + len(name) + 2 + 1 + len(payload)
    assert mqttio.publish_size(name, b"x" * 200, qos=0) == 1 + 2 + 2 + len(name) + 1 + 200


# ----- virtual smart plug -----

def command(action, appliance="ac", house="h01"):
    return mqttio.encode({"ts": ts(0), "house": house, "appliance": appliance, "action": action, "reason": "test"})


def test_plug_limits_and_restores(tmp_path):
    plugs = VirtualPlugs(tmp_path / "plug.csv", echo=lambda s: None)
    rows = [plugs.handle("slabsense/h01/command", command(a)) for a in ("limit", "limit", "restore")]
    plugs.close()
    assert [r["changed"] for r in rows] == [True, False, True]
    assert plugs.state[("h01", "ac")] == "normal"
    assert len((tmp_path / "plug.csv").read_text().splitlines()) == 4


def test_plug_rejects_bad_commands():
    plugs = VirtualPlugs(echo=lambda s: None)
    assert plugs.handle("slabsense/h01/command", command("explode")) is None
    assert plugs.handle("slabsense/h02/command", command("limit")) is None
    assert plugs.rejected == 2
