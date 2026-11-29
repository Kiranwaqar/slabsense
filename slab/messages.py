"""Check messages against schemas/ (docs/contracts.md) before they are published or after they are received."""
import json
from functools import lru_cache

from jsonschema import Draft202012Validator, FormatChecker

from slab.tariff import ROOT


@lru_cache(maxsize=None)
def validator(name):
    """Validator for schemas/{name}.schema.json, with date and date-time formats checked."""
    schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def errors(name, message):
    """List of error texts (empty if the message is valid)."""
    return [e.message for e in validator(name).iter_errors(message)]


def check(name, message):
    """Raise ValueError if the message does not follow its schema; return it otherwise."""
    problems = errors(name, message)
    if problems:
        raise ValueError(f"{name} message does not follow schemas/{name}.schema.json: {problems[0]}")
    return message
