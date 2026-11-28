"""The CNN disaggregator (Member 1): a sequence-to-point convolutional network in PyTorch.

Input: the last `window` minutes of whole-house power (watts), as two channels (see windows.make_inputs).
Output for every target appliance (ac, fridge, water_pump) at the target minute:
  - an on-state power estimate (regression), trained with an L1 loss only on the minutes where the appliance is
    really on, so that it learns how much power the appliance draws when it runs, and
  - an on/off score (classification), trained with a weighted binary cross-entropy loss, so that rarely-on
    appliances are not simply predicted as "always off".
The final power is gated by the on/off decision: when "on" it is the on-state estimate (at least the on-threshold),
when "off" it is the appliance's typical off-state power learned from the training houses (config["off_w"]).
A house that has no channel for an appliance does not contribute to that appliance's loss.
(Checkpoints saved before this change have no "off_w" and keep the old gating rule.)

CNNDisaggregator wraps a trained model in the same interface as MockDisaggregator (nilm/api.py).
"""
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from nilm.baselines import _finish
from nilm.metrics import ON_THRESHOLD_W
from nilm.windows import augment_batch, make_inputs, window_view

BCE_WEIGHT = 0.2  # how much the on/off loss counts compared with the power loss
# ("conv", in channels, out channels, kernel) or ("pool",)
LAYERS = [("conv", 2, 32, 9), ("conv", 32, 32, 7), ("pool",), ("conv", 32, 64, 5), ("conv", 64, 64, 5)]


class Seq2PointCNN(nn.Module):
    def __init__(self, window=240, n_out=3):
        super().__init__()
        self.n_out = n_out
        layers, length, channels = [], window, 2
        for spec in LAYERS:
            if spec[0] == "conv":
                _, c_in, c_out, k = spec
                layers += [nn.Conv1d(c_in, c_out, k), nn.ReLU()]
                length -= k - 1
                channels = c_out
            else:
                layers.append(nn.MaxPool1d(2))
                length //= 2
        if length < 1:
            raise ValueError("window is too short for the convolution layers")
        self.features = nn.Sequential(*layers)
        self.head = nn.Sequential(nn.Flatten(), nn.Linear(channels * length, 256), nn.ReLU(), nn.Dropout(0.2), nn.Linear(256, 2 * n_out))

    def forward(self, x):  # x: (batch, 2, window) -> (batch, 2 * n_out): n_out powers, then n_out on/off scores
        return self.head(self.features(x))


def masked_l1(pred, target, mask):
    """Mean absolute error per appliance over the entries that exist, averaged over appliances that appear in the batch."""
    err = (pred - target).abs() * mask
    counts = mask.sum(0)
    per_app = err.sum(0) / counts.clamp(min=1)
    active = (counts > 0).sum().clamp(min=1)
    return per_app.sum() / active


def masked_bce(logits, on, mask, pos_weight):
    loss = F.binary_cross_entropy_with_logits(logits, on, reduction="none", pos_weight=pos_weight) * mask
    counts = mask.sum(0)
    per_app = loss.sum(0) / counts.clamp(min=1)
    active = (counts > 0).sum().clamp(min=1)
    return per_app.sum() / active


def _tensors(x, y, m, in_mean, in_std, scales, thr, device):
    xt = torch.from_numpy(make_inputs(x, in_mean, in_std))
    yt = torch.from_numpy((np.nan_to_num(y) / scales).astype(np.float32))
    mt = torch.from_numpy(m.astype(np.float32))
    ot = torch.from_numpy(((np.nan_to_num(y) >= thr) & m).astype(np.float32))
    return xt.to(device), yt.to(device), mt.to(device), ot.to(device)


