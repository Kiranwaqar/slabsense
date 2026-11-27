"""Checks the sample file and the dataset audit helper."""
from pathlib import Path

import pandas as pd

from data.audit_dataset import audit

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "h01_30days.csv"


def test_sample_has_expected_shape_and_columns():
    df = pd.read_csv(SAMPLE)
    assert list(df.columns) == ["ts", "house", "aggregate_w", "ac_w", "fridge_w", "other_w"]
    assert len(df) == 30 * 24 * 60
    assert (df[["aggregate_w", "ac_w", "fridge_w", "other_w"]] >= 0).all().all()


def test_sample_aggregate_matches_sum_of_parts():
    df = pd.read_csv(SAMPLE)
    gap = (df["aggregate_w"] - df[["ac_w", "fridge_w", "other_w"]].sum(axis=1)).abs()
    assert gap.mean() < 5  # only small measurement noise


def test_audit_reports_columns(tmp_path):
    (tmp_path / "a.csv").write_text("timestamp,ac_kw,fridge_kw\n2026-01-01 00:00:00,1.0,0.1\n2026-01-01 00:01:00,1.1,0.0\n")
    (tmp_path / "b.csv").write_text("timestamp,ac_kw\n2026-01-01 00:00:00,0.0\n2026-01-01 00:01:00,0.0\n")
    results, coverage, with_data = audit(tmp_path, full=True)
    assert len(results) == 2
    assert coverage["ac_kw"] == 2 and coverage["fridge_kw"] == 1
    assert with_data["ac_kw"] == 1  # file b has only zeros in ac_kw
