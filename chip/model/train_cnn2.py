"""NPU-1 v2: two convolution layers + a dense head.

conv1  3x3 x 8   on 8x8   -> 6x6x8   (ReLU, requantise to INT8)
conv2  3x3 x 8   on 6x6x8 -> 4x4x8   (ReLU, requantise to INT8)
dense  128 -> 10 (softmax)

Everything is trained with explicit gradients, then quantised and verified so the
browser engine can reproduce it bit for bit.  The script also reports where the
model stands: per class accuracy, the confusion pairs, and accuracy under the
kinds of distortion a real sensor produces (shift, rotation, noise, thin strokes).
"""
import base64, json
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.datasets import load_digits   # kept only for its preprocessing reference

SX = 1 / 16.0
rnd = lambda a: np.floor(a + 0.5)
RNG = np.random.default_rng(11)


def im2col(x, k=3):
    if x.ndim == 3:                                          # (n, H, W) single channel
        x = x[:, :, :, None]
    m = x.shape[1] - k + 1
    w = sliding_window_view(x, (k, k), axis=(1, 2))          # (n, m, m, C, k, k)
    w = np.moveaxis(w, 3, -1)                                # (n, m, m, k, k, C)
    return np.ascontiguousarray(w).reshape(x.shape[0], m * m, k * k * x.shape[3])


def col2im(d, m, k=3, C=1):
    n = d.shape[0]
    out = np.zeros((n, m + k - 1, m + k - 1, C))
    d = d.reshape(n, m, m, k, k, C)
    for ky in range(k):
        for kx in range(k):
            out[:, ky:ky + m, kx:kx + m, :] += d[:, :, :, ky, kx, :]
    return out


def forward(X, P):
    W1, b1, W2, b2, W3, b3 = P
    nf = W1.shape[1]
    p1 = im2col(X.reshape(-1, 8, 8, 1))
    c1 = p1 @ W1 + b1                       # (n,36,8)
    r1 = np.maximum(0, c1)
    p2 = im2col(r1.reshape(-1, 6, 6, nf))   # (n, 16, 72)
    c2 = p2 @ W2 + b2                       # (n,16,16) wait: 16 positions x 8 filters
    r2 = np.maximum(0, c2)
    f = r2.reshape(len(X), -1)
    lo = f @ W3 + b3
    return p1, c1, r1, p2, c2, r2, f, lo