@torch.no_grad()
def _evaluate(model, xt, yt, mt, ot, scales_t, pos_weight, off_t=None, chunk=4096):
    """Validation loss, per-appliance MAE in watts of the final gated power, and per-appliance on/off F1.
    off_t: off-state power per appliance in the same scaled units as yt (default 0)."""
    model.eval()
    n = yt.shape[1]
    off_t = torch.zeros(n, device=xt.device) if off_t is None else off_t
    err_sum, bce_sum, counts, tp, fp, fn = (torch.zeros(n, device=xt.device) for _ in range(6))
    for s in range(0, len(xt), chunk):
        out = model(xt[s : s + chunk])
        reg, logit = out[:, :n], out[:, n:]
        m, o = mt[s : s + chunk], ot[s : s + chunk]
        gated = torch.where(logit > 0, reg.clamp(min=0), off_t.expand_as(reg))
        err_sum += ((gated - yt[s : s + chunk]).abs() * m).sum(0)
        bce_sum += (F.binary_cross_entropy_with_logits(logit, o, reduction="none", pos_weight=pos_weight) * m).sum(0)
        counts += m.sum(0)
        pred_on = (logit > 0).float()
        tp += (pred_on * o * m).sum(0)
        fp += (pred_on * (1 - o) * m).sum(0)
        fn += ((1 - pred_on) * o * m).sum(0)
    c = counts.clamp(min=1)
    active = (counts > 0).sum().clamp(min=1)
    loss = float(((err_sum / c).sum() + BCE_WEIGHT * (bce_sum / c).sum()) / active)
    mae_w = (err_sum / c * scales_t).cpu().numpy()
    f1 = (2 * tp / (2 * tp + fp + fn).clamp(min=1)).cpu().numpy()
    return loss, mae_w, f1


@torch.no_grad()
def calibrate_on_bias(model, xv, mv, ov, chunk=4096):
    """For each appliance, the on/off decision offset (a value to subtract from the score) that gives the best F1 on the
    validation windows. Corrects a model that over- or under-predicts "on". 0 means no change."""
    model.eval()
    n = ov.shape[1]
    logits = torch.cat([model(xv[s : s + chunk])[:, n:] for s in range(0, len(xv), chunk)]).cpu().numpy()
    mask, on = mv.cpu().numpy() > 0, ov.cpu().numpy() > 0
    biases = []
    for j in range(n):
        best_b, best_f1 = 0.0, -1.0
        for b in sorted(np.linspace(-4, 4, 33), key=abs):  # prefer a small change when scores tie
            pred = logits[:, j] > b
            tp = float((pred & on[:, j] & mask[:, j]).sum())
            fp = float((pred & ~on[:, j] & mask[:, j]).sum())
            fn = float((~pred & on[:, j] & mask[:, j]).sum())
            f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0
            if f1 > best_f1 + 1e-9:
                best_f1, best_b = f1, float(b)
        biases.append(best_b)
    return biases


@torch.no_grad()
def calibrate_on_bias_mae(model, xv, yv, mv, scales, thr, off_w, chunk=4096):
    """Like calibrate_on_bias, but chooses for each appliance the decision offset that gives the lowest MAE (in watts) of the
    final gated power on the validation windows, instead of the best F1. A wrong "on" costs a whole on-state power in error, so
    this setting is more careful about switching an appliance on when the evidence is weak."""
    model.eval()
    n = yv.shape[1]
    outs = torch.cat([model(xv[s : s + chunk]) for s in range(0, len(xv), chunk)]).cpu().numpy()
    reg = np.clip(outs[:, :n] * scales, 0.0, None)
    logits = outs[:, n:]
    true_w = yv.cpu().numpy() * scales
    mask = mv.cpu().numpy() > 0
    on_power = np.maximum(reg, thr)
    biases = []
    for j in range(n):
        best_b, best_mae = 0.0, float("inf")
        for b in sorted(np.linspace(-4, 4, 33), key=abs):
            pred = np.where(logits[:, j] > b, on_power[:, j], off_w[j])
            mae = float(np.abs(pred - true_w[:, j])[mask[:, j]].mean()) if mask[:, j].any() else float("inf")
            if mae < best_mae - 1e-6:
                best_mae, best_b = mae, float(b)
        biases.append(best_b)
    return biases


