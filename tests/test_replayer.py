"""Tests the replayer without a broker (Member 2)."""
import json
from pathlib import Path

import pandas as pd
import pytest
from jsonschema import Draft202012Validator

from replayer.replay import Pacer, iter_messages, load_source, merge_sources, replay, shift_to

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "h01_30days.csv"
AGGREGATE = Draft202012Validator(json.loads((ROOT / "schemas" / "aggregate.schema.json").read_text()))


def write_csv(path, rows, house="h05"):
    pd.DataFrame(rows, columns=["ts", "aggregate_w"]).assign(house=house).to_csv(path, index=False)
    return str(path)


def test_sample_messages_follow_the_schema():
    frame = load_source(str(SAMPLE), days=1)
    messages = list(iter_messages(frame))
    assert len(messages) == 1440
    for name, message, _ in messages[:200]:
        assert name == "slabsense/h01/aggregate"
        assert list(AGGREGATE.iter_errors(message)) == []
    assert messages[0][1]["ts"] == "2018-06-01T00:00:00Z"  # the sample's own clock


def test_shift_to_keeps_time_of_day():
    frame = shift_to(load_source(str(SAMPLE), days=1), "2026-06-01")
    messages = list(iter_messages(frame))
    assert messages[0][1]["ts"] == "2026-06-01T00:00:00Z"
    assert messages[-1][1]["ts"] == "2026-06-01T23:59:00Z"


def test_missing_and_negative_readings(tmp_path):
    path = write_csv(tmp_path / "h.csv", [
        ["2026-06-01T00:00:00Z", 100.0],
        ["2026-06-01T00:01:00Z", None],
        ["2026-06-01T00:02:00Z", -5.0],
    ])
    frame = load_source(path)
    assert list(frame["p_w"]) == [100.0, 0.0]  # the missing minute is not sent, negative becomes 0
    assert list(frame["ts"].dt.minute) == [0, 2]


def test_rename_and_days(tmp_path):
    path = write_csv(tmp_path / "h.csv", [[f"2026-06-0{d}T00:00:00Z", 1.0] for d in range(1, 5)])
    frame = load_source(f"{path}=h77", days=2)
    assert set(frame["house"]) == {"h77"}
    assert len(frame) == 2


def test_bad_house_id_is_refused(tmp_path):
    path = write_csv(tmp_path / "h.csv", [["2026-06-01T00:00:00Z", 1.0]])
    with pytest.raises(ValueError):
        load_source(f"{path}=house1")


def test_several_houses_are_merged_in_time_order(tmp_path):
    a = write_csv(tmp_path / "a.csv", [["2026-06-01T00:00:00Z", 1.0], ["2026-06-01T00:01:00Z", 2.0]], house="h02")
    b = write_csv(tmp_path / "b.csv", [["2026-06-01T00:00:00Z", 3.0], ["2026-06-01T00:01:00Z", 4.0]], house="h01")
    frame = merge_sources([load_source(a), load_source(b)])
    order = [(m["ts"][-6:-1], m["house"]) for _, m, _ in iter_messages(frame)]
    assert order == [("00:00", "h01"), ("00:00", "h02"), ("01:00", "h01"), ("01:00", "h02")]


def test_same_house_twice_is_refused():
    with pytest.raises(ValueError):
        merge_sources([load_source(str(SAMPLE), days=0.01), load_source(str(SAMPLE), days=0.01)])


def test_replay_is_repeatable():
    frame = load_source(str(SAMPLE), days=0.5)
    runs = []
    for _ in range(2):
        sent = []
        replay(frame, lambda name, payload: sent.append((name, payload)), speed=0, log_every=0)
        runs.append(sent)
    assert runs[0] == runs[1]
    assert len(runs[0]) == 720


def test_pacer_follows_the_speed(monkeypatch):
    clock = {"now": 100.0}
    slept = []
    monkeypatch.setattr("replayer.replay.time.monotonic", lambda: clock["now"])
    monkeypatch.setattr("replayer.replay.time.sleep", lambda s: slept.append(s))
    pacer = Pacer(speed=60)          # one simulated minute per real second
    pacer.wait(0)
    pacer.wait(60)
    pacer.wait(120)
    assert slept == pytest.approx([1.0, 2.0])
    Pacer(speed=0).wait(10**6)       # speed 0 never sleeps
    assert len(slept) == 2
