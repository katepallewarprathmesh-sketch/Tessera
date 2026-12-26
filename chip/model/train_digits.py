#!/usr/bin/env python3
"""
train_digits.py -- train the 64-32-10 MLP that NPU-1 actually runs, then quantise it
to INT8 so it maps onto the systolic array, and export everything the browser needs.

  dataset : UCI / scikit-learn `digits` -- 1,797 real 8x8 handwritten digits (16 grey levels)
  model   : 64 -> 32 (ReLU) -> 10 (softmax), trained with Adam in plain numpy
  export  : INT8 weights (base64) + requantisation constants + test strips -> model.js

The integer inference path here is the *reference* for the JS implementation: same
rounding (floor(x+0.5)), same clamping, same double-precision scales.
"""
import base64, json, numpy as np
from sklearn.datasets import load_digits

RNG = np.random.default_rng(2024)


# ---------------------------------------------------------------- training
def train(X, y, hidden=32, epochs=4000, lr=0.004, wd=2e-4, seed=0):
    rng = np.random.default_rng(seed)
    n, d = X.shape
    W1 = rng.normal(0, np.sqrt(2.0 / d), (d, hidden))
    b1 = np.zeros(hidden)
    W2 = rng.normal(0, np.sqrt(2.0 / hidden), (hidden, 10))
    b2 = np.zeros(10)
    Y = np.eye(10)[y]
    m = [np.zeros_like(p) for p in (W1, b1, W2, b2)]
    v = [np.zeros_like(p) for p in (W1, b1, W2, b2)]
    b1_, b2_, eps = 0.9, 0.999, 1e-8
    for t in range(1, epochs + 1):
        h = np.maximum(0, X @ W1 + b1)
        z = h @ W2 + b2
        z -= z.max(1, keepdims=True)
        p = np.exp(z); p /= p.sum(1, keepdims=True)
        g = (p - Y) / n
        gW2 = h.T @ g + wd * W2
        gb2 = g.sum(0)
        gh = g @ W2.T
        gh[h <= 0] = 0
        gW1 = X.T @ gh + wd * W1
        gb1 = gh.sum(0)
        for i, (par, gr) in enumerate(zip((W1, b1, W2, b2), (gW1, gb1, gW2, gb2))):
            m[i] = b1_ * m[i] + (1 - b1_) * gr
            v[i] = b2_ * v[i] + (1 - b2_) * gr * gr
            mh = m[i] / (1 - b1_ ** t)
            vh = v[i] / (1 - b2_ ** t)
            par -= lr * mh / (np.sqrt(vh) + eps)
        if t % 1000 == 0:
            print(f"  epoch {t:5d}  loss {-np.log(p[np.arange(n), y] + 1e-12).mean():.4f}"
                  f"  acc {(p.argmax(1) == y).mean()*100:.2f}%")
    return W1, b1, W2, b2


# ------------------------------------------------------------- float path
def forward_f32(x, W1, b1, W2, b2):
    h = np.maximum(0, x @ W1 + b1)
    z = h @ W2 + b2
    z -= z.max(1, keepdims=True)
    p = np.exp(z); p /= p.sum(1, keepdims=True)
    return h, z, p


# ----------------------------------------------------------- integer path
def rnd(a):
    return np.floor(a + 0.5)


def quantise(W, name):
    s = np.abs(W).max() / 127.0
    q = np.clip(rnd(W / s), -127, 127).astype(np.int8)
    err = np.abs(q.astype(np.float64) * s - W).max()
    print(f"  {name}: scale {s:.6f}   max weight err {err:.5f}")
    return q, s


SX = 1.0 / 16.0        # input requantisation: raw pixel 0..16  ->  the 0..1 the model trained on


def forward_int(x_int, q1, s1, b1, q2, s2, b2, s_h):
    """Bit-exact integer inference -- the JS port must match this."""
    acc1 = x_int.astype(np.int64) @ q1.astype(np.int64)          # systolic array
    h = acc1 * (s1 * SX) + b1                                    # requantise + bias
    h = np.maximum(0, h)                                         # ReLU
    h_int = np.clip(rnd(h / s_h), 0, 127).astype(np.int64)       # back to INT8
    acc2 = h_int @ q2.astype(np.int64)                           # second GEMM
    logits = acc2 * (s2 * s_h) + b2
    z = logits - logits.max(1, keepdims=True)
    p = np.exp(z); p /= p.sum(1, keepdims=True)
    return h_int, logits, p