def train(train_data, val_data, epochs=60, steps=300, batch=512, lr=1e-3, patience=15, seed=42, device=None, val_samples=40000, log=print, checkpoint_path=None, augment=False):
    """Train and return (model, config, log_rows). The returned model holds the weights of the best validation epoch.
    If checkpoint_path is given, the best model so far is saved there after every improving epoch.
    augment=True applies windows.augment_batch to every training batch."""
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    apps = train_data.apps
    n = len(apps)
    in_mean, in_std, out_scales = train_data.stats()
    scales = np.array([out_scales[a] for a in apps], dtype=np.float32)
    thr = np.array([ON_THRESHOLD_W[a] for a in apps], dtype=np.float32)
    scales_t = torch.from_numpy(scales).to(device)

    _, y0, m0 = train_data.batch(np.random.default_rng(seed + 2), 50000)
    rate = np.clip(((np.nan_to_num(y0) >= thr) & m0).sum(0) / np.maximum(m0.sum(0), 1), 0.01, 0.99)
    pos_weight = torch.from_numpy(np.clip((1 - rate) / rate, 1.0, 3.0).astype(np.float32)).to(device)
    y0 = np.nan_to_num(y0)
    off_w = np.zeros(n, dtype=np.float32)  # typical power of each appliance while it is off (for example a fridge's standby)
    for j in range(n):
        off_rows = m0[:, j] & (y0[:, j] < thr[j])
        if off_rows.any():
            off_w[j] = y0[off_rows, j].mean()
    off_t = torch.from_numpy(off_w / scales).to(device)

    model = Seq2PointCNN(train_data.window, n).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=4)
    xv, yv, mv, ov = _tensors(*val_data.batch(np.random.default_rng(seed + 1), val_samples), in_mean, in_std, scales, thr, device)

    config = {
        "window": int(train_data.window),
        "lookahead": int(train_data.lookahead),
        "apps": list(apps),
        "in_mean": in_mean,
        "in_std": in_std,
        "out_scales": {a: float(s) for a, s in out_scales.items()},
        "on_thresholds": {a: float(t) for a, t in zip(apps, thr)},
        "off_w": {a: float(v) for a, v in zip(apps, off_w)},
    }
    best_loss, best_state, bad, rows = float("inf"), None, 0, []
    for epoch in range(1, epochs + 1):
        model.train()
        total = 0.0
        for _ in range(steps):
            xb, yb, mb = train_data.batch(rng, batch)
            if augment:
                xb, yb = augment_batch(xb, yb, rng)
            xt, yt, mt, ot = _tensors(xb, yb, mb, in_mean, in_std, scales, thr, device)
            opt.zero_grad()
            out = model(xt)
            loss = masked_l1(out[:, :n], yt, mt * ot) + BCE_WEIGHT * masked_bce(out[:, n:], ot, mt, pos_weight)
            loss.backward()
            opt.step()
            total += loss.item()
        val_loss, val_mae, val_f1 = _evaluate(model, xv, yv, mv, ov, scales_t, pos_weight, off_t)
        sched.step(val_loss)
        row = {"epoch": epoch, "train_loss": total / steps, "val_loss": val_loss}
        row.update({f"val_mae_w_{a}": float(v) for a, v in zip(apps, val_mae)})
        row.update({f"val_f1_{a}": float(v) for a, v in zip(apps, val_f1)})
        rows.append(row)
        log(
            f"epoch {epoch:2d}  train {row['train_loss']:.4f}  val {val_loss:.4f}  MAE (W): "
            + ", ".join(f"{a} {v:.0f}" for a, v in zip(apps, val_mae))
            + "  F1: "
            + ", ".join(f"{a} {v:.2f}" for a, v in zip(apps, val_f1))
        )
        if val_loss < best_loss - 1e-4:
            best_loss, bad = val_loss, 0
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            if checkpoint_path:
                save_checkpoint(model, config, checkpoint_path)
        else:
            bad += 1
            if bad >= patience:
                log(f"no improvement for {patience} epochs, stopping")
                break
    model.load_state_dict(best_state)
    config["on_bias"] = calibrate_on_bias(model, xv, mv, ov)
    log("on/off decision offsets chosen on the validation windows: " + ", ".join(f"{a} {b:+.2f}" for a, b in zip(apps, config["on_bias"])))
    return model, config, rows


