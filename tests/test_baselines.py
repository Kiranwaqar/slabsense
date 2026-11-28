"""Tests the baselines on small made-up houses."""
import json

import numpy as np
import pandas as pd
import pytest

from data.preprocess import save_house
from nilm.baselines import CombinatorialOptimisation, MeanShare, learn_states


def make_house(seed, n=3000):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2018-06-01", periods=n, freq="min", name="ts")
    ac = np.where((np.arange(n) // 200) % 3 == 0, 1500.0, 0.0)
    fridge = np.where((np.arange(n) // 20) % 2 == 0, 120.0, 0.0)
    other = np.full(n, 100.0)
    agg = ac + fridge + other + rng.normal(0, 2, n)
    return pd.DataFrame({"aggregate_w": agg, "ac_w": ac, "fridge_w": fridge, "water_pump_w": np.nan, "other_w": other}, index=idx)


def test_learn_states_recovers_levels():
    values = np.r_[np.zeros(500), np.full(300, 1500.0), np.full(300, 700.0)]
    states = learn_states(values, 150.0, 2)
    assert states[0] == 0 and states[1] == pytest.approx(700, abs=1) and states[2] == pytest.approx(1500, abs=1)


def test_learn_states_with_no_on_readings():
    assert list(learn_states(np.zeros(10), 150.0, 2)) == [0.0]


def test_mean_share_predicts_shares_and_other_is_leftover():
    frames = [make_house(1), make_house(2)]
    model = MeanShare().fit(frames)
    assert set(model.appliances) == {"ac", "fridge", "other"}  # no pump data in training
    out = model.predict(np.array([1000.0, 2000.0, np.nan]))
    assert out["ac"][1] == pytest.approx(2 * out["ac"][0]) and np.isnan(out["ac"][2])
    total = out["ac"] + out["fridge"] + out["other"]
    assert total[0] == pytest.approx(1000.0, rel=1e-6) or total[0] > 1000.0 - 1e-6  # leftover keeps the sum


def test_co_recovers_ac_on_off():
    frames = [make_house(1), make_house(2)]
    co = CombinatorialOptimisation(baseload=True).fit(frames)
    test = make_house(3)
    pred = co.predict(test["aggregate_w"].to_numpy())
    on_true = test["ac_w"].to_numpy() > 150
    on_pred = pred["ac"] > 150
    assert (on_true == on_pred).mean() > 0.95
    assert np.all(np.isfinite(pred["other"]))


def test_runner_end_to_end(tmp_path):
    from models.run_baselines import main

    processed = tmp_path / "processed"
    processed.mkdir()
    for i, seed in enumerate([1, 2, 3, 4], start=1):
        save_house(make_house(seed), processed, f"h{i:02d}")
    splits = tmp_path / "splits.json"
    splits.write_text(json.dumps({"train": ["h01", "h02"], "val": [], "test": ["h03", "h04"]}))
    out = tmp_path / "out"
    assert main(["--processed", str(processed), "--splits", str(splits), "--out", str(out)]) == 0
    summary = pd.read_csv(out / "baselines_summary.csv")
    assert set(summary.model) == {"mean_share", "co", "co_baseload"}
    best = summary[(summary.model == "co_baseload") & (summary.appliance == "ac")].iloc[0]
    assert best["f1_mean"] > 0.9


def test_diagnose_val_runs_on_made_up_houses(tmp_path):
    from models.diagnose_val import main as diagnose

    proc = tmp_path / "processed"
    proc.mkdir()
    for i in range(1, 5):
        save_house(make_house(i), proc, f"h{i}")
    splits = {"train": ["h1", "h2", "h3"], "val": ["h4"], "test": [], "available": {}}
    sp = tmp_path / "splits.json"
    sp.write_text(json.dumps(splits))
    assert diagnose(["--processed", str(proc), "--splits", str(sp), "--out", str(tmp_path / "out")]) == 0
    table = pd.read_csv(tmp_path / "out" / "diagnose_val.csv")
    assert {"on_fraction", "always_on_f1", "co_baseload_f1", "mean_share_mae_w"} <= set(table.columns)
    assert set(table.appliance) >= {"ac", "fridge"}
    check = pd.read_csv(tmp_path / "out" / "ac_label_check.csv")
    assert len(check) == 4 and (check.other_big_when_ac_off == 0).all()  # made-up houses have only 100 W of other load


def test_dirty_ac_houses_finds_houses_with_big_loads_outside_the_ac_channel(tmp_path):
    from models.diagnose_val import dirty_ac_houses

    proc = tmp_path / "processed"
    proc.mkdir()
    clean = make_house(1)
    dirty = make_house(2)
    dirty["other_w"] = 1500.0  # a big load that is not in the AC channel, always present
    save_house(clean, proc, "h1")
    save_house(dirty, proc, "h2")
    avail = {"h1": ["ac", "fridge"], "h2": ["ac", "fridge"], "h3": ["fridge"]}
    assert dirty_ac_houses(["h1", "h2", "h3"], proc, avail, 0.15) == ["h2"]


def test_final_test_evaluation_runs_once(tmp_path):
    from models.evaluate_test import main as evaluate_test

    proc = tmp_path / "processed"
    proc.mkdir()
    for i in range(1, 6):
        save_house(make_house(i, n=3000), proc, f"h{i}")
    splits = {"train": ["h1", "h2", "h3"], "val": ["h4"], "test": ["h5"], "available": {}}
    sp = tmp_path / "splits.json"
    sp.write_text(json.dumps(splits))
    out = tmp_path / "results"
    assert evaluate_test(["--processed", str(proc), "--splits", str(sp), "--out", str(out)]) == 0
    summary = pd.read_csv(out / "nilm_test_summary.csv")
    assert {"mean_share", "co", "co_baseload"} <= set(summary.model)
    assert (out / "test_evaluation_done.json").exists() and (out / "nilm_test_by_house.csv").exists()
    with pytest.raises(SystemExit):  # the second run is refused
        evaluate_test(["--processed", str(proc), "--splits", str(sp), "--out", str(out)])


def test_label_checks_find_a_channel_above_the_whole_house_meter(tmp_path):
    from data.label_checks import consistency_table, inconsistent_channels

    proc = tmp_path / "processed"
    proc.mkdir()
    ok = make_house(1, n=3000)
    bad = make_house(2, n=3000)
    bad["aggregate_w"] = bad["aggregate_w"] * 0.3  # the AC channel now exceeds the whole-house meter
    save_house(ok, proc, "h1")
    save_house(bad, proc, "h2")
    avail = {"h1": ["ac", "fridge"], "h2": ["ac", "fridge"]}
    table = consistency_table(["h1", "h2"], proc, avail).set_index("house")
    assert table.loc["h1", "ac_exceeds_aggregate"] == 0.0 and table.loc["h2", "ac_exceeds_aggregate"] > 0.9
    assert inconsistent_channels(["h1", "h2"], proc, avail, 0.2) == {"h2": ["ac"]}


def test_regroup_ac_test_results_into_three_groups(tmp_path):
    from models.regroup_ac_test import regroup

    rows = []
    for house, contamination in [("h1", 0.0), ("h2", 0.4), ("h3", 0.0)]:
        rows.append({"model": "m", "house": house, "appliance": "ac", "mae_w": 100.0, "f1": 0.5, "kwh_error": 0.1, "ac_contamination": contamination})
    consistency = pd.DataFrame({"house": ["h1", "h2", "h3"], "ac_exceeds_aggregate": [0.0, 0.0, 0.9]})
    ac, table = regroup(pd.DataFrame(rows), consistency)
    assert dict(zip(ac.house, ac.ac_label)) == {"h1": "clean", "h2": "contaminated", "h3": "impossible"}
    assert set(table.ac_label) == {"clean", "contaminated", "impossible"}
