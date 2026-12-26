#!/usr/bin/env python3
"""
train_cnn.py -- the network NPU-1 runs now: a real convolutional net.

    8x8 pixels -> conv 3x3, 8 filters (ReLU) -> 6x6x8 feature maps -> dense 288->10 -> softmax

Both layers are matrix multiplies, so both map onto the 8x8 systolic array:
    conv  : im2col turns it into [288 x 9] @ [9 x 8]
    dense : [8 x 288] @ [288 x 10]

Exports INT8 weights + requantisation constants + test strips for the browser.
The integer path here is the reference the JS engine is checked against.
"""
import base64, json, numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.datasets import load_digits

RNG = np.random.default_rng(11)
SX = 1.0 / 16.0          # pixels are 0..16 ; the net trains on 0..1


# --------------------------------------------------------------------- model
def im2col(x):
    """x: (n,8,8) -> (n,36,9) : one row per output pixel, one col per kernel tap."""
    w = sliding_window_view(x, (3, 3), axis=(1, 2))       # (n,6,6,3,3)
    return w.reshape(x.shape[0], 36, 9)


def forward(x, W1, b1, W2, b2):
    patches = im2col(x)                                   # (n,36,9)
    conv = patches @ W1 + b1                              # (n,36,8)
    feat = np.maximum(0, conv).reshape(x.shape[0], 288)    # (n,288)
    logits = feat @ W2 + b2                               # (n,10)
    z = logits - logits.max(1, keepdims=True)
    p = np.exp(z)
    return feat, logits, p / p.sum(1, keepdims=True)


def augment(x, rng):
    """random +/-1 px shift, zero padded: the classic trick for small digit sets."""
    n = x.shape[0]
    pad = np.zeros((n, 10, 10))
    pad[:, 1:9, 1:9] = x
    out = np.empty_like(x)
    dy = rng.integers(0, 3, n)
    dx = rng.integers(0, 3, n)
    for a in range(3):
        for b in range(3):
            m = (dy == a) & (dx == b)
            if m.any():
                out[m] = pad[m][:, a:a + 8, b:b + 8]
    return out


def train(x, y, epochs=3000, lr=0.004, wd=3e-4, seed=0):
    rng = np.random.default_rng(seed)
    n = x.shape[0]
    W1 = rng.normal(0, np.sqrt(2 / 9), (9, 8))
    b1 = np.zeros(8)
    W2 = rng.normal(0, np.sqrt(2 / 288), (288, 10))
    b2 = np.zeros(10)
    P = [W1, b1, W2, b2]
    M = [np.zeros_like(p) for p in P]
    V = [np.zeros_like(p) for p in P]
    Y = np.eye(10)[y]
    b1m, b2m, eps = 0.9, 0.999, 1e-8
    for t in range(1, epochs + 1):
        xa = augment(x, rng)
        patches = im2col(xa)
        conv = patches @ W1 + b1
        relu = np.maximum(0, conv)
        feat = relu.reshape(n, 288)
        logits = feat @ W2 + b2
        z = logits - logits.max(1, keepdims=True)
        p = np.exp(z); p /= p.sum(1, keepdims=True)

        g = (p - Y) / n
        gW2 = feat.T @ g + wd * W2
        gb2 = g.sum(0)
        gf = (g @ W2.T).reshape(n, 36, 8)
        gf[conv <= 0] = 0
        gW1 = np.einsum('nkj,nki->ji', patches, gf) + wd * W1
        gb1 = gf.sum(axis=(0, 1))

        for i, (par, gr) in enumerate(zip(P, (gW1, gb1, gW2, gb2))):
            M[i] = b1m * M[i] + (1 - b1m) * gr
            V[i] = b2m * V[i] + (1 - b2m) * gr * gr
            par -= lr * (M[i] / (1 - b1m ** t)) / (np.sqrt(V[i] / (1 - b2m ** t)) + eps)
        if t % 500 == 0:
            acc = (p.argmax(1) == y).mean()
            print(f"  epoch {t:5d}  loss {-np.log(p[np.arange(n), y] + 1e-12).mean():.4f}"
                  f"  train acc {acc*100:.2f}%")
    return W1, b1, W2, b2


# ---------------------------------------------------------------- quantising
def rnd(a):
    return np.floor(a + 0.5)


def qz(w, name):
    s = np.abs(w).max() / 127.0
    q = np.clip(rnd(w / s), -127, 127).astype(np.int8)
    print(f"  {name}: scale {s:.6f}  max err {np.abs(q*s - w).max():.5f}")
    return q, s


CONV_PAD, DENSE_PAD = 16, 16          # kernel 9 -> 16 rows, classes 10 -> 16 cols


def pack_conv(W1):
    """(9,8) conv weights -> (16,8) GEMM operand, zero padded on k."""
    out = np.zeros((CONV_PAD, 8), np.int8)
    out[:9] = W1
    return out


def pack_dense(W2):
    out = np.zeros((288, DENSE_PAD), np.int8)
    out[:, :10] = W2
    return out


