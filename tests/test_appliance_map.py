"""Tests the appliance map and the real-sample maker using column names from the real audit."""
import numpy as np
import pandas as pd

from data.build_appliance_map import build_map, classify_columns, summarize
from samples.make_real_sample import build_sample


def status(columns):
    aggregate, result = classify_columns(columns)
    return aggregate, {k: v[0] for k, v in result.items()}


def test_precon_style_columns():
    agg, st = status(["Date_Time", "Usage_kW", "AC_BR_kW", "AC_kW", "AC_kW.1", "Refrigerator_kW", "WP_kW", "Kitchen_kW", "UPS_kW"])
    assert agg == "Usage_kW"
    assert st["ac"] == "clean" and st["fridge"] == "clean" and st["water_pump"] == "clean"
    assert st["washing_machine"] == "none" and st["ups"] == "clean"


def test_rewdp_style_columns_and_combined_channels():
    agg, st = status(["datetime", "Usage (kW)", "BR_1_AC (kW)", "Fridge + Water Pump (kW)", "Washing Machine (kW)", "Geyser (kW)"])
    assert agg == "Usage (kW)"
    assert st["ac"] == "clean" and st["washing_machine"] == "clean" and st["geyser"] == "clean"
    assert st["fridge"] == "mixed" and st["water_pump"] == "mixed"


def test_combined_channel_makes_a_clean_channel_unusable():
    _, st = status(["Usage (kW)", "Fridge (kW)", "UPS + Fridge (kW)"])
    assert st["fridge"] == "mixed"


def test_typos_and_other_spellings():
    _, st = status(["Usage..kW.", "Regrigerator_kW", "W_AC_kW", "Water Pump_1 (kW)", "WD_kW"])
    assert st["fridge"] == "clean" and st["ac"] == "clean" and st["water_pump"] == "clean" and st["washing_machine"] == "clean"


def test_aggregate_missing_is_reported():
    agg, _ = status(["Date_Time", "AC_kW"])
    assert agg is None


def test_build_map_skips_rewdp_duplicates_and_assigns_ids(tmp_path):
    precon = tmp_path / "precon"
    rewdp = tmp_path / "rewdp"
    precon.mkdir()
    rewdp.mkdir()
    (precon / "House1.csv").write_text("Date_Time,Usage_kW,AC_kW,Refrigerator_kW\n")
    (rewdp / "peshawar_House21.csv").write_text("datetime,Usage (kW),Fridge (kW)\n")
    (rewdp / "House21.csv").write_text("datetime,Usage (kW),Fridge (kW)\n")
    (rewdp / "lahore_House1.csv").write_text("datetime,Usage (kW),BR_1_AC (kW)\n")
    df = build_map(precon=precon, rewdp=rewdp)
    assert sorted(df["house"]) == ["h01", "h101", "h121"]
    lines, _ = summarize(df)
    ac = [line for line in lines if line[0] == "ac"][0]
    assert ac[1] == 1 and ac[2] == 1


def test_build_sample_converts_kw_to_w_and_splits_other(tmp_path):
    n = 30 * 24 * 60
    ts = pd.date_range("2018-06-01", periods=n, freq="min")
    pd.DataFrame(
        {"Date_Time": ts.strftime("%Y-%m-%d %H:%M:%S"), "Usage_kW": 1.0, "AC_kW": 0.6, "AC_kW.1": 0.1, "Refrigerator_kW": 0.1}
    ).to_csv(tmp_path / "House1.csv", index=False)
    out = build_sample(tmp_path / "House1.csv", "Usage_kW", ["AC_kW", "AC_kW.1"], ["Refrigerator_kW"])
    assert len(out) == n and out["house"].iloc[0] == "h01"
    assert np.allclose(out["aggregate_w"], 1000) and np.allclose(out["ac_w"], 700) and np.allclose(out["fridge_w"], 100)
    assert np.allclose(out["other_w"], 200)
    assert out["ts"].iloc[0] == "2018-06-01T00:00:00Z"


def test_build_sample_rejects_house_with_big_gaps(tmp_path):
    n = 30 * 24 * 60
    ts = pd.date_range("2018-06-01", periods=n, freq="min")
    df = pd.DataFrame({"Date_Time": ts.strftime("%Y-%m-%d %H:%M:%S"), "Usage_kW": 1.0, "AC_kW": 0.5, "Refrigerator_kW": 0.1})
    df.loc[5000:9000, "Usage_kW"] = np.nan
    df.to_csv(tmp_path / "House2.csv", index=False)
    assert build_sample(tmp_path / "House2.csv", "Usage_kW", ["AC_kW"], ["Refrigerator_kW"]) is None