def train(X, y, epochs=3000, lr=0.003, wd=3e-4, seed=0, nf=8, drop=0.0, rotaug=False,
          inkw=False, scaleaug=False, log=False):
    n = len(X)
    rng = np.random.default_rng(seed)
    W1 = rng.normal(0, np.sqrt(2 / 9), (9, nf))
    W2 = rng.normal(0, np.sqrt(2 / (9 * nf)), (9 * nf, nf))
    W3 = rng.normal(0, np.sqrt(2 / (16 * nf)), (16 * nf, 10))
    b1, b2, b3 = np.zeros(nf), np.zeros(nf), np.zeros(10)
    P = [W1, b1, W2, b2, W3, b3]
    M = [np.zeros_like(p) for p in P]
    V = [np.zeros_like(p) for p in P]
    Y = np.eye(10)[y]
    m1, m2, eps = 0.9, 0.999, 1e-8
    pad = np.zeros((n, 10, 10))
    XR = np.stack([X, np.clip(rotate(X, -6), 0, 1), np.clip(rotate(X, 6), 0, 1)]) if rotaug else None
    ink = np.array([0.55, 0.75, 1.0, 1.0, 1.0, 1.35]) if inkw else None
    sc = np.array([0.82, 0.9, 1.0, 1.0, 1.0, 1.12, 1.22]) if scaleaug else None
    for t in range(1, epochs + 1):
        pad[:, 1:9, 1:9] = X
        dy = rng.integers(0, 3, n); dx = rng.integers(0, 3, n)
        base = X if XR is None else XR[rng.integers(0, 3, n), np.arange(n)]
        if ink is not None:
            fac = ink[rng.integers(0, ink.shape[0], n)][:, None, None]
            base = np.clip(base * fac, 0, 1)
        if sc is not None:
            base = np.clip(zoom(base, sc[rng.integers(0, sc.shape[0], n)]), 0, 1)
        pad[:, 1:9, 1:9] = base
        xa = np.empty_like(X)
        for a in range(3):
            for b in range(3):
                sel = (dy == a) & (dx == b)
                if sel.any():
                    xa[sel] = pad[sel][:, a:a + 8, b:b + 8]
        p1, c1, r1, p2, c2, r2, f, lo = forward(xa, P)
        if drop > 0:
            mask = (rng.random(f.shape) > drop) / (1 - drop)
            fd = f * mask
            lo = fd @ W3 + b3
        else:
            mask = None; fd = f
        z = lo - lo.max(1, keepdims=True)
        pr = np.exp(z); pr /= pr.sum(1, keepdims=True)   # (n,10)
        g = (pr - Y) / n
        gW3 = fd.T @ g + wd * W3; gb3 = g.sum(0)
        gf = ((g @ W3.T) * (1.0 if mask is None else mask)).reshape(n, 16, nf); gf[c2 <= 0] = 0
        gW2 = np.einsum('nkj,nki->ji', p2, gf) + wd * W2; gb2 = gf.sum((0, 1))
        dp2 = gf @ W2.T
        dr1 = col2im(dp2, 4, 3, nf).reshape(n, 36, nf); dr1[c1 <= 0] = 0
        gW1 = np.einsum('nkj,nki->ji', p1, dr1) + wd * W1
        gb1 = dr1.sum((0, 1))
        for i, (par, gr) in enumerate(zip(P, (gW1, gb1, gW2, gb2, gW3, gb3))):
            M[i] = m1 * M[i] + (1 - m1) * gr
            V[i] = m2 * V[i] + (1 - m2) * gr * gr
            par -= lr * (M[i] / (1 - m1 ** t)) / (np.sqrt(V[i] / (1 - m2 ** t)) + eps)
        if log and t % 500 == 0:
            acc = (lo.argmax(1) == y[not_aug := slice(None)]).mean() if False else None
            print(f"  epoch {t:5d}  loss {-np.log(pr[np.arange(n), y] + 1e-12).mean():.4f}")
    return P


# ------------------------------------------------------------------ quantising
def qz(w, name):
    s = np.abs(w).max() / 127.0
    q = np.clip(rnd(w / s), -127, 127).astype(np.int8)
    print(f"  {name}: scale {s:.6f}  max |err| {np.abs(q * s - w).max():.5f}")
    return q, s


def forward_int(x_int, qs, sH, biases):
    """Bit exact integer inference. The browser engine must match this."""
    q1, q2, q3 = qs
    s1, s2, s3 = q1, q2, q3
    b1, b2, b3 = biases
    sW1, sW2, sW3 = s1[0], s2[0], s3[0]
    qw1, qw2, qw3 = s1[1], s2[1], s3[1]
    n = x_int.shape[0]
    p1 = im2col(x_int.astype(np.int64).reshape(n, 8, 8, 1))
    a1 = p1 @ qw1.astype(np.int64)                                  # (n,36,8)
    h1 = np.maximum(0, a1 * (sW1 * SX) + b1)
    h1i = np.clip(rnd(h1 / sH[0]), 0, 127).astype(np.int64)
    p2 = im2col(h1i.reshape(n, 6, 6, 8))
    a2 = p2 @ qw2.astype(np.int64)                                  # (n,16,8)
    h2 = np.maximum(0, a2 * (sW2 * sH[0]) + b2)
    h2i = np.clip(rnd(h2 / sH[1]), 0, 127).astype(np.int64)
    a3 = h2i.reshape(n, -1) @ qw3.astype(np.int64)                   # (n,10)
    logits = a3 * (sW3 * sH[1]) + b3
    z = logits - logits.max(1, keepdims=True)
    p = np.exp(z)
    return h1i, h2i, logits, p / p.sum(1, keepdims=True)


