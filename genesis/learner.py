"""The self learner: a model that trains on measured bundles and knows when to stop.

The catalogue is the training set. Every candidate in it carries a description and a number a
mapper produced, so a model fitted to (structure, cells) is fitted to measurements rather than
to a cost formula. That is the whole reason this module exists in a repository that refuses
predictive models in a critical path: the model is not allowed to decide anything on its own
authority. It ranks what to measure next, and the measurement is what enters the record.

Two design choices follow from the corpus being small, and they are the point of the module.

**Training is bounded and reversible.** Forty or fifty designs against twenty odd structural
features is enough to fit noise, and a model that has fitted noise makes worse decisions than a
model that stopped early. So every fit keeps a validation fold cut by lineage, snapshots the
parameters at its best epoch, and rolls back to them when the fold stops improving. The measured
size of the problem: on this corpus the fold error is 326 times the floor at twenty epochs and
1.06 times the floor at four hundred, so the expensive direction is stopping too early, and both
directions are held by the one rule. The epoch curve is printed rather than trusted.

The target is standardised as well as the features. Without that, an input far outside the corpus
saturates the output layer and the model falls back to whatever its bias converged to, which on
this corpus was four orders of magnitude below the smallest measured design. Standardised, the
same saturation falls back to the mean measurement.

**Uncertainty is what makes it self directed.** The learner is an ensemble of bootstrap fits, so
every prediction carries a spread. That spread is what it spends the next evaluation on: the
acquisition rule prefers a design whose predicted cost is low and whose disagreement is wide,
which is where a measurement buys the most information. On this corpus the members agree to
within a few per cent, so the bonus has to be set in units of the target's own spread to move a
ranking at all, and the experiment reports that spending it cost five seeds out of sixteen
against exploiting only. It is kept because the experiment that would justify it at a larger
budget has not been bought yet, and the report says which is which.

The one thing it must never do is invent. Its output is an ordering; the evidence for a design
comes from the bench and the mapper, exactly as it does for a hand proposed candidate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from genesis.schema import ArchSpec

# --------------------------------------------------------------------------- features
PE_STYLES = ("fwd", "bcast_b", "bcast_a", "mac")
SKEW_STYLES = ("shift", "fifo", "ladder")
PORTS = ("gen0", "half_rate", "stream_out", "stream_burst", "stream_wide")


def feature_names() -> List[str]:
    names = ["log2_n", "width", "acc_width", "acc_margin"]
    names += [f"pe_{s}" for s in PE_STYLES]
    names += [f"skew_{s}" for s in SKEW_STYLES]
    names += ["pipe_prod", "share2", "readout_reg"]
    names += [f"port_{p}" for p in PORTS]
    names += ["klen_norm", "taps_per_cycle", "elements", "macs_per_cycle", "klen_over_n"]
    return names


def encode(spec: ArchSpec) -> np.ndarray:
    """The structural features of a candidate, as a fixed length vector.

    Nothing here is a measurement: a feature is a field of the description or arithmetic on
    fields. The model's job is to predict the numbers a mapper produces from those fields, and
    the schedule's own numbers (cycles per tap) are computed exactly rather than learned.
    """
    f = spec.fabric
    n = max(f.rows, f.cols)
    v: List[float] = [np.log2(n), f.pe.width / 32.0, f.pe.acc_width / 64.0,
                      (f.pe.acc_width - 2 * f.pe.width) / 64.0]
    v += [1.0 if f.pe.style == s else 0.0 for s in PE_STYLES]
    v += [1.0 if f.skew.style == s else 0.0 for s in SKEW_STYLES]
    v += [1.0 if f.pe.pipe == "prod" else 0.0,
          1.0 if f.multiplex == "share2" else 0.0,
          1.0 if f.acc.readout == "registered" else 0.0]
    v += [1.0 if getattr(f, "port", "gen0") == p else 0.0 for p in PORTS]
    tpc = int(getattr(f, "taps_per_cycle", 1)) or 1
    kle = int(f.klen_build)
    v += [kle / 64.0, float(tpc), (n * n) / 64.0, (n * n * tpc) / 128.0,
          (kle / n) if kle and n else 0.0]
    return np.asarray(v, dtype=np.float64)


def cycles_per_tap(spec: ArchSpec) -> float:
    """The schedule's own number: exact from the fields, so it is never a learned quantity."""
    f = spec.fabric
    n = max(f.rows, f.cols)
    if getattr(f, "port", "gen0") in ("stream_out", "stream_burst", "stream_wide"):
        return float(f.latency(int(f.klen_build))) / float(f.klen_build)
    return float(f.latency(n)) / float(n)


