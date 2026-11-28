"""Evaluation metrics (Member 1). Every result in the project is computed with this file.

All power values are in watts at 1-minute resolution (one row per minute).
Rows where either the true or the predicted value is missing (NaN) are ignored.

Metrics per appliance, per house:
  mae_w          mean absolute error in watts
  precision, recall, f1   on/off detection (an appliance is "on" at or above its threshold)
  kwh_true, kwh_pred, kwh_error   energy over the evaluated minutes; kwh_error = (pred - true) / true
Across houses (summarize_results): mean, spread (std) and median per appliance, and the share of houses
whose absolute kWh error is within 10 percent (the project target).

month_end_units_error compares monthly totals of two watt series (for example the real meter versus the
system's own output) month by month; Member 3 reuses it for the month-end units check.
"""
import numpy as np
import pandas as pd

# On/off thresholds in watts. These are starting values: check them against the data
# (for example plot one house) and change them here, in one place, if needed.
ON_THRESHOLD_W = {"ac": 150.0, "fridge": 50.0, "water_pump": 100.0, "other": 100.0}
APPLIANCES = ("ac", "fridge", "water_pump", "other")
STEP_MINUTES = 1.0
WITHIN_TARGET = 0.10


def channel_is_active(app, values):
    """False for a recorded channel that is effectively dead, so it is not used as a label.
    fridge: its 90th-percentile power must be at least 50 W (a fridge that never draws power is unplugged or unmetered).
    water_pump: its 99th percentile must reach 200 W and it must be on at least 1 percent of the minutes."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    if len(v) == 0:
        return False
    if app == "fridge":
        return bool(np.percentile(v, 90) >= 50.0)
    if app == "water_pump":
        return bool(np.percentile(v, 99) >= 200.0 and (v >= ON_THRESHOLD_W["water_pump"]).mean() >= 0.01)
    return True


def _masked(true, pred):
    t = np.asarray(true, dtype=float)
    p = np.asarray(pred, dtype=float)
    if t.shape != p.shape:
        raise ValueError(f"shapes differ: {t.shape} vs {p.shape}")
    keep = ~(np.isnan(t) | np.isnan(p))
    return t[keep], p[keep]


def mae_w(true, pred):
    t, p = _masked(true, pred)
    return float(np.mean(np.abs(t - p))) if len(t) else float("nan")


def on_off_scores(true, pred, threshold_w):
    """Return (precision, recall, f1). A value is NaN when it is undefined (for example no "on" minute at all)."""
    t, p = _masked(true, pred)
    true_on = t >= threshold_w
    pred_on = p >= threshold_w
    tp = int(np.sum(true_on & pred_on))
    fp = int(np.sum(~true_on & pred_on))
    fn = int(np.sum(true_on & ~pred_on))
    precision = tp / (tp + fp) if (tp + fp) else float("nan")
    recall = tp / (tp + fn) if (tp + fn) else float("nan")
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else float("nan")
    return precision, recall, f1


def kwh_scores(true, pred, step_minutes=STEP_MINUTES):
    """Energy in kWh over the evaluated minutes and the relative error (pred - true) / true."""
    t, p = _masked(true, pred)
    factor = step_minutes / 60.0 / 1000.0
    kwh_true = float(t.sum() * factor)
    kwh_pred = float(p.sum() * factor)
    error = (kwh_pred - kwh_true) / kwh_true if kwh_true > 0 else float("nan")
    return kwh_true, kwh_pred, error


def month_end_units_error(true_w, est_w, min_days=25, step_minutes=STEP_MINUTES):
    """Relative error of the monthly energy (units = kWh) per calendar month.

    true_w and est_w are pandas Series of watts with the same DatetimeIndex. Months with fewer than
    min_days of data are skipped. Returns a Series indexed by month: (estimated - true) / true.
    """
    frame = pd.DataFrame({"true": true_w, "est": est_w}).dropna()
    rows_needed = min_days * 24 * 60 / step_minutes
    factor = step_minutes / 60.0 / 1000.0
    out = {}
    for month, part in frame.groupby(frame.index.to_period("M")):
        if len(part) < rows_needed:
            continue
        kwh_true = part["true"].sum() * factor
        kwh_est = part["est"].sum() * factor
        if kwh_true > 0:
            out[month] = (kwh_est - kwh_true) / kwh_true
    return pd.Series(out, dtype=float)


def evaluate_house(house, true_df, pred_df, appliances=APPLIANCES, thresholds=None):
    """Score one house. true_df and pred_df have columns like ac_w, fridge_w, ... on the same index.
    Appliances missing from true_df (or all NaN there) are skipped. Returns a list of dict rows."""
    thresholds = {**ON_THRESHOLD_W, **(thresholds or {})}
    rows = []
    for app in appliances:
        col = f"{app}_w"
        if col not in true_df or col not in pred_df or true_df[col].notna().sum() == 0:
            continue
        true = true_df[col].to_numpy()
        pred = pred_df[col].to_numpy()
        precision, recall, f1 = on_off_scores(true, pred, thresholds[app])
        kwh_true, kwh_pred, kwh_error = kwh_scores(true, pred)
        rows.append(
            {
                "house": house,
                "appliance": app,
                "mae_w": mae_w(true, pred),
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "kwh_true": kwh_true,
                "kwh_pred": kwh_pred,
                "kwh_error": kwh_error,
            }
        )
    return rows


def summarize_results(rows):
    """Turn per-house rows into one row per appliance: mean, spread and median across houses."""
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame()
    out = []
    for app, g in df.groupby("appliance", sort=False):
        abs_err = g["kwh_error"].abs()
        out.append(
            {
                "appliance": app,
                "n_houses": int(g["house"].nunique()),
                "mae_w_mean": g["mae_w"].mean(),
                "mae_w_std": g["mae_w"].std(ddof=0),
                "f1_mean": g["f1"].mean(),
                "f1_std": g["f1"].std(ddof=0),
                "kwh_abs_error_mean": abs_err.mean(),
                "kwh_abs_error_median": abs_err.median(),
                "share_within_10pct": float((abs_err.dropna() <= WITHIN_TARGET).mean()) if abs_err.notna().any() else float("nan"),
            }
        )
    return pd.DataFrame(out)
