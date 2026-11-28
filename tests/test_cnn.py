"""Tests the CNN code. Skipped automatically where PyTorch is not installed (it is installed in Colab)."""
import numpy as np
import pandas as pd
import pytest

torch = pytest.importorskip("torch")

from nilm.cnn import CNNDisaggregator, Seq2PointCNN, _evaluate, _tensors, masked_bce, masked_l1, save_checkpoint, train  # noqa: E402
from nilm.metrics import ON_THRESHOLD_W  # noqa: E402
from nilm.windows import WindowData  # noqa: E402


def toy_frames(seed, n=2500):
    rng = np.random.default_rng(seed)
    ac = np.where((np.arange(n) // 150) % 3 == 0, 1500.0, 0.0)
    agg = ac + 100.0 + rng.normal(0, 3, n)
    return {f"h{seed}": pd.DataFrame({"aggregate_w": agg, "ac_w": ac, "fridge_w": np.nan, "water_pump_w": np.nan})}


def test_model_output_shape():
    model = Seq2PointCNN(window=240, n_out=3)
    assert model(torch.zeros(4, 2, 240)).shape == (4, 6)


def test_masked_losses_ignore_masked_entries():
    pred = torch.tensor([[1.0, 100.0], [3.0, 100.0]])
    mask = torch.tensor([[1.0, 0.0], [1.0, 0.0]])
    assert float(masked_l1(pred, torch.zeros(2, 2), mask)) == pytest.approx(2.0)
    big = torch.tensor([[20.0, -50.0], [20.0, -50.0]])  # confident "on" for the first appliance, ignored second
    assert float(masked_bce(big, torch.ones(2, 2), mask, torch.ones(2))) < 1e-6


def test_training_improves_and_checkpoint_roundtrip(tmp_path):
    apps = ["ac", "fridge", "water_pump"]
    train_data = WindowData({**toy_frames(1), **toy_frames(2)}, apps, window=40)
    val_data = WindowData(toy_frames(3), apps, window=40)
    in_mean, in_std, out_scales = train_data.stats()
    scales = np.array([out_scales[a] for a in apps], dtype=np.float32)
    thr = np.array([ON_THRESHOLD_W[a] for a in apps], dtype=np.float32)
    xv, yv, mv, ov = _tensors(*val_data.batch(np.random.default_rng(0), 2000), in_mean, in_std, scales, thr, "cpu")
    torch.manual_seed(0)
    _, mae_before, _ = _evaluate(Seq2PointCNN(40, 3), xv, yv, mv, ov, torch.from_numpy(scales), torch.ones(3))

    path = tmp_path / "best.pt"
    model, config, rows = train(
        train_data, val_data, epochs=4, steps=60, batch=128, device="cpu", val_samples=2000, log=lambda *_: None, checkpoint_path=path
    )
    assert rows[-1]["val_mae_w_ac"] < mae_before[0]
    assert path.exists() and len(config["on_bias"]) == 3
    assert set(config["off_w"]) == set(apps) and all(v >= 0 for v in config["off_w"].values())

    save_checkpoint(model, config, path)
    cnn = CNNDisaggregator.load(path)
    series = toy_frames(4)["h4"]["aggregate_w"].to_numpy()[:600].copy()
    series[100] = np.nan
    out = cnn.predict(series)
    assert cnn.appliances == ["ac", "fridge", "water_pump", "other"] and cnn.window == 40
    assert all(len(v) == 600 for v in out.values())
    assert np.isnan(out["ac"][100]) and (out["ac"][~np.isnan(out["ac"])] >= 0).all()

    # the one-minute version gives the same numbers as the last element of the full version, also when the history is short
    for upto in (300, 10):
        last, full = cnn.predict_last(series[:upto]), cnn.predict(series[:upto])
        assert set(last) == set(full)
        for name in full:
            assert last[name] == pytest.approx(full[name][-1], rel=1e-4, abs=1e-3)


def test_on_state_regression_only_counts_minutes_where_appliance_is_on():
    pred = torch.tensor([[1000.0], [5.0]])
    target = torch.tensor([[1500.0], [0.0]])
    mask = torch.tensor([[1.0], [1.0]])
    on = torch.tensor([[1.0], [0.0]])
    assert float(masked_l1(pred, target, mask * on)) == pytest.approx(500.0)  # the off minute is ignored


def test_old_checkpoint_without_off_w_still_predicts(tmp_path):
    apps = ["ac", "fridge", "water_pump"]
    train_data = WindowData({**toy_frames(1), **toy_frames(2)}, apps, window=40)
    val_data = WindowData(toy_frames(3), apps, window=40)
    model, config, _ = train(train_data, val_data, epochs=1, steps=10, batch=64, device="cpu", val_samples=500, log=lambda *_: None)
    del config["off_w"]
    path = tmp_path / "old.pt"
    save_checkpoint(model, config, path)
    out = CNNDisaggregator.load(path).predict(toy_frames(4)["h4"]["aggregate_w"].to_numpy()[:200])
    assert len(out["ac"]) == 200


def test_mae_calibration_returns_one_offset_per_appliance():
    from nilm.cnn import calibrate_on_bias_mae

    torch.manual_seed(0)
    model = Seq2PointCNN(40, 3)
    x = torch.randn(300, 2, 40)
    y = torch.rand(300, 3)
    m = torch.ones(300, 3)
    biases = calibrate_on_bias_mae(model, x, y, m, np.array([1000.0, 100.0, 500.0], dtype=np.float32), np.array([150.0, 50.0, 100.0], dtype=np.float32), np.zeros(3, dtype=np.float32))
    assert len(biases) == 3 and all(-4 <= b <= 4 for b in biases)