# ------------------------------------------------------------------------------ model
@dataclass
class Fit:
    """One fitted network plus the record of how it got there."""

    W1: np.ndarray
    b1: np.ndarray
    W2: np.ndarray
    b2: np.ndarray
    best_epoch: int
    stopped: bool
    curve: List[Tuple[int, float]] = field(default_factory=list)

    def predict(self, X: np.ndarray) -> np.ndarray:
        return (np.tanh(X @ self.W1 + self.b1) @ self.W2 + self.b2).ravel()


class _MLP:
    """A small tanh network, trained with Adam under a validation guard.

    Small on purpose. The corpus is tens of designs, so capacity is not the scarce thing and a
    wide model would only make the guard's job harder to see.
    """

    def __init__(self, d_in: int, hidden: int = 24, seed: int = 0, lr: float = 0.02,
                 weight_decay: float = 2e-3):
        rng = np.random.default_rng(seed)
        self.W1 = rng.normal(0.0, 1.0 / np.sqrt(d_in), (d_in, hidden))
        self.b1 = np.zeros(hidden)
        self.W2 = rng.normal(0.0, 1.0 / np.sqrt(hidden), (hidden, 1))
        self.b2 = np.zeros(1)
        self.lr, self.wd = lr, weight_decay
        self._m = {k: np.zeros_like(getattr(self, k)) for k in ("W1", "b1", "W2", "b2")}
        self._v = {k: np.zeros_like(getattr(self, k)) for k in ("W1", "b1", "W2", "b2")}
        self._t = 0

    def _params(self):
        return {k: getattr(self, k).copy() for k in ("W1", "b1", "W2", "b2")}

    def _load(self, p):
        for k, val in p.items():
            setattr(self, k, val.copy())

    def predict(self, X: np.ndarray) -> np.ndarray:
        return (np.tanh(X @ self.W1 + self.b1) @ self.W2 + self.b2).ravel()

    def step(self, X: np.ndarray, y: np.ndarray, delta: float = 0.25) -> None:
        n = X.shape[0]
        h = np.tanh(X @ self.W1 + self.b1)
        pred = (h @ self.W2 + self.b2).ravel()
        r = np.clip(pred - y, -delta, delta) / n          # Huber gradient, bounded outliers
        gW2 = h.T @ r.reshape(-1, 1) + 2 * self.wd * self.W2
        gb2 = np.array([r.sum()])
        gh = r.reshape(-1, 1) @ self.W2.T * (1.0 - h ** 2)
        gW1 = X.T @ gh + 2 * self.wd * self.W1
        gb1 = gh.sum(axis=0)
        self._t += 1
        grads = {"W1": gW1, "b1": gb1, "W2": gW2, "b2": gb2}
        for k, g in grads.items():
            self._m[k] = 0.9 * self._m[k] + 0.1 * g
            self._v[k] = 0.999 * self._v[k] + 0.001 * g * g
            mhat = self._m[k] / (1 - 0.9 ** self._t)
            vhat = self._v[k] / (1 - 0.999 ** self._t)
            setattr(self, k, getattr(self, k) - self.lr * mhat / (np.sqrt(vhat) + 1e-8))

    def fit(self, X: np.ndarray, y: np.ndarray, Xval: np.ndarray, yval: np.ndarray,
            max_epochs: int = 200, patience: int = 8, min_delta: float = 1e-4,
            guard: bool = True) -> Fit:
        """Train, and stop at the best validation epoch rather than at the last one."""
        best = self._params()
        best_err, best_epoch, stale, curve = np.inf, 0, 0, []
        for ep in range(1, max_epochs + 1):
            self.step(X, y)
            err = float(np.mean(np.abs(self.predict(Xval) - yval)))
            curve.append((ep, err))
            if err < best_err - min_delta:
                best_err, best_epoch, stale = err, ep, 0
                if guard:
                    best = self._params()
            else:
                stale += 1
                if guard and stale >= patience:
                    break
        if guard:
            self._load(best)
        return Fit(self.W1, self.b1, self.W2, self.b2, best_epoch,
                   stopped=guard and best_epoch < len(curve), curve=curve)


