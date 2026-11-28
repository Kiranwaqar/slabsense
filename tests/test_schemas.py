"""Checks that the example messages follow the schemas, and that bad messages are rejected.

Run from the repo root with:  pytest
"""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
NAMES = ["aggregate", "appliances", "summary", "alert", "command", "projection"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validator(name):
    schema = load(ROOT / "schemas" / f"{name}.schema.json")
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("name", NAMES)
def test_example_is_valid(name):
    example = load(ROOT / "schemas" / "examples" / f"{name}.json")
    errors = list(validator(name).iter_errors(example))
    assert errors == [], [e.message for e in errors]


def test_negative_power_is_rejected():
    bad = {"ts": "2026-06-01T14:03:00Z", "house": "h01", "p_w": -5}
    assert list(validator("aggregate").iter_errors(bad))


def test_missing_other_is_rejected():
    bad = {"ts": "2026-06-01T14:03:00Z", "house": "h01", "watts": {"ac": 1500.0}}
    assert list(validator("appliances").iter_errors(bad))


def test_unknown_field_is_rejected():
    bad = {"ts": "2026-06-01T14:03:00Z", "house": "h01", "p_w": 10, "extra": 1}
    assert list(validator("aggregate").iter_errors(bad))