def save_checkpoint(model, config, path):
    torch.save({"state_dict": model.state_dict(), "config": config}, path)


class CNNDisaggregator:
    """Same interface as MockDisaggregator: appliances, window, predict(aggregate_w) -> {name: watts}.
    predict needs the last `window` minutes of history to be accurate for the final minute (earlier minutes are padded with zeros)."""

    def __init__(self, model, config, device="cpu"):
        self.config = config
        self.device = device
        self.model = model.to(device).eval()
        self.apps = list(config["apps"])
        self.appliances = self.apps + ["other"]
        self.window = config["window"]
        self.lookahead = config["lookahead"]
        self.scales = np.array([config["out_scales"][a] for a in self.apps], dtype=np.float32)
        self.thr = np.array([config["on_thresholds"][a] for a in self.apps], dtype=np.float32)
        self.bias = np.array(config.get("on_bias", [0.0] * len(self.apps)), dtype=np.float32)
        off = config.get("off_w")
        self.off_w = np.array([off[a] for a in self.apps], dtype=np.float32) if off else None

    @classmethod
    def load(cls, path, device="cpu"):
        ckpt = torch.load(path, map_location=device)
        cfg = ckpt["config"]
        model = Seq2PointCNN(cfg["window"], len(cfg["apps"]))
        model.load_state_dict(ckpt["state_dict"])
        return cls(model, cfg, device)

    @torch.no_grad()
    def _power(self, view, nan, batch=8192):
        """Power estimate (rows x appliances) for each window in `view`; rows flagged in `nan` are set to NaN."""
        n = len(self.apps)
        reg = np.empty((len(view), n), dtype=np.float32)
        score = np.empty((len(view), n), dtype=np.float32)
        mean, std = self.config["in_mean"], self.config["in_std"]
        for s in range(0, len(view), batch):
            xb = torch.from_numpy(make_inputs(view[s : s + batch], mean, std)).to(self.device)
            out = self.model(xb).cpu().numpy()
            reg[s : s + batch], score[s : s + batch] = out[:, :n], out[:, n:]
        reg = np.clip(reg * self.scales, 0.0, None)
        if self.off_w is not None:  # models trained with an on-state power head
            power = np.where(score > self.bias, np.maximum(reg, self.thr), self.off_w)
        else:  # older checkpoints
            power = np.where(score > self.bias, np.maximum(reg, self.thr), np.minimum(reg, 0.5 * self.thr))
        power[nan] = np.nan
        return power

    def predict(self, aggregate_w, batch=8192):
        x = np.asarray(aggregate_w, dtype=np.float32)
        nan = np.isnan(x)
        view = window_view(np.where(nan, 0.0, np.clip(x, 0.0, None)), self.window, self.lookahead)
        power = self._power(view, nan, batch)
        return _finish(x.astype(np.float64), {a: power[:, i].astype(np.float64) for i, a in enumerate(self.apps)})

    def predict_last(self, aggregate_w):
        """Only the newest minute, from the end of `aggregate_w` (the last `window` minutes are used). Returns {name: watts as float}.
        Much cheaper than predict(...)[-1] because only one window goes through the network. Needs lookahead 0."""
        if self.lookahead != 0:
            raise ValueError("predict_last needs a model with lookahead 0")
        x = np.asarray(aggregate_w, dtype=np.float32)[-self.window :]
        nan = np.isnan(x)
        view = window_view(np.where(nan, 0.0, np.clip(x, 0.0, None)), self.window, 0)[-1:]
        power = self._power(view, nan[-1:])
        out = _finish(x[-1:].astype(np.float64), {a: power[:, i].astype(np.float64) for i, a in enumerate(self.apps)})
        return {a: float(v[0]) for a, v in out.items()}
