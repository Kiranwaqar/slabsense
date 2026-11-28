"""Tests preprocessing and the house split."""
import numpy as np
import pandas as pd

from data.make_splits import make_splits
from data.preprocess import parse_times, process_house


def write_rewdp_like(path, minutes=600):
    ts = pd.date_range("2023-11-01", periods=minutes, freq="min")
    # REWDP style: a midnight row has no time part
    text = [t.strftime("%Y-%m-%d") if (t.hour == 0 and t.minute == 0) else t.strftime("%Y-%m-%d %H:%M:%S") for t in ts]
    df = pd.DataFrame({"datetime": text, "Usage (kW)": 1.0, "BR_1_AC (kW)": 0.5, "Fridge (kW)": 0.1})
    df = pd.concat([df.iloc[:100], df.iloc[100:101], df.iloc[101:]])  # one duplicated minute
    df = df.drop(df.index[200:210])  # a 10-minute hole
    df.to_csv(path, index=False)


def test_parse_times_handles_mixed_midnight_format():
    s = pd.Series(["2023-11-01", "2023-11-01 00:01:00", "2023-11-01 00:02:00"])
    parsed = parse_times(s)
    assert parsed.notna().all()
    assert (parsed.diff().dropna() == pd.Timedelta("1min")).all()


def test_process_house_grid_units_and_gaps(tmp_path):
    p = tmp_path / "lahore_House1.csv"
    write_rewdp_like(p)
    out = process_house(p, "Usage (kW)", {"ac": ["BR_1_AC (kW)"], "fridge": ["Fridge (kW)"]})
    assert len(out) == 600 and out.index.is_unique
    assert (out.index.to_series().diff().dropna() == pd.Timedelta("1min")).all()
    assert out["aggregate_w"].iloc[0] == 1000 and out["ac_w"].iloc[0] == 500 and out["fridge_w"].iloc[0] == 100
    assert out["other_w"].iloc[0] == 400
    assert out["water_pump_w"].isna().all()  # not clean in this house
    # first 5 minutes of the 10-minute hole are filled, the rest stays empty
    assert out["aggregate_w"].isna().sum() == 5


def test_process_house_sums_several_channels_and_clips_negatives(tmp_path):
    n = 120
    ts = pd.date_range("2018-06-01", periods=n, freq="min").strftime("%Y-%m-%d %H:%M:%S")
    df = pd.DataFrame({"Date_Time": ts, "Usage_kW": 0.5, "AC_kW": 0.4, "AC_kW.1": 0.3, "Refrigerator_kW": -0.2})
    p = tmp_path / "House1.csv"
    df.to_csv(p, index=False)
    out = process_house(p, "Usage_kW", {"ac": ["AC_kW", "AC_kW.1"], "fridge": ["Refrigerator_kW"]})
    assert out["ac_w"].iloc[0] == 700 and out["fridge_w"].iloc[0] == 0
    assert out["other_w"].iloc[0] == 0  # 500 - 700 is clipped to zero


def make_summary():
    rows = []
    rng = np.random.default_rng(0)
    sigs = ["ac"] * 20 + ["ac;fridge"] * 8 + ["ac;water_pump"] * 6 + ["fridge"] * 4 + ["water_pump"] * 3 + [""] * 3
    for i, sig in enumerate(sigs):
        rows.append({"house": f"h{i + 1:02d}", "usable": True, "appliances": sig})
    rows.append({"house": "h99", "usable": False, "appliances": "ac"})
    return pd.DataFrame(rows)


def test_splits_never_share_a_house_and_cover_every_appliance():
    result = make_splits(make_summary(), seed=1)
    train, val, test = set(result["train"]), set(result["val"]), set(result["test"])
    assert not (train & val) and not (train & test) and not (val & test)
    assert "h99" not in train | val | test  # unusable house is dropped
    assert set(result["unlabeled"]) == {"h42", "h43", "h44"} or len(result["unlabeled"]) == 3
    for app in ("ac", "fridge", "water_pump"):
        assert result["appliance_houses_per_split"]["test"][app] >= 2
    assert make_splits(make_summary(), seed=1) == result  # same seed, same split


def test_save_and_load_roundtrip(tmp_path):
    from data.preprocess import load_house, save_house

    n = 60
    ts = pd.date_range("2018-06-01", periods=n, freq="min").strftime("%Y-%m-%d %H:%M:%S")
    pd.DataFrame({"Date_Time": ts, "Usage_kW": 0.5, "AC_kW": 0.2, "Refrigerator_kW": 0.1}).to_csv(tmp_path / "House1.csv", index=False)
    df = process_house(tmp_path / "House1.csv", "Usage_kW", {"ac": ["AC_kW"], "fridge": ["Refrigerator_kW"]})
    save_house(df, tmp_path, "h01")
    back = load_house(tmp_path, "h01")
    assert len(back) == n and abs(back["ac_w"].iloc[0] - 200) < 1e-3


def test_channel_is_active_rules():
    from nilm.metrics import channel_is_active

    assert not channel_is_active("fridge", np.r_[np.zeros(990), np.full(10, 219.0)])  # never really on
    assert channel_is_active("fridge", np.r_[np.zeros(500), np.full(500, 90.0)])
    assert not channel_is_active("water_pump", np.r_[np.zeros(1000)])
    assert channel_is_active("water_pump", np.r_[np.zeros(950), np.full(50, 800.0)])
    assert channel_is_active("ac", np.zeros(10))  # AC channels are never filtered
    assert not channel_is_active("fridge", np.array([np.nan, np.nan]))


def test_splits_drop_dead_channels_and_export_available():
    summary = make_summary()
    active = {("h21", "fridge"): False}  # h21 is in the "ac;fridge" group (houses 21 to 28)
    result = make_splits(summary, seed=1, active=active)
    assert "fridge" not in result["available"]["h21"] and "ac" in result["available"]["h21"]
    assert result["dropped_dead_channels"] == {"h21": ["fridge"]}
    assert set(result["available"]) == set(summary[summary.usable].house)


def test_load_house_available_masks_other_appliances(tmp_path):
    from data.preprocess import load_house, save_house

    n = 30
    ts = pd.date_range("2018-06-01", periods=n, freq="min").strftime("%Y-%m-%d %H:%M:%S")
    pd.DataFrame({"Date_Time": ts, "Usage_kW": 0.5, "AC_kW": 0.2, "Refrigerator_kW": 0.1}).to_csv(tmp_path / "House1.csv", index=False)
    df = process_house(tmp_path / "House1.csv", "Usage_kW", {"ac": ["AC_kW"], "fridge": ["Refrigerator_kW"]})
    save_house(df, tmp_path, "h01")
    kept = load_house(tmp_path, "h01", ["ac"])
    assert kept["ac_w"].notna().all() and kept["fridge_w"].isna().all() and kept["other_w"].notna().all()
    assert load_house(tmp_path, "h01")["fridge_w"].notna().all()  # no filter: unchanged
