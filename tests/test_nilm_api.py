"""Checks the fake model follows the Disaggregator interface and conserves energy."""
import numpy as np
import pytest

from nilm.api import Disaggregator, MockDisaggregator


def test_mock_follows_the_interface():
    assert isinstance(MockDisaggregator(), Disaggregator)


def test_output_has_every_appliance_and_same_length():
    model = MockDisaggregator()
    x = np.array([100.0, 2000.0, 0.0, 350.5])
    out = model.predict(x)
    assert set(out) == set(model.appliances)
    assert "other" in out
    assert all(len(v) == len(x) for v in out.values())


def test_parts_add_up_to_the_total():
    model = MockDisaggregator()
    x = np.random.default_rng(0).uniform(0, 3000, 500)
    out = model.predict(x)
    assert np.allclose(sum(out.values()), x)


def test_no_negative_power():
    out = MockDisaggregator().predict(np.array([-5.0, 10.0]))
    assert all((v >= 0).all() for v in out.values())


def test_bad_shares_are_rejected():
    with pytest.raises(ValueError):
        MockDisaggregator({"ac": 0.5, "other": 0.4})  # adds up to 0.9
    with pytest.raises(ValueError):
        MockDisaggregator({"ac": 1.0})  # no "other"