def forward_int(x_int, qc, sc, bc, qd, sd, bd, sH):
    """Bit exact integer inference. The JS port must match this."""
    n = x_int.shape[0]
    patches = im2col(x_int.astype(np.int64).reshape(n, 8, 8))
    pp = np.zeros((n, 36, CONV_PAD), np.int64)
    pp[:, :, :9] = patches                                      # k = 9 -> 16 (zeros)
    acc_c = pp @ qc.astype(np.int64)                            # (n,36,8) systolic
    conv = acc_c * (sc * SX) + bc                              # requantise + bias
    conv = np.maximum(0, conv)                                 # ReLU
    h_int = np.clip(rnd(conv / sH), 0, 127).astype(np.int64)    # back to INT8
    acc_d = h_int.reshape(n, 288) @ qd.astype(np.int64)         # (n,16) systolic
    logits = acc_d[:, :10] * (sd * sH) + bd                     # 6 padding lanes dropped
    z = logits - logits.max(1, keepdims=True)
    p = np.exp(z)
    return h_int, logits, p / p.sum(1, keepdims=True)


def main():
    d = load_digits()
    X = d.data.astype(np.float64).reshape(-1, 8, 8) / 16.0
    y = d.target.astype(int)
    idx = RNG.permutation(len(X))
    tr, te = idx[:1500], idx[1500:]

    print(f"training conv(3x3,8)+ReLU -> dense(288->10) on {len(tr)} digits ...")
    W1, b1, W2, b2 = train(X[tr], y[tr])

    _, _, p_tr = forward(X[tr], W1, b1, W2, b2)
    _, _, p_te = forward(X[te], W1, b1, W2, b2)
    print(f"\nfloat32  train {(p_tr.argmax(1)==y[tr]).mean()*100:.2f}%   "
          f"test {(p_te.argmax(1)==y[te]).mean()*100:.2f}%")

    print("\nquantising to INT8 ...")
    qc_raw, sc = qz(W1, "conv  (9x8)")
    qd_raw, sd = qz(W2, "dense (288x10)")
    qc = pack_conv(qc_raw)          # k = 9 -> 16 (zero padded)
    qd = pack_dense(qd_raw)         # classes 10 -> 16 (zero padded)

    conv_tr = np.maximum(0, im2col(X[tr]) @ W1 + b1)
    sH = float(conv_tr.max() / 127.0)
    print(f"  feature map scale {sH:.6f} (calibrated on the training set)")

    x_int = d.data.astype(np.int64)
    _, _, pi = forward_int(x_int, qc, sc, b1, qd, sd, b2, sH)
    print(f"\nint8     train {(pi[tr].argmax(1)==y[tr]).mean()*100:.2f}%   "
          f"test {(pi[te].argmax(1)==y[te]).mean()*100:.2f}%")
    flips = (pi[te].argmax(1) != p_te.argmax(1)).sum()
    print(f"quantisation changed the top-1 answer on {flips}/{len(te)} test digits")

    # ---- test strips: 10 strips of 8 digits, taken straight from the test split
    NSTRIP = 10
    strips, labels = [], []
    for s in range(NSTRIP):
        pick = te[s * 8:(s + 1) * 8]
        strips.append(d.data[pick].astype(np.uint8).ravel())
        labels.append(y[pick])
    pixels = np.concatenate(strips)
    per_strip_ok = [(pi[pick].argmax(1) == y[pick]).sum() for pick in
                    [te[s*8:(s+1)*8] for s in range(NSTRIP)]]
    print("digits correct per strip:", per_strip_ok, f"of 8 each ({sum(per_strip_ok)}/{8*NSTRIP})")

    def b64(a):
        return base64.b64encode(np.ascontiguousarray(a).view(np.uint8).tobytes()).decode()

    consts = dict(sWc=sc, sWd=sd, sH=sH, sX=SX,
                  b1=[round(float(v), 6) for v in b1],
                  b2=[round(float(v), 6) for v in b2],
                  accTest=round(float((pi[te].argmax(1) == y[te]).mean() * 100), 2),
                  accFloat=round(float((p_te.argmax(1) == y[te]).mean() * 100), 2),
                  strips=NSTRIP)
    js = ("// generated by chip/model/train_cnn.py -- do not edit\n"
          "const NPU_MODEL = {\n"
          f"  consts: {json.dumps(consts)},\n"
          f'  wc: "{b64(qc)}",   // 16x8  conv, K padded 9 -> 16\n'
          f'  wd: "{b64(qd)}",   // 288x16 dense, 10 classes + 6 pad\n'
          f'  pixels: "{b64(pixels)}",  // 10 strips x 8 digits x 8x8, values 0..16\n'
          f"  labels: {json.dumps([l.tolist() for l in labels])},\n"
          "};\n")
    open("model/npu_model.js", "w").write(js)
    print(f"\nwrote model/npu_model.js ({len(js)/1024:.1f} KB)")

    sel = te[:16]
    _, _, ps = forward_int(x_int[sel], qc, sc, b1, qd, sd, b2, sH)
    np.save("model/_crosscheck.npy", np.array([ps.argmax(1), ps.max(1).round(6)]))


if __name__ == "__main__":
    main()
