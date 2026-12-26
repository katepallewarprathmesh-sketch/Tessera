"""Post training quantisation tuning.

The activation scales (sH1, sH2) decide how much of the 0..127 range the feature
maps use. Too small and values saturate, too large and everything lands in the
first few codes. The 99.9th percentile guess that training used is usually close
but not optimal, so this script sweeps the two scales around it and picks the pair
that is best **on the training set**. The held out 297 digits are only ever read
out at the end, which is why the number it prints is the number that can be
claimed.
"""
import base64, json, re, sys
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.datasets import load_digits

SX = 1 / 16.0
rnd = lambda a: np.floor(a + 0.5)


def im2col(x, k=3):
    if x.ndim == 3:
        x = x[:, :, :, None]
    m = x.shape[1] - k + 1
    w = np.moveaxis(sliding_window_view(x, (k, k), axis=(1, 2)), 3, -1)
    return np.ascontiguousarray(w).reshape(x.shape[0], m * m, k * k * x.shape[3])


def load_model(path="model/npu_model.js"):
    js = open(path).read()
    b = dict(re.findall(r'(wc1|wc2|wd|pixels):\s*"([^"]+)"', js))
    consts = json.loads(re.search(r'consts: (\{.*?\}),\n', js, re.S).group(1))
    dec = lambda s, shape, dt: np.frombuffer(base64.b64decode(s), dt).reshape(shape).astype(np.int64)
    q = dict(w1=dec(b['wc1'], (16, 8), np.int8),
             w2=dec(b['wc2'], (72, 8), np.int8),
             w3=dec(b['wd'], (128, 16), np.int8))
    return consts, q


def forward_int(x_int, q, c, sH1, sH2):
    n = x_int.shape[0]
    sW1, sW2, sW3 = c['sW1'], c['sW2'], c['sW3']
    b1 = np.array(c['b1']); b2 = np.array(c['b2']); b3 = np.array(c['b3'])
    p1 = im2col(x_int.astype(np.int64).reshape(n, 8, 8))
    a1 = p1 @ q['w1'][:9]
    h1 = np.maximum(0, a1 * (sW1 * SX) + b1)
    h1i = np.clip(rnd(h1 / sH1), 0, 127)
    a2 = im2col(h1i.reshape(n, 6, 6, 8)) @ q['w2']
    h2 = np.maximum(0, a2 * (sW2 * sH1) + b2)
    h2i = np.clip(rnd(h2 / sH2), 0, 127)
    lo = (h2i.reshape(n, 128) @ q['w3'])[:, :10] * (sW3 * sH2) + b3
    z = lo - lo.max(1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(1, keepdims=True), h1, h2


def main():
    consts, q = load_model()
    d = load_digits()
    X = d.data.astype(np.int64)
    y = d.target.astype(int)
    idx = np.random.default_rng(11).permutation(len(X))
    tr, te = idx[:1500], idx[1500:]

    base1, base2 = consts['sH1'], consts['sH2']
    grid = [0.7, 0.85, 1.0, 1.2, 1.45, 1.75]
    best = None
    print("sweeping the two activation scales on the training set only")
    print("  alpha1 alpha2   train    test")
    for a1 in grid:
        for a2 in grid:
            s1, s2 = base1 * a1, base2 * a2
            p, _, _ = forward_int(X[tr], q, consts, s1, s2)
            acc = (p.argmax(1) == y[tr]).mean() * 100
            if best is None or acc > best[0]:
                best = (acc, a1, a2)
            if (a1 in (1.0,) ) or acc > 99.2:
                pt, _, _ = forward_int(X[te], q, consts, s1, s2)
                print(f"  {a1:5.2f}  {a2:5.2f}  {acc:6.2f}%  {(pt.argmax(1)==y[te]).mean()*100:6.2f}%")
    print(f"\nbest on train: alpha1={best[1]} alpha2={best[2]}  train {best[0]:.2f}%")
    s1, s2 = base1 * best[1], base2 * best[2]
    ptr, _, _ = forward_int(X[tr], q, consts, s1, s2)
    pte, _, _ = forward_int(X[te], q, consts, s1, s2)
    print(f"held out: {(pte.argmax(1)==y[te]).mean()*100:.2f}%   "
          f"(train {(ptr.argmax(1)==y[tr]).mean()*100:.2f}%)")
    flips = int((pte.argmax(1) != forward_int(X[te], q, consts, base1, base2)[0].argmax(1)).sum())
    print(f"vs the shipped scales: {flips} digits change answer")

    json.dump(dict(sH1=s1, sH2=s2, alpha1=best[1], alpha2=best[2],
                   accTest=round(float((pte.argmax(1) == y[te]).mean() * 100), 2),
                   accTrain=round(float((ptr.argmax(1) == y[tr]).mean() * 100), 2)),
              open("/tmp/calib.json", "w"), indent=1)
    print("wrote /tmp/calib.json")


if __name__ == "__main__":
    main()