# ---------------------------------------------------------------- distortions
def shift(x, dy, dx):
    out = np.zeros_like(x)
    ys = slice(max(0, dy), 8 + min(0, dy)); xs = slice(max(0, dx), 8 + min(0, dx))
    ys2 = slice(max(0, -dy), 8 + min(0, -dy)); xs2 = slice(max(0, -dx), 8 + min(0, -dx))
    out[:, ys, xs] = x[:, ys2, xs2]
    return out


def rotate(x, deg):
    th = np.deg2rad(deg); c, s = np.cos(th), np.sin(th)
    yy, xx = np.mgrid[0:8, 0:8] - 3.5
    sx = (c * xx + s * yy + 3.5); sy = (-s * xx + c * yy + 3.5)
    x0 = np.clip(np.floor(sx).astype(int), 0, 7); x1 = np.clip(x0 + 1, 0, 7)
    y0 = np.clip(np.floor(sy).astype(int), 0, 7); y1 = np.clip(y0 + 1, 0, 7)
    fx = np.clip(sx - x0, 0, 1); fy = np.clip(sy - y0, 0, 1)
    return (x[:, y0, x0] * (1 - fx) * (1 - fy) + x[:, y0, x1] * fx * (1 - fy) +
            x[:, y1, x0] * (1 - fx) * fy + x[:, y1, x1] * fx * fy)


def zoom(x, factors):
    """Bilinear zoom about the digit centre, one factor per sample.

    Writer style differs mostly in size, so this is the augmentation aimed at the
    cross writer gap between optdigits.tra and optdigits.tes.
    """
    n = x.shape[0]
    yy, xx = np.mgrid[0:8, 0:8].astype(np.float64) - 3.5
    f = np.asarray(factors, np.float64)
    sx = np.clip(xx[None] / f[:, None, None] + 3.5, 0, 7)
    sy = np.clip(yy[None] / f[:, None, None] + 3.5, 0, 7)
    x0 = np.floor(sx).astype(int); x1 = np.minimum(x0 + 1, 7)
    y0 = np.floor(sy).astype(int); y1 = np.minimum(y0 + 1, 7)
    fx = sx - x0; fy = sy - y0
    return (x[np.arange(n)[:, None, None], y0, x0] * (1 - fx) * (1 - fy) +
            x[np.arange(n)[:, None, None], y0, x1] * fx * (1 - fy) +
            x[np.arange(n)[:, None, None], y1, x0] * (1 - fx) * fy +
            x[np.arange(n)[:, None, None], y1, x1] * fx * fy)


def thin(x, k=0.45):
    return x * k


def noise(x, amp):
    """Deterministic pseudo-random noise: identical formula in JS, so the browser
    evaluation lab reproduces these numbers exactly."""
    n = x.shape[0]
    i = np.arange(n)[:, None] * 7919
    u = ((i + np.arange(64)[None, :] * 104729 + 12345) % 65536) / 65536.0
    return np.clip(x + amp * (2 * u - 1).reshape(n, 8, 8), 0, 1)


def report(name, p, y):
    acc = (p.argmax(1) == y).mean() * 100
    print(f"  {name:28s} {acc:6.2f}%")
    return acc


def load_uci():
    """The official UCI optical digits split, all 5,620 digits.

    optdigits.tra is 3,823 digits, optdigits.tes is 1,797. They share no rows, so
    the held out set was never trained on. `load_digits()` from scikit-learn is
    exactly optdigits.tes, which is why training on it alone used to leave 3,823
    real digits unused.
    """
    def read(path):
        a = np.loadtxt(path, delimiter=",", dtype=np.int64)
        return a[:, :64], a[:, 64]

    xtr, ytr = read("data/optdigits.tra")
    xte, yte = read("data/optdigits.tes")

    class D:
        data = np.vstack([xtr, xte])                 # (5620, 64), values 0..16
        target = np.concatenate([ytr, yte])
        images = data.reshape(-1, 8, 8)

    tr = np.arange(len(xtr))
    te = np.arange(len(xtr), len(xtr) + len(xte))
    return D, tr, te