def main():
    d = load_digits()
    X = d.data.astype(np.float64) / 16.0        # 8x8 pixels, 0..16 -> 0..1
    y = d.target.astype(int)

    # fixed split so the browser presets are stable
    idx = RNG.permutation(len(X))
    tr, te = idx[:1500], idx[1500:]
    print(f"training 64-32-10 on {len(tr)} samples ...")
    W1, b1, W2, b2 = train(X[tr], y[tr])

    h_tr, _, p_tr = forward_f32(X[tr], W1, b1, W2, b2)
    h_te, _, p_te = forward_f32(X[te], W1, b1, W2, b2)
    print(f"\nfloat32  train {(p_tr.argmax(1)==y[tr]).mean()*100:.2f}%   "
          f"test {(p_te.argmax(1)==y[te]).mean()*100:.2f}%")

    print("\nquantising to INT8 ...")
    q1, s1 = quantise(W1, "W1 (64x32)")
    q2, s2 = quantise(W2, "W2 (32x10)")
    s_h = float(h_tr.max() / 127.0)              # hidden activation scale
    print(f"  hidden scale {s_h:.6f}  (calibrated on the training set)")

    # integer path on the raw pixel grid (exactly what the browser feeds the array)
    x_all = d.data.astype(np.int64)              # 0..16, already an exact INT8
    _, _, pi = forward_int(x_all, q1, s1, b1, q2, s2, b2, s_h)
    print(f"\nint8     train {(pi[tr].argmax(1)==y[tr]).mean()*100:.2f}%   "
          f"test {(pi[te].argmax(1)==y[te]).mean()*100:.2f}%")

    # ---- how many test digits flip vs the float model?
    flips = np.where(pi[te].argmax(1) != p_te.argmax(1))[0]
    print(f"quantisation changed the top-1 answer on {len(flips)}/{len(te)} test digits")

    # ---- export -----------------------------------------------------------
    def b64(a):
        return base64.b64encode(np.ascontiguousarray(a).view(np.uint8).tobytes()).decode()

    # 6 preset strips of 8 test digits each, with their true labels
    strips, labels = [], []
    for s in range(6):
        pick = te[s * 8:(s + 1) * 8]
        strips.append(d.data[pick].astype(np.uint8).ravel())
        labels.append(y[pick])
    pixels = np.concatenate(strips)                          # 6*8*64 bytes, values 0..16

    # hidden activations for the "what the chip produced" panel are computed live in JS
    consts = dict(
        sW1=s1, sW2=s2, sH=s_h, sX=SX,
        b1=[round(float(v), 6) for v in b1],
        b2=[round(float(v), 6) for v in b2],
        accTest=float(f"{(pi[te].argmax(1)==y[te]).mean()*100:.2f}"),
        accFloat=float(f"{(p_te.argmax(1)==y[te]).mean()*100:.2f}"),
    )
    js = (
        "// generated by chip/model/train_digits.py -- do not edit\n"
        "const NPU_MODEL = {\n"
        f"  consts: {json.dumps(consts)},\n"
        f'  w1: "{b64(q1)}",   // 64x32 INT8\n'
        f'  w2: "{b64(q2)}",   // 32x10 INT8\n'
        f'  pixels: "{b64(pixels)}",  // 6 strips x 8 digits x 8x8, values 0..16\n'
        f"  labels: {json.dumps([l.tolist() for l in labels])},\n"
        "};\n"
    )
    open("model/npu_model.js", "w").write(js)
    print(f"\nwrote model/npu_model.js  ({len(js)/1024:.1f} KB)")

    # ---- sanity dump for the browser-side cross-check ---------------------
    sel = te[:16]
    _, _, p_sel = forward_int(x_all[sel], q1, s1, b1, q2, s2, b2, s_h)
    np.save("model/_crosscheck.npy", np.array([p_sel.argmax(1), p_sel.max(1).round(6)]))
    print("cross-check reference saved (16 test digits):")
    for k in range(16):
        print(f"   digit {y[sel[k]]} -> predicted {p_sel.argmax(1)[k]}  "
              f"conf {p_sel.max(1)[k]*100:5.1f}%")


if __name__ == "__main__":
    main()