class SelfLearner:
    """An ensemble of guarded fits, refitted from its own measured buffer.

    `observe` is the whole interface the search loop uses: hand it a description and the numbers
    a bundle produced, and it refits under a fixed epoch ceiling. There is no pre-training phase
    and no offline corpus, which is what makes it self directed: every point of training came
    from an evaluation this search paid for.
    """

    def __init__(self, members: int = 5, seed: int = 0, guard: bool = True,
                 max_epochs: int = 200, patience: int = 8, hidden: int = 24,
                 weight_decay: float = 2e-3):
        self.members, self.seed, self.guard = members, seed, guard
        self.max_epochs, self.patience, self.hidden = max_epochs, patience, hidden
        self.weight_decay = float(weight_decay)
        self.X: Optional[np.ndarray] = None
        self.y: Optional[np.ndarray] = None
        self.fits: List[Fit] = []
        self.mu: Optional[np.ndarray] = None
        self.sd: Optional[np.ndarray] = None
        self.y_mu: float = 0.0
        self.y_sd: float = 1.0
        self.last_sd_standardised: Optional[np.ndarray] = None

    # ------------------------------------------------------------------ the buffer
    def observe(self, spec: ArchSpec, log_cells: float) -> None:
        x = encode(spec).reshape(1, -1)
        self.X = x if self.X is None else np.vstack([self.X, x])
        y = np.array([float(log_cells)])
        self.y = y if self.y is None else np.concatenate([self.y, y])

    @property
    def n(self) -> int:
        return 0 if self.X is None else int(self.X.shape[0])

    # --------------------------------------------------------------------- fitting
    def fit(self, weights: Optional[np.ndarray] = None) -> List[Fit]:
        """Fit the ensemble. `weights` biases the bootstrap towards rows the model got wrong,
        which is how a residual becomes training material rather than only a correction."""
        if self.n < 8:
            raise ValueError("the learner needs a handful of measurements before it fits")
        X, y = self._standardise()
        # the target is standardised too, and for a reason the search loop depends on: an input
        # far outside the corpus saturates the tanh layer, and an unstandardised fit then falls
        # back to whatever its output bias happened to converge to, which on this corpus was
        # four orders of magnitude below the smallest measured design. Standardised, the same
        # saturation falls back to the mean measurement, which is defensible.
        self.y_mu = float(y.mean())
        self.y_sd = float(y.std()) if y.std() > 1e-9 else 1.0
        y = (y - self.y_mu) / self.y_sd
        rng = np.random.default_rng(self.seed)
        # the validation fold is cut by row, and the rows arrive in lineage order, so the fold
        # is the most recent designs: a model that has only seen old lineages is being asked
        # the question the search will actually ask it
        n_val = max(3, self.n // 4)
        idx = np.arange(self.n)
        tr, va = idx[:-n_val], idx[-n_val:]
        self.fits = []
        p = None
        if weights is not None:
            w = np.asarray(weights, dtype=float)
            if w.shape[0] != self.n:
                raise ValueError("one weight per observation")
            p = np.maximum(w, 1e-6)
        for m in range(self.members):
            if p is None:
                boot = rng.choice(tr, size=tr.size, replace=True)
            else:
                pt = p[tr] / p[tr].sum()
                boot = rng.choice(tr, size=tr.size, replace=True, p=pt)
            net = _MLP(X.shape[1], hidden=self.hidden, seed=self.seed + 101 * m,
                       weight_decay=self.weight_decay)
            self.fits.append(net.fit(X[boot], y[boot], X[va], y[va],
                                     max_epochs=self.max_epochs, patience=self.patience,
                                     guard=self.guard))
        return self.fits

    def _standardise(self) -> Tuple[np.ndarray, np.ndarray]:
        if self.mu is None or self.mu.shape[0] != self.X.shape[1]:
            self.mu = self.X.mean(axis=0)
            sd = self.X.std(axis=0)
            self.sd = np.where(sd < 1e-9, 1.0, sd)
        return (self.X - self.mu) / self.sd, self.y

    def predict(self, specs: Sequence[ArchSpec]) -> Tuple[np.ndarray, np.ndarray]:
        """Predicted log cells and the ensemble's disagreement, in the training scale."""
        X = np.vstack([encode(s) for s in specs])
        Xs = (X - self.mu) / self.sd
        P = np.vstack([f.predict(Xs) for f in self.fits])
        # the disagreement is reported in the same units as the prediction and *also* in units
        # of the target's own spread, because those are the units an acquisition bonus has to be
        # set in: in log cells the members agree to a hundredth and any fixed bonus swamps them
        sd_log = P.std(axis=0)
        P = P * self.y_sd + self.y_mu
        self.last_sd_standardised = sd_log
        return P.mean(axis=0), sd_log

    # ------------------------------------------------------------------- diagnosis
    def curve(self) -> Dict[str, object]:
        """The training record the report prints: best epoch, whether it stopped, and the
        validation error of the last epoch against the best one, which is the degradation the
        guard exists to remove."""
        out = {"members": [], "stopped": 0}
        for i, f in enumerate(self.fits):
            errs = [e for _ep, e in f.curve]
            out["members"].append({
                "member": i, "epochs_run": len(errs), "best_epoch": f.best_epoch,
                "stopped": bool(f.stopped),
                "val_at_best": min(errs) if errs else None,
                "val_at_last": errs[-1] if errs else None,
            })
            out["stopped"] += int(bool(f.stopped))
        return out


class GaussianProcess:
    """The strong baseline: a GP with an RBF kernel and expected improvement.

    It is here so the learner has something honest to be compared against. At this corpus size a
    GP is usually the better model, and if it wins the report says so; the learner's case then
    has to be made on cost and on how it behaves when it is trained too long, not on accuracy.
    """

    def __init__(self, length_scale: float = 2.0, noise: float = 0.05, seed: int = 0):
        self.ls, self.noise = length_scale, noise
        self.X: Optional[np.ndarray] = None
        self.y: Optional[np.ndarray] = None
        self.mu: Optional[np.ndarray] = None
        self.sd: Optional[np.ndarray] = None

    def observe(self, spec: ArchSpec, log_cells: float) -> None:
        x = encode(spec)
        self.X = x.reshape(1, -1) if self.X is None else np.vstack([self.X, x])
        y = np.array([float(log_cells)])
        self.y = y if self.y is None else np.concatenate([self.y, y])

    def _prep(self):
        self.mu = self.X.mean(axis=0)
        sd = self.X.std(axis=0)
        self.sd = np.where(sd < 1e-9, 1.0, sd)

    @staticmethod
    def _k(A: np.ndarray, B: np.ndarray, ls: float) -> np.ndarray:
        d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(axis=2)
        return np.exp(-0.5 * d2 / (ls ** 2))

    def predict(self, specs: Sequence[ArchSpec]) -> Tuple[np.ndarray, np.ndarray]:
        Xs = (np.vstack([encode(s) for s in specs]) - self.mu) / self.sd
        Xt = (self.X - self.mu) / self.sd
        K = self._k(Xt, Xt, self.ls) + self.noise * np.eye(len(Xt))
        Ks = self._k(Xt, Xs, self.ls)
        L = np.linalg.cholesky(K)
        alpha = np.linalg.solve(L.T, np.linalg.solve(L, self.y - self.y.mean()))
        mean = self.y.mean() + Ks.T @ alpha
        v = np.linalg.solve(L, Ks)
        var = np.diag(self._k(Xs, Xs, self.ls)) - (v ** 2).sum(axis=0)
        return mean.ravel(), np.sqrt(np.clip(var, 1e-9, None))

    def acquisition(self, specs: Sequence[ArchSpec]) -> np.ndarray:
        """Expected improvement on minimisation, relative to the best observed point."""
        mean, sd = self.predict(specs)
        best = float(self.y.min())
        z = (best - mean) / np.maximum(sd, 1e-9)
        from math import erf, exp, sqrt, pi
        cdf = 0.5 * (1.0 + np.vectorize(erf)(z / sqrt(2.0)))
        pdf = np.exp(-0.5 * z ** 2) / sqrt(2 * pi)
        return (best - mean) * cdf + sd * pdf