def main():
    d, tr, te = load_uci()
    Xf = d.data.astype(np.float64).reshape(-1, 8, 8) / 16.0
    y = d.target.astype(int)
    print(f"training conv(3x3,8) -> conv(3x3,8) -> dense(128->10) on {len(tr)} digits,")
    print(f"holding out the official {len(te)} test digits ...")
    P = train(Xf[tr], y[tr], drop=0.3, rotaug=True, inkw=True)
    np.savez("model/_params.npz", tr=tr, te=te, **{n: v for n, v in
             zip(("W1", "b1", "W2", "b2", "W3", "b3"), P)})
    W1, b1, W2, b2, W3, b3 = P
    _, _, _, _, _, _, _, lo_tr = forward(Xf[tr], P)
    _, _, _, _, _, _, _, lo_te = forward(Xf[te], P)
    print(f"\nfloat32  train {(lo_tr.argmax(1)==y[tr]).mean()*100:.2f}%   "
          f"test {(lo_te.argmax(1)==y[te]).mean()*100:.2f}%")

    print("\nquantising to INT8 ...")
    qw1, sW1 = qz(W1, "conv1 (9x8)")
    qw2, sW2 = qz(W2, "conv2 (72x8)")
    qw3, sW3 = qz(W3, "dense (128x10)")
    xi = d.data.astype(np.int64)
    xi_tr = xi[tr]
    # calibrate the two activation scales on the training set so they use all of 0..127
    h1 = np.maximum(0, im2col(Xf[tr].reshape(-1, 8, 8, 1)) @ W1 + b1)
    sH1 = float(np.percentile(h1, 99.9) / 127.0)
    h1i_tmp = np.clip(rnd(h1 / sH1), 0, 127)
    h2 = np.maximum(0, im2col(h1i_tmp.reshape(-1, 6, 6, 8)) * sH1 @ W2 + b2)
    sH2 = float(np.percentile(h2, 99.9) / 127.0)
    print(f"  percentile guess: sH1 {sH1:.6f}  sH2 {sH2:.6f}")
    # The percentile guess is usually close but not best. Sweep both scales and
    # pick the pair with the highest accuracy on the TRAINING split, so the held
    # out digits stay untouched until the final number is printed.
    best = (-1.0, 1.0, 1.0)
    for a1 in (0.7, 0.85, 1.0, 1.2, 1.45, 1.75):
        for a2 in (0.7, 0.85, 1.0, 1.2, 1.45, 1.75):
            _a, _b, _lo, pp = forward_int(xi_tr, ((sW1, qw1), (sW2, qw2), (sW3, qw3)),
                                   (sH1 * a1, sH2 * a2), (b1, b2, b3))
            acc = (pp.argmax(1) == y[tr]).mean()
            if acc > best[0]:
                best = (acc, a1, a2)
    sH1 *= best[1]; sH2 *= best[2]
    print(f"  calibrated:      sH1 {sH1:.6f}  sH2 {sH2:.6f}  "
          f"(alphas {best[1]}, {best[2]} chosen on train, {best[0]*100:.2f}%)")

    h1i, h2i, logits_i, p_i = forward_int(xi[te], ((sW1, qw1), (sW2, qw2), (sW3, qw3)),
                                          (sH1, sH2), (b1, b2, b3))
    flips = int((p_i.argmax(1) != lo_te.argmax(1)).sum())
    print(f"int8     train {'?':>6}   test {(p_i.argmax(1)==y[te]).mean()*100:.2f}%")
    print(f"quantisation changed the top-1 answer on {flips}/{len(te)} test digits")
    print(f"weight count: conv1 {9*8}  conv2 {72*8}  dense {128*10}  total {9*8+72*8+128*10}")

    # where we stand: per class + biggest confusions + robustness
    pred = p_i.argmax(1)
    print(f"\nper class accuracy on the {len(te)} held out digits:")
    for c in range(10):
        m = y[te] == c
        print(f"  digit {c}: {m.sum():3d} samples  {(pred[m]==c).mean()*100:6.2f}%")
    conf = np.zeros((10, 10), int)
    for t, q in zip(y[te], pred):
        conf[t, q] += 1
    pairs = sorted(((conf[t, q], t, q) for t in range(10) for q in range(10) if t != q and conf[t, q]),
                   reverse=True)[:5]
    print("biggest confusions (true -> predicted):", [(int(t), int(q), int(c)) for c, t, q in pairs])

    print(f"\nrobustness, same INT8 engine, {len(te)} digits:")
    xte = d.data.astype(np.int64).reshape(-1, 8, 8)[te]
    variants = {
        "as given": xte.astype(np.float64) / 16,
        "shift +1 px": shift(xte.astype(np.float64) / 16, 1, 0),
        "shift -1 px": shift(xte.astype(np.float64) / 16, -1, 0),
        "shift +2 px": shift(xte.astype(np.float64) / 16, 2, 0),
        "rotate +8 deg": np.clip(rotate(xte.astype(np.float64) / 16, 8), 0, 1),
        "rotate +16 deg": np.clip(rotate(xte.astype(np.float64) / 16, 16), 0, 1),
        "thinner strokes": thin(xte.astype(np.float64) / 16, 0.55),
        "sensor noise": noise(xte.astype(np.float64) / 16, 0.18),
    }
    rob = {}
    for k, v in variants.items():
        xi_v = np.clip(rnd(v * 16), 0, 16).astype(np.int64).reshape(-1, 64)
        _, _, _, pv = forward_int(xi_v, ((sW1, qw1), (sW2, qw2), (sW3, qw3)), (sH1, sH2), (b1, b2, b3))
        rob[k] = report(k, pv, y[te])
        # mean top1 confidence shows whether errors are timid or confident
    print("\nmean confidence on the same runs:")
    for k, v in variants.items():
        xi_v = np.clip(rnd(v * 16), 0, 16).astype(np.int64).reshape(-1, 64)
        _, _, _, pv = forward_int(xi_v, ((sW1, qw1), (sW2, qw2), (sW3, qw3)), (sH1, sH2), (b1, b2, b3))
        print(f"  {k:18s} {pv.max(1).mean()*100:5.1f}%")

    # ---------------------------------------------------------------- exports
    NSTRIP = 10
    # The live evaluation lab runs a fixed random sample of the held out set so the
    # page stays small and finishes in a sensible time. The full set is scored here.
    EVAL_N_MAX = 400
    EVAL_PICK = np.sort(np.random.default_rng(7).choice(len(te), min(EVAL_N_MAX, len(te)), replace=False))
    picks = te[:NSTRIP * 8]
    pixels = d.data[picks].astype(np.uint8)                # (80, 64)
    labels = [[int(v) for v in y[r * 8:(r + 1) * 8]] for r in range(NSTRIP)] if False else \
             [[int(y[p]) for p in picks[r * 8:(r + 1) * 8]] for r in range(NSTRIP)]

    # pad the weights to whole tiles for the hardware, then base64 them
    wc1 = np.zeros((16, 8), np.int8); wc1[:9] = qw1
    wc2 = np.zeros((72, 8), np.int8); wc2[:72] = qw2
    wd = np.zeros((128, 16), np.int8); wd[:, :10] = qw3
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()

    consts = dict(sW1=sW1, sW2=sW2, sW3=sW3, sH1=sH1, sH2=sH2, sX=SX,
                  b1=[round(float(v), 6) for v in b1], b2=[round(float(v), 6) for v in b2],
                  b3=[round(float(v), 6) for v in b3],
                  accTest=round(float((p_i.argmax(1) == y[te]).mean() * 100), 2),
                  accFloat=round(float((lo_te.argmax(1) == y[te]).mean() * 100), 2),
                  strips=NSTRIP, tested=len(EVAL_PICK), testedFull=len(te), trained=len(tr),
                  weights=int(9 * 8 + 72 * 8 + 128 * 10))
    js = ("// generated by chip/model/train_cnn2.py, do not edit\n"
          "const NPU_MODEL = {\n"
          f"  consts: {json.dumps(consts)},\n"
          f'  wc1: "{b64(wc1)}",   // 16x8  conv1, 9 taps padded to 16 rows\n'
          f'  wc2: "{b64(wc2)}",   // 72x8  conv2, 9 taps x 8 channels\n'
          f'  wd:  "{b64(wd)}",    // 128x16 dense, 10 classes + 6 pad lanes\n'
          f'  pixels: "{b64(pixels)}",  // 10 strips x 8 digits x 8x8, values 0..16\n'
          f'  evalPixels: "{b64(d.data[te][EVAL_PICK].astype(np.uint8))}",  // fixed sample of held out digits\n'
          f'  evalLabel: "{b64(y[te][EVAL_PICK].astype(np.uint8))}",\n'
          f'  labels: {json.dumps(labels)},\n'
          "};\n")
    open("model/npu_model.js", "w").write(js)
    print(f"\nwrote model/npu_model.js ({len(js)/1024:.1f} KB)")

    # full held out set for the in page evaluation lab
    conf_mat = np.zeros((10, 10), int)
    for t, q in zip(y[te], pred):
        conf_mat[t, q] += 1
    ref = dict(
        argmax=[int(v) for v in p_i.argmax(1)],
        conf=[round(float(v), 9) for v in p_i.max(1)],
        h1i0=[int(v) for v in h1i[0].ravel()],
        h2i0=[int(v) for v in h2i[0].ravel()],
        logits0=[round(float(v), 6) for v in logits_i[0]],
        perClass={str(c): round(float((pred[y[te] == c] == c).mean() * 100), 2) for c in range(10)},
        confMat=conf_mat.tolist(),
        robust={k: round(float(v), 2) for k, v in rob.items()},
        accTest=round(float((p_i.argmax(1) == y[te]).mean() * 100), 2),
        scales=dict(sH1=sH1, sH2=sH2),
    )
    # Everything the checker needs to verify the browser engine on ALL held out
    # digits, not just the sample the page embeds.
    ref.update(
        fullArgmax=[int(v) for v in p_i.argmax(1)],
        fullConf=[round(float(v), 6) for v in p_i.max(1)],
        evalPick=[int(v) for v in EVAL_PICK],
        fullN=int(len(te)),
        evalN=int(len(EVAL_PICK)),
        floats=[round(float(v), 6) for v in lo_te.max(1)],
    )
    json.dump(ref, open("/tmp/ref_cnn2.json", "w"))
    json.dump(ref, open("model/reference.json", "w"))
    print("wrote /tmp/ref_cnn2.json and model/reference.json")

    summary = dict(trainN=int(len(tr)), testN=int(len(te)), evalN=int(len(EVAL_PICK)),
                   accFloat=round(float((lo_te.argmax(1) == y[te]).mean() * 100), 2),
                   accInt8=round(float((p_i.argmax(1) == y[te]).mean() * 100), 2),
                   quantFlips=int(flips), perClass=ref["perClass"],
                   confMat=conf_mat.tolist(), robust={k: round(float(v), 2) for k, v in rob.items()},
                   scales=dict(sH1=round(float(sH1), 8), sH2=round(float(sH2), 8)))
    json.dump(summary, open("model/eval_full.json", "w"), indent=1)
    print("wrote model/eval_full.json")
    ev = dict(consts_hint="run the same integer engine in the browser",
              pixels=b64(d.data[te].astype(np.uint8)),
              labels=[int(v) for v in y[te]],
              expect=[float(f"{v:.4f}") for v in rob.values()])
    open("/tmp/eval_set.json", "w").write(json.dumps(ev))
    print(f"wrote /tmp/eval_set.json ({len(json.dumps(ev))/1024:.1f} KB base64)")
    np.save("model/_crosscheck.npy", p_i)


if __name__ == "__main__":
    main()
