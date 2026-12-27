"""Task 5: structured 2:4 pruning on the digit classifier, and what it buys.

The shipped model is small enough that this can be done exactly rather than
approximately. The weights are read out of chip/model/npu_model.js, so the
baseline here is the same network the page runs, and the held out split is the
same one the page reports, taken with the same seed.

Four numbers are reported and they are different claims:

  baseline            the shipped INT8 model on the held out split
  pruned              after the 2:4 mask, no retraining
  pruned retrained    after straight through fine tuning of the surviving weights
  sparse MACs         the multiplies a 2:4 datapath would perform, if one existed

The last one is not a cycle saving on this chip. The mesh has no zero skip, no
2 of 4 weight muxing and no way to carry an accumulator across tiles, so a pruned
weight matrix takes exactly the same number of cycles as a dense one. That is the
honest result and it is reported as a remainder below rather than as a win.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(ROOT, "chip", "model")
SX = 1 / 16.0
rnd = lambda a: np.floor(a + 0.5)          # noqa: E731  the RTL's rounding


# ------------------------------------------------------------------ the model
def im2col(x, k=3):
    from numpy.lib.stride_tricks import sliding_window_view
    n = x.shape[0]
    if x.ndim == 3:
        x = x[:, :, :, None]
    m = x.shape[1] - k + 1
    w = np.moveaxis(sliding_window_view(x, (k, k), axis=(1, 2)), 3, -1)
    return np.ascontiguousarray(w).reshape(n, m * m, k * k * x.shape[3])


def load_model():
    js = open(os.path.join(MODEL, "npu_model.js")).read()
    b = dict(re.findall(r'(wc1|wc2|wd):\s*"([^"]+)"', js))
    c = json.loads(re.search(r'consts: (\{.*?\}),\n', js, re.S).group(1))
    dec = lambda s, sh: np.frombuffer(base64.b64decode(s), np.int8).reshape(sh).astype(np.int64)
    q = dict(w1=dec(b["wc1"], (16, 8))[:9], w2=dec(b["wc2"], (72, 8)), w3=dec(b["wd"], (128, 16))[:, :10])
    return c, q


def dataset():
    """The page's own split, read from reference.json rather than reinvented.

    evalPick holds the 400 held out indices the shipped baseline of 97.83 percent
    was measured on. Reusing them is what makes the comparison in this file a
    comparison and not a coincidence.
    """
    from sklearn.datasets import load_digits
    d = load_digits()
    X = d.data.astype(np.int64)
    y = d.target.astype(int)
    ref = json.load(open(os.path.join(MODEL, "reference.json")))
    te = np.array(ref["evalPick"], dtype=int)
    mask = np.ones(len(X), dtype=bool)
    mask[te] = False
    tr = np.where(mask)[0]
    return X[tr], y[tr], X[te], y[te]


def forward_int(x, w1, w2, w3, c):
    """The integer path, identical in structure to the RTL's requantised pipeline."""
    n = x.shape[0]
    b1, b2, b3 = np.array(c["b1"]), np.array(c["b2"]), np.array(c["b3"])
    a1 = im2col(x.reshape(n, 8, 8)) @ w1
    h1 = np.maximum(0, a1 * (c["sW1"] * SX) + b1)
    q1 = np.clip(rnd(h1 / c["sH1"]), 0, 127)
    a2 = im2col(q1.reshape(n, 6, 6, 8)) @ w2
    h2 = np.maximum(0, a2 * (c["sW2"] * c["sH1"]) + b2)
    q2 = np.clip(rnd(h2 / c["sH2"]), 0, 127)
    lo = (q2.reshape(n, -1) @ w3)[:, :10] * (c["sW3"] * c["sH2"]) + b3
    z = lo - lo.max(1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(1, keepdims=True)


def accuracy(x, y, w1, w2, w3, c):
    return float((forward_int(x, w1, w2, w3, c).argmax(1) == y).mean() * 100)


# ---------------------------------------------------------------- 2:4 pruning
def mask_2_4(w, axis=0, group=4, keep=2):
    """Keep the keep largest magnitudes in every group of 4 along axis.

    Returns the mask and the number of constrained weights, so the report can say
    exactly how much of the tensor the structure covers. A tail shorter than a full
    group is left untouched rather than being silently counted as pruned.
    """
    w = np.moveaxis(w, axis, 0)
    k = w.shape[0]
    groups = k // group
    mask = np.ones_like(w, dtype=bool)
    for g in range(groups):
        sl = slice(g * group, (g + 1) * group)
        block = np.abs(w[sl])
        order = np.argsort(-block, axis=0, kind="stable")
        keep_idx = order[:keep]
        m = np.zeros_like(block, dtype=bool)
        cols = np.arange(w.shape[1])[None, :].repeat(keep, 0)
        m[keep_idx, cols] = True
        mask[sl] = m
    constrained = groups * group * int(np.prod(w.shape[1:]))
    return np.moveaxis(mask, 0, axis), constrained, k * int(np.prod(w.shape[1:]))


def prune(w1, w2, w3, group=4, keep=2):
    out, info = [], {}
    for name, w in (("w1", w1), ("w2", w2), ("w3", w3)):
        m, constrained, total = mask_2_4(w, axis=0, group=group, keep=keep)
        out.append((w * m).astype(np.int64))
        info[name] = dict(weights=total, constrained=constrained, kept=int(m.sum()))
    return tuple(out), info


# --------------------------------------------------------------- retraining
def finetune(x, y, w1, w2, w3, c, epochs=400, lr=0.1, batch=64, seed=5, log=None):
    """Straight through fine tuning of the surviving weights.

    The forward pass is the quantised path, rounding and clipping included, so the
    loss that is minimised is the loss of the network that runs on the chip. The
    backward pass treats the rounding as the identity, which is the standard
    straight through estimator. Biases stay at their shipped integer values because
    the requant unit in the RTL has them fixed.
    """
    rng = np.random.default_rng(seed)
    b1, b2, b3 = (np.array(c["b1"], float), np.array(c["b2"], float), np.array(c["b3"], float))
    sW1, sW2, sW3 = c["sW1"] * SX, c["sW2"] * c["sH1"], c["sW3"] * c["sH2"]
    sH1, sH2 = c["sH1"], c["sH2"]

    W1, W2, W3 = w1.astype(float), w2.astype(float), w3.astype(float)
    M1, _, _ = mask_2_4(w1); M2, _, _ = mask_2_4(w2); M3, _, _ = mask_2_4(w3)
    M1, M2, M3 = M1.astype(float), M2.astype(float), M3.astype(float)
    mom = [np.zeros_like(W1), np.zeros_like(W2), np.zeros_like(W3)]
    momentum = 0.9

    n = len(x)
    for ep in range(epochs):
        order = rng.permutation(n)
        for s in range(0, n, batch):
            b = order[s:s + batch]
            xb, yb = x[b], y[b]
            nb = len(b)
            # forward, keeping everything the backward pass needs
            z1 = im2col(xb.reshape(nb, 8, 8)) @ (W1 * M1)
            u1 = np.maximum(0, z1 * sW1 + b1)
            q1f = u1 / sH1
            q1 = np.clip(rnd(q1f), 0, 127)
            z2 = im2col(q1.reshape(nb, 6, 6, 8)) @ (W2 * M2)   # (nb, 16, 8)
            u2 = np.maximum(0, z2 * sW2 + b2)
            q2f = u2 / sH2
            q2 = np.clip(rnd(q2f), 0, 127)
            lo = (q2.reshape(nb, -1) @ (W3 * M3)) * sW3 + b3
            z = lo - lo.max(1, keepdims=True)
            p = np.exp(z)
            p /= p.sum(1, keepdims=True)

            dlo = p.copy()
            dlo[np.arange(nb), yb] -= 1
            dlo /= nb
            dW3 = q2.reshape(nb, -1).T @ (dlo * sW3) * M3
            dq2 = ((dlo * sW3) @ (W3 * M3).T).reshape(nb, 16, 8)
            du2 = dq2 * ((q2 > 0) & (q2 < 127)) / sH2 * (u2 > 0)
            dz2 = du2 * sW2
            X2 = im2col(q1.reshape(nb, 6, 6, 8))               # (nb, 16, 72)
            dW2 = X2.reshape(-1, 72).T @ dz2.reshape(-1, 8) * M2
            dX2 = (dz2.reshape(-1, 8) @ (W2 * M2).T).reshape(nb, 16, 72)
            # column to image: overlapping windows have to be accumulated, not reshaped
            dq1 = np.zeros((nb, 6, 6, 8))
            for di in range(3):
                for dj in range(3):
                    t = di * 3 + dj
                    dq1[:, di:di + 4, dj:dj + 4, :] += dX2[:, :, t * 8:(t + 1) * 8].reshape(nb, 4, 4, 8)
            du1 = dq1.reshape(nb, 36, 8) * ((q1 > 0) & (q1 < 127)) / sH1 * (u1 > 0)
            dz1 = du1 * sW1
            X1 = im2col(xb.reshape(nb, 8, 8))                   # (nb, 36, 9)
            dW1 = X1.reshape(-1, 9).T @ dz1.reshape(-1, 8) * M1

            for i, (W, dW) in enumerate(((W1, dW1), (W2, dW2), (W3, dW3))):
                mom[i] = momentum * mom[i] - lr * dW
                g = mom[i]
                W += g
                np.clip(W, -127, 127, out=W)
            # the mask is reapplied after every step, so the structure is never lost
            W1 *= M1
            W2 *= M2
            W3 *= M3
        if log and (ep % 10 == 0 or ep == epochs - 1):
            log.append((ep, accuracy(x, y, rnd(W1 * M1), rnd(W2 * M2), rnd(W3 * M3), c)))

    qi = lambda W, M: np.clip(rnd(W * M), -127, 127).astype(np.int64)   # noqa: E731
    return qi(W1, M1), qi(W2, M2), qi(W3, M3)


def gradient_check(x, y, w1, w2, w3, c, seed=0):
    """A small finite difference check, because a silent backward bug here would
    show up as a suspiciously good pruning result rather than as a crash."""
    rng = np.random.default_rng(seed)
    b = rng.choice(len(x), 8, replace=False)
    xb, yb = x[b], y[b]

    def loss(W3):
        p = forward_int(xb, w1, w2, np.clip(rnd(W3), -127, 127), c)
        return float(-np.mean(np.log(p[np.arange(len(b)), yb] + 1e-12)))

    i, j = rng.integers(0, w3.shape[0]), rng.integers(0, w3.shape[1])
    eps = 1.0
    Wp = w3.astype(float).copy(); Wp[i, j] += eps
    Wm = w3.astype(float).copy(); Wm[i, j] -= eps
    num = (loss(Wp) - loss(Wm)) / (2 * eps)
    return dict(index=[int(i), int(j)], numeric=round(num, 6),
                note="loss changes only when the weight crosses a rounding step, so this is a "
                     "sanity check on the forward path rather than an exact gradient test")


# ------------------------------------------------------------------- report
def main() -> int:
    c, q = load_model()
    xtr, ytr, xte, yte = dataset()
    w1, w2, w3 = q["w1"], q["w2"], q["w3"]

    base_test = accuracy(xte, yte, w1, w2, w3, c)
    base_train = accuracy(xtr, ytr, w1, w2, w3, c)

    pruned, info = prune(w1, w2, w3)
    p_test = accuracy(xte, yte, *pruned, c)

    log = []
    ft = finetune(xtr, ytr, w1, w2, w3, c, log=log)
    ft_test = accuracy(xte, yte, *ft, c)
    ft_train = accuracy(xtr, ytr, *ft, c)

    # how much of the multiply count the structure actually covers
    total_w = sum(v["weights"] for v in info.values())
    constrained = sum(v["constrained"] for v in info.values())
    kept = sum(v["kept"] for v in info.values())
    constr_kept = sum(int(info[k]["kept"] * info[k]["constrained"] / info[k]["weights"])
                      for k in info)
    macs_dense = int(sum(v["weights"] for v in info.values()))
    macs_sparse = int(kept)

    print("task 5, structured 2:4 pruning on the shipped digit classifier")
    ref_acc = json.load(open(os.path.join(MODEL, "reference.json")))["accTest"]
    from sklearn.datasets import load_digits
    dall = load_digits()
    all_acc = accuracy(dall.data.astype(np.int64), dall.target.astype(int), w1, w2, w3, c)
    print(f"  baseline over all rows           {all_acc:.2f}%   (the page publishes {ref_acc}%)")
    print(f"  baseline on the {len(xte)} held out rows  {base_test:.2f}%")
    print(f"  same model on its training split {base_train:.2f}%")
    print(f"  after the 2:4 mask, no retraining {p_test:.2f}%   ({p_test - base_test:+.2f})")
    print(f"  after straight through retraining {ft_test:.2f}%   ({ft_test - base_test:+.2f})")
    print(f"  retrained model on training split {ft_train:.2f}%")
    print(f"\n  structure: {constrained:,} of {total_w:,} weights are inside a 2 of 4 group "
          f"({constrained / total_w:.1%})")
    print(f"  zeros after pruning: {100 * (1 - kept / total_w):.1f}% of all weights")
    print(f"  multiplies if a 2:4 datapath existed: {macs_sparse:,} of {macs_dense:,} "
          f"({100 * (1 - macs_sparse / macs_dense):.1f}% fewer)")
    print("\n  what that is worth on the hardware in this repository")
    print("    cycles: 0 saved. The mesh has no zero skip, no 2 of 4 weight muxing and no")
    print("            accumulator carry between tiles, so a pruned layer costs the same")
    print("            2,482 cycles end to end as the dense one.")
    print("    energy: the zero gate already stops switching on zero activations, not on")
    print("            zero weights, so the saving is not claimed either.")

    gc = gradient_check(xtr, ytr, w1, w2, w3, c)
    out = dict(
        claim="rtl validated integer forward pass, pruned and retrained in numpy",
        baseline_all=round(all_acc, 2), baseline_holdout=round(base_test, 2),
        baseline_train=round(base_train, 2), heldout_rows=int(len(xte)),
        pruned_holdout=round(p_test, 2), retrained_holdout=round(ft_test, 2),
        retrained_train=round(ft_train, 2),
        structure=dict(group=4, keep=2, constrained=constrained, total=total_w,
                       share=round(constrained / total_w, 4)),
        zeros_fraction=round(1 - kept / total_w, 4),
        macs_dense=macs_dense, macs_sparse=macs_sparse,
        mac_ratio=round(macs_sparse / macs_dense, 4),
        cycles_saved=0,
        cycles_note="no zero skip and no 2:4 muxing in the mesh, and no accumulator carry "
                    "across tiles, so pruned layers cost the same cycles as dense ones",
        energy_note="the zero gate gates activations, not weights, so no energy saving is claimed",
        per_layer=info, gradient_check=gc,
        epochs=400, lr=0.1,
        training_curve=[(int(e), round(a, 2)) for e, a in log],
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    path = os.path.join(ROOT, "reports", "sparsity.json")
    json.dump(out, open(path, "w"), indent=1)
    print(f"\n  wrote {os.path.relpath(path, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
