"""Turns house time series into training windows for the CNN (no PyTorch needed here).

A window is `window` consecutive minutes of the whole-house power. The model predicts every appliance's power
at one target minute:
  lookahead = 0   the target is the LAST minute of the window (uses only the past, so the edge service can answer
                  immediately; this is the default)
  lookahead = k   the target is k minutes before the end of the window (more context, but the answer is k minutes late)

WindowData keeps all training houses in one long array. Windows that cross a gap (missing minutes) are never used,
and houses are drawn with equal probability, so houses that have a fridge or water-pump channel are not drowned out
by the many houses that only have AC.
"""
import numpy as np


def window_view(series, window, lookahead=0):
    """Return a (len(series), window) read-only view; row i is the window whose target minute is i.
    Missing context at the edges is filled with zeros."""
    x = np.asarray(series, dtype=np.float32)
    back = window - 1 - lookahead
    padded = np.concatenate([np.zeros(back, np.float32), x, np.zeros(lookahead, np.float32)])
    return np.lib.stride_tricks.sliding_window_view(padded, window)


class WindowData:
    def __init__(self, frames, apps, window=120, lookahead=0):
        """frames: {house id: DataFrame with aggregate_w and <app>_w columns (NaN where unavailable)}."""
        if not 0 <= lookahead < window:
            raise ValueError("lookahead must be between 0 and window - 1")
        self.apps = list(apps)
        self.window = window
        self.lookahead = lookahead
        self.back = window - 1 - lookahead
        self.offsets = np.arange(window) - self.back
        self.valid, self.houses, self.skipped = [], [], []
        agg_parts, tgt_parts = [], []
        pad_a = np.full(window, np.nan, np.float32)
        pad_t = np.full((window, len(self.apps)), np.nan, np.float32)
        base = 0
        for house, df in frames.items():
            a = df["aggregate_w"].to_numpy(np.float32)
            t = np.stack(
                [df[f"{app}_w"].to_numpy(np.float32) if f"{app}_w" in df else np.full(len(df), np.nan, np.float32) for app in self.apps],
                axis=1,
            )
            idx = self._valid_positions(a, t)
            agg_parts += [a, pad_a]
            tgt_parts += [t, pad_t]
            if len(idx):
                self.valid.append(idx + base)
                self.houses.append(house)
            else:
                self.skipped.append(house)
            base += len(a) + window
        if not self.valid:
            raise ValueError("no usable windows in any house")
        self.agg = np.concatenate(agg_parts)
        self.tgt = np.concatenate(tgt_parts, axis=0)

    def _valid_positions(self, a, t):
        n = len(a)
        cum = np.concatenate([[0], np.cumsum(np.isnan(a).astype(np.int64))])
        i = np.arange(self.back, n - self.lookahead)
        if len(i) == 0:
            return i
        gaps = cum[i + self.lookahead + 1] - cum[i - self.back]
        has_target = (~np.isnan(t[i])).any(axis=1)
        return i[(gaps == 0) & has_target]

    def batch(self, rng, size):
        """Random windows, every house equally likely. Returns X (size, window), Y (size, apps) with NaN where the
        appliance is not available in that house, and the mask ~isnan(Y)."""
        houses = rng.integers(0, len(self.valid), size)
        idx = np.fromiter((self.valid[k][rng.integers(len(self.valid[k]))] for k in houses), dtype=np.int64, count=size)
        x = self.agg[idx[:, None] + self.offsets[None, :]]
        y = self.tgt[idx]
        return x, y, ~np.isnan(y)

    def stats(self):
        """Input mean/std and, per appliance, a scale (99th percentile of its power) used to normalise targets."""
        a = self.agg[~np.isnan(self.agg)]
        in_std = float(a.std())
        scales = {}
        for j, app in enumerate(self.apps):
            col = self.tgt[:, j]
            col = col[~np.isnan(col)]
            scales[app] = float(max(np.percentile(col, 99), 1.0)) if len(col) else 1.0
        return float(a.mean()), in_std if in_std > 0 else 1.0, scales


def make_inputs(x, in_mean, in_std):
    """Model input for a batch of windows x (N, window): two channels,
    0: the power normalised with the training mean and std,
    1: the power minus the lowest value in the window (removes the slowly changing always-on load), same scale.
    Returns float32 of shape (N, 2, window)."""
    x = np.asarray(x, dtype=np.float32)
    base = x.min(axis=1, keepdims=True)
    return np.stack([(x - in_mean) / in_std, (x - base) / in_std], axis=1).astype(np.float32)


def augment_batch(x, y, rng, scale_range=(0.7, 1.3), offset_max=400.0, offset_prob=0.5):
    """Training-only augmentation so the model copes with houses of different size and background load.
    - the whole window and the targets are multiplied by one random factor per sample (a bigger or smaller house)
    - with probability offset_prob, a constant background load of up to offset_max watts is added to the window
      only (extra unlabeled load), while the targets stay the same.
    NaN targets stay NaN."""
    n = len(x)
    scale = rng.uniform(scale_range[0], scale_range[1], (n, 1)).astype(np.float32)
    offset = (rng.uniform(0.0, offset_max, (n, 1)) * (rng.random((n, 1)) < offset_prob)).astype(np.float32)
    return x * scale + offset, y * scale
