"""Tests the metrics with small made-up arrays whose answers can be worked out by hand."""
import numpy as np
import pandas as pd
import pytest

from nilm.metrics import evaluate_house, kwh_scores, mae_w, month_end_units_error, on_off_scores, summarize_results


def test_mae_basic_and_nan_masking():
    assert mae_w([100, 200, 300], [110, 190, 300]) == pytest.approx(20 / 3)
    assert mae_w([100, np.nan, 300], [100, 500, 330]) == pytest.approx(15.0)  # the NaN row is ignored
    assert np.isnan(mae_w([np.nan], [1.0]))


def test_shape_mismatch_is_an_error():
    with pytest.raises(ValueError):
        mae_w([1, 2, 3], [1, 2])


def test_on_off_scores_by_hand():
    true = [0, 200, 200, 0, 200]  # on at minutes 1, 2, 4 (threshold 100)
    pred = [0, 200, 0, 200, 200]  # on at minutes 1, 3, 4
    precision, recall, f1 = on_off_scores(true, pred, 100)
    assert precision == pytest.approx(2 / 3) and recall == pytest.approx(2 / 3) and f1 == pytest.approx(2 / 3)


def test_perfect_prediction():
    true = np.array([0, 500, 500, 0, 1500.0])
    precision, recall, f1 = on_off_scores(true, true, 100)
    assert (precision, recall, f1) == (1.0, 1.0, 1.0)
    assert mae_w(true, true) == 0


def test_f1_is_nan_when_never_on():
    _, _, f1 = on_off_scores([0, 0, 0], [0, 0, 0], 100)
    assert np.isnan(f1)


def test_kwh_scores_units():
    # 1000 W for 60 one-minute rows is exactly 1 kWh; predicting 900 W gives -10 percent
    true = np.full(60, 1000.0)
    pred = np.full(60, 900.0)
    kwh_true, kwh_pred, error = kwh_scores(true, pred)
    assert kwh_true == pytest.approx(1.0) and kwh_pred == pytest.approx(0.9) and error == pytest.approx(-0.1)


def test_kwh_error_is_nan_when_true_energy_is_zero():
    assert np.isnan(kwh_scores([0, 0], [10, 10])[2])


def test_month_end_units_error_skips_partial_months():
    idx = pd.date_range("2018-06-01", "2018-07-10 23:59", freq="min")  # June is complete, July is partial
    true = pd.Series(1000.0, index=idx)
    est = pd.Series(1050.0, index=idx)
    err = month_end_units_error(true, est)
    assert len(err) == 1 and err.iloc[0] == pytest.approx(0.05)


def test_evaluate_and_summarize():
    idx = pd.date_range("2018-06-01", periods=120, freq="min")
    true = pd.DataFrame({"ac_w": np.r_[np.zeros(60), np.full(60, 1500.0)], "fridge_w": 100.0, "water_pump_w": np.nan}, index=idx)
    pred = true.copy()
    pred["fridge_w"] = 110.0
    rows = evaluate_house("h01", true, pred, appliances=("ac", "fridge", "water_pump"))
    assert [r["appliance"] for r in rows] == ["ac", "fridge"]  # the pump has no truth in this house
    summary = summarize_results(rows + evaluate_house("h02", true, pred, appliances=("ac", "fridge")))
    fridge = summary[summary.appliance == "fridge"].iloc[0]
    assert fridge["n_houses"] == 2 and fridge["mae_w_mean"] == pytest.approx(10.0)
    assert fridge["kwh_abs_error_mean"] == pytest.approx(0.1) and fridge["share_within_10pct"] == 1.0
    ac = summary[summary.appliance == "ac"].iloc[0]
    assert ac["f1_mean"] == 1.0 and ac["mae_w_mean"] == 0
