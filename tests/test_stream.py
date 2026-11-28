"""Tests the one-minute-at-a-time wrapper (no PyTorch needed)."""
import numpy as np
import pytest

from nilm.api import MockDisaggregator
from nilm.stream import StreamingDisaggregator


class AverageOfWindow:
    """A tiny model that needs 5 minutes and predicts the mean of what it is given, to check the history handling."""

    appliances = ["ac", "other"]
    window = 5

    def predict(self, aggregate_w):
        x = np.asarray(aggregate_w, dtype=float)
        mean = np.array([np.nanmean(x[max(0, i - 4) : i + 1]) for i in range(len(x))])
        return {"ac": mean, "other": x - mean}


def test_streaming_matches_batch_for_the_mock_model():
    series = np.array([100.0, 250.0, 900.0, 1500.0, 40.0])
    batch = MockDisaggregator().predict(series)
    stream = StreamingDisaggregator(MockDisaggregator())
    for i, value in enumerate(series):
        out = stream.update(value)
        for name in batch:
            assert out[name] == pytest.approx(batch[name][i])


def test_history_is_limited_to_the_model_window():
    stream = StreamingDisaggregator(AverageOfWindow())
    for value in [10, 10, 10, 10, 10, 100, 100, 100, 100, 100]:
        out = stream.update(value)
    assert out["ac"] == pytest.approx(100.0)  # the 10s have left the 5-minute history
    assert stream.is_warm


def test_is_warm_only_after_a_full_window():
    stream = StreamingDisaggregator(AverageOfWindow())
    for _ in range(4):
        stream.update(50.0)
    assert not stream.is_warm
    stream.update(50.0)
    assert stream.is_warm


def test_missing_minute_gives_nan_and_keeps_going():
    stream = StreamingDisaggregator(MockDisaggregator())
    stream.update(500.0)
    out = stream.update(None)
    assert all(np.isnan(v) for v in out.values())
    assert stream.update(700.0)["ac"] == pytest.approx(700.0 * 0.55)


def test_reset_clears_the_history():
    stream = StreamingDisaggregator(AverageOfWindow())
    for _ in range(5):
        stream.update(1000.0)
    stream.reset()
    assert not stream.is_warm
    assert stream.update(10.0)["ac"] == pytest.approx(10.0)
