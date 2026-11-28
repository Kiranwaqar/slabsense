"""Tests the window sampler and the window view (numpy only)."""
import numpy as np
import pandas as pd
import pytest

from nilm.windows import WindowData, window_view


def frames():
    n = 400
    a1 = np.arange(n, dtype=float) + 1000
    h1 = pd.DataFrame({"aggregate_w": a1, "ac_w": a1 * 2, "fridge_w": np.nan, "water_pump_w": np.nan})
    a2 = np.arange(n, dtype=float) + 5000
    a2[150:160] = np.nan  # a gap
    h2 = pd.DataFrame({"aggregate_w": a2, "ac_w": np.nan, "fridge_w": a2 / 10, "water_pump_w": np.nan})
    return {"h1": h1, "h2": h2}


@pytest.mark.parametrize("lookahead", [0, 5])
def test_batch_aligns_window_and_target(lookahead):
    data = WindowData(frames(), ["ac", "fridge", "water_pump"], window=30, lookahead=lookahead)
    x, y, m = data.batch(np.random.default_rng(0), 500)
    assert x.shape == (500, 30) and y.shape == (500, 3) and not np.isnan(x).any()
    target_col = 30 - 1 - lookahead
    from_h1 = ~np.isnan(y[:, 0])
    assert np.allclose(y[from_h1, 0], 2 * x[from_h1, target_col])
    from_h2 = ~np.isnan(y[:, 1])
    assert np.allclose(y[from_h2, 1], x[from_h2, target_col] / 10)
    assert np.array_equal(m, ~np.isnan(y)) and not m[:, 2].any()


def test_houses_are_drawn_about_equally():
    data = WindowData(frames(), ["ac", "fridge"], window=30)
    _, y, _ = data.batch(np.random.default_rng(1), 4000)
    share_h1 = (~np.isnan(y[:, 0])).mean()
    assert 0.45 < share_h1 < 0.55


def test_windows_never_cross_a_gap():
    data = WindowData(frames(), ["ac", "fridge"], window=30)
    x, _, _ = data.batch(np.random.default_rng(2), 3000)
    assert not np.isnan(x).any()
    # every valid window of house 2 avoids the gap at minutes 150..159
    h2_valid = data.valid[1] - (400 + 30)  # position inside house 2
    assert not ((h2_valid >= 150) & (h2_valid <= 159 + 29)).any()


def test_stats_and_errors():
    data = WindowData(frames(), ["ac", "fridge"], window=30)
    mean, std, scales = data.stats()
    assert mean > 0 and std > 0 and scales["ac"] > 1000
    with pytest.raises(ValueError):
        WindowData(frames(), ["ac"], window=30, lookahead=30)


def test_window_view_rows_match_targets():
    x = np.arange(100, dtype=float)
    for lookahead in (0, 3):
        view = window_view(x, 10, lookahead)
        assert view.shape == (100, 10)
        back = 10 - 1 - lookahead
        assert np.allclose(view[:, back], x)  # the target minute sits at column `back`
        assert np.allclose(view[50], x[50 - back : 50 - back + 10])


def test_make_inputs_two_channels():
    from nilm.windows import make_inputs

    x = np.array([[100.0, 200.0, 300.0], [50.0, 50.0, 50.0]])
    out = make_inputs(x, in_mean=100.0, in_std=100.0)
    assert out.shape == (2, 2, 3) and out.dtype == np.float32
    assert np.allclose(out[0, 0], [0, 1, 2])  # (x - mean) / std
    assert np.allclose(out[0, 1], [0, 1, 2])  # window minimum is 100
    assert np.allclose(out[1, 1], 0)  # a flat window has no variation above its minimum


def test_augment_batch_scales_targets_with_inputs_and_keeps_nan():
    from nilm.windows import augment_batch

    rng = np.random.default_rng(0)
    x = np.full((200, 5), 1000.0, dtype=np.float32)
    y = np.full((200, 2), np.nan, dtype=np.float32)
    y[:, 0] = 500.0
    x2, y2 = augment_batch(x, y, rng, offset_prob=0.0)  # no offset: x and y change by the same factor
    assert np.allclose(x2[:, 0] / 1000.0, y2[:, 0] / 500.0)
    assert np.isnan(y2[:, 1]).all()
    assert 0.7 <= (x2 / 1000.0).min() and (x2 / 1000.0).max() <= 1.3
    x3, y3 = augment_batch(x, y, np.random.default_rng(1), scale_range=(1.0, 1.0), offset_prob=1.0)
    assert np.allclose(y3[:, 0], 500.0) and (x3 >= 1000.0).all() and (x3 > 1000.0).any()  # offset only touches the input
