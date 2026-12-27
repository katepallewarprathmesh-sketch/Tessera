#!/usr/bin/env python3
"""train_occupancy.py -- the same 8x8 INT8 mesh, pointed at a real job.

Task: room occupancy from a Panasonic Grid-EYE (AMG8833) thermopile array. That
sensor is an 8 by 8 grid of thermal pixels, which is exactly the geometry of the
systolic mesh, so the sensor and the compute array are the same shape.

Data: LINAIGE, 31,035 real frames, 5 sessions, 3 rooms, 10 frames per second,
labelled 0..3 people.  https://www.kaggle.com/datasets/francescodaghero/linaige

Front end, integer on purpose so the browser engine matches bit for bit:

    mean  = sum(x) / 64                       per frame, in 1/64 C
    d     = x - mean                          removes room temperature drift
    q     = clamp(floor((d + 4C) * 16 / 8C), 0, 16)

Protocol: leave-one-session-out with Session 1 always in training, the protocol
used by the LINAIGE papers, so every number comes from a room, day and room
temperature the model never saw.

The product output is occupied / vacant. The 4 class count is kept because it is
free, but presence is what a building actually acts on.

Run:  python3 model/train_occupancy.py
"""
import base64, glob, json, os, sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import train_cnn2 as T

DATA = os.path.join(HERE, "..", "data", "linaige")
NCLS = 4
SESSIONS = [1, 2, 3, 4, 5]
SPAN = 8.0            # degrees C across the input range
CAP = 2600            # frames per class when balancing the training set
EPOCHS = 40
HOLD_K = 5            # frames the decision is held over


# ---------------------------------------------------------------- front end
def front_end(x):
    """Integer, drift immune, identical to the JS in the page."""
    xq = np.rint(x * 64).astype(np.int64)                     # 1/64 C
    mean = xq.reshape(len(xq), -1).sum(1) // 64               # floor, same in JS
    d = xq - mean[:, None, None]
    q = np.floor_divide((d + int(SPAN / 2 * 64)) * 16, int(SPAN * 64))
    return np.clip(q, 0, 16).astype(np.uint8)


def load_sessions():
    out = {}
    for want in SESSIONS:
        # the CSVs are stored gzipped in the workspace, pandas decompresses from the
        # extension, so plain .csv and .csv.gz both work here
        f = [p for p in sorted(glob.glob(os.path.join(DATA, "Session*")))
             if os.path.basename(p).startswith(f"Session{want}_")]
        if not f:
            raise SystemExit(f"missing LINAIGE session {want} in {DATA}")
        d = pd.read_csv(f[0])
        X = d[[f"pixel{i}" for i in range(64)]].to_numpy(np.float64).reshape(len(d), 8, 8)
        y = d["people_number"].to_numpy(np.int64)
        conf = d["confidence"].astype(str).to_numpy()
        keep = conf == "e"
        out[want] = dict(x=X[keep], y=y[keep], name=os.path.basename(f[0]),
                         roomC=float(d["thermistor"].mean()), dropped=int((~keep).sum()))
    return out


def balance(px, y, cap, rng):
    idx = []
    for c in range(NCLS):
        pool = np.flatnonzero(y == c)
        if len(pool):
            idx.append(rng.choice(pool, min(len(pool), cap), replace=False))
    idx = np.concatenate(idx); rng.shuffle(idx)
    return px[idx], y[idx]


# ---------------------------------------------------------------- trainer
def train4(X, y, K=NCLS, epochs=EPOCHS, bs=128, lr=3e-3, wd=3e-4, drop=0.2,
           rotaug=True, seed=7, verbose=True):
    """Minibatch Adam on exactly the three layers the mesh runs.

    conv 3x3 x8 -> conv 3x3x8 x8 -> dense 128 -> K. Same shapes as the digit
    model, so the silicon does not change at all.
    """
    rng = np.random.default_rng(seed); n = len(X); nf = 8
    W1 = rng.normal(0, np.sqrt(2 / 9), (9, nf)); b1 = np.zeros(nf)
    W2 = rng.normal(0, np.sqrt(2 / 72), (72, nf)); b2 = np.zeros(nf)
    W3 = rng.normal(0, np.sqrt(2 / 128), (128, K)); b3 = np.zeros(K)
    P = [W1, b1, W2, b2, W3, b3]
    M = [np.zeros_like(q) for q in P]; V = [np.zeros_like(q) for q in P]
    Y = np.eye(K)[y]; m1, m2, eps = 0.9, 0.999, 1e-8; t = 0
    XR = np.stack([X, np.clip(T.rotate(X, -7), 0, 1), np.clip(T.rotate(X, 7), 0, 1)]) if rotaug else None
    for ep in range(epochs):
        order = rng.permutation(n)
        for s0 in range(0, n, bs):
            idx = order[s0:s0 + bs]
            xb = X[idx] if XR is None else XR[rng.integers(0, 3, len(idx)), idx]
            yb = y[idx]; Yb = Y[idx]; m = len(idx)
            c1 = T.im2col(xb.reshape(-1, 8, 8, 1)) @ W1 + b1
            h1 = np.maximum(0, c1)
            c2 = T.im2col(h1.reshape(m, 6, 6, nf)) @ W2 + b2
            c2r = c2.reshape(m, 4, 4, nf); h2 = np.maximum(0, c2r)
            f = h2.reshape(m, -1)
            mask = (rng.random(f.shape) > drop) / (1 - drop); fd = f * mask
            lo = fd @ W3 + b3
            z = lo - lo.max(1, keepdims=True); pr = np.exp(z); pr /= pr.sum(1, keepdims=True)
            g = (pr - Yb) / m
            gW3 = fd.T @ g + wd * W3; gb3 = g.sum(0)
            gf = (g @ W3.T) * mask; gh2 = gf.reshape(m, 4, 4, nf); gc2 = gh2 * (c2r > 0)
            gW2 = T.im2col(h1.reshape(m, 6, 6, nf)).reshape(-1, 72).T @ gc2.reshape(-1, nf) + wd * W2
            gb2 = gc2.sum((0, 1, 2))
            gh1 = T.col2im(gc2 @ W2.T, 4, 3, nf); gc1 = gh1 * (c1.reshape(m, 6, 6, nf) > 0)
            gW1 = T.im2col(xb.reshape(-1, 8, 8, 1)).reshape(-1, 9).T @ gc1.reshape(-1, nf) + wd * W1
            gb1 = gc1.sum((0, 1, 2))
            t += 1
            for i, gi in enumerate([gW1, gb1, gW2, gb2, gW3, gb3]):
                M[i] = m1 * M[i] + (1 - m1) * gi
                V[i] = m2 * V[i] + (1 - m2) * gi * gi
                P[i] -= lr * (M[i] / (1 - m1 ** t)) / (np.sqrt(V[i] / (1 - m2 ** t)) + eps)
        if verbose and (ep + 1) % 20 == 0:
            print(f"    epoch {ep + 1:3d}  loss {-(np.log(pr[np.arange(m), yb] + 1e-12)).mean():.4f}")
    return P


def forward4(X, P, K=NCLS):
    m = len(X)
    c1 = T.im2col(X.reshape(-1, 8, 8, 1)) @ P[0] + P[1]
    h1 = np.maximum(0, c1)
    c2 = T.im2col(h1.reshape(m, 6, 6, 8)) @ P[2] + P[3]
    h2 = np.maximum(0, c2.reshape(m, 4, 4, 8))
    return h2.reshape(m, -1) @ P[4] + P[5]


def quantise(P, px_tr, y_tr):
    W1, b1, W2, b2, W3, b3 = P
    qw1, sW1 = T.qz(W1, "conv1"); qw2, sW2 = T.qz(W2, "conv2"); qw3, sW3 = T.qz(W3, "dense")
    Xtr = px_tr.reshape(-1, 8, 8) / 16.0
    h1 = np.maximum(0, T.im2col(Xtr.reshape(-1, 8, 8, 1)) @ W1 + b1)
    sH1 = float(np.percentile(h1, 99.9) / 127.0)
    h1i = np.clip(T.rnd(h1 / sH1), 0, 127)
    h2 = np.maximum(0, T.im2col(h1i.reshape(-1, 6, 6, 8)) * sH1 @ W2 + b2)
    sH2 = float(np.percentile(h2, 99.9) / 127.0)
    xi_tr = px_tr.astype(np.int64)
    best = (-1, 1.0, 1.0)
    for a1 in (0.7, 0.85, 1.0, 1.2, 1.45):
        for a2 in (0.7, 0.85, 1.0, 1.2, 1.45):
            _, _, _, pp = T.forward_int(xi_tr, ((sW1, qw1), (sW2, qw2), (sW3, qw3)),
                                        (sH1 * a1, sH2 * a2), (b1, b2, b3))
            s = (pp.argmax(1) == y_tr).mean()
            if s > best[0]:
                best = (s, a1, a2)
    sH1 *= best[1]; sH2 *= best[2]
    return dict(qw1=qw1, sW1=sW1, qw2=qw2, sW2=sW2, qw3=qw3, sW3=sW3,
                b1=b1, b2=b2, b3=b3, sH1=sH1, sH2=sH2, alpha=(best[1], best[2]))


def int8_predict(Q, px):
    xi = px.reshape(-1, 64).astype(np.int64)
    _, _, _, p = T.forward_int(xi, ((Q["sW1"], Q["qw1"]), (Q["sW2"], Q["qw2"]), (Q["sW3"], Q["qw3"])),
                               (Q["sH1"], Q["sH2"]), (Q["b1"], Q["b2"], Q["b3"]))
    return p


# ---------------------------------------------------------------- metrics
def hold(pred, k=HOLD_K):
    if k <= 1:
        return pred
    out = pred.copy()
    for i in range(len(pred)):
        lo = max(0, i - k + 1)
        out[i] = np.bincount(pred[lo:i + 1], minlength=NCLS).argmax()
    return out


def scores(pred, y, tag):
    rec = [((pred[y == c] == c).mean() * 100) if (y == c).sum() else np.nan for c in range(NCLS)]
    bas = float(np.nanmean(rec))
    acc = float((pred == y).mean() * 100)
    pres, pp = y > 0, pred > 0
    tp = int((pres & pp).sum()); fp = int((~pres & pp).sum()); fn = int((pres & ~pp).sum())
    prec = tp / max(tp + fp, 1) * 100
    recall = tp / max(tp + fn, 1) * 100
    f1 = 2 * prec * recall / max(prec + recall, 1e-9)
    miss = fn / max(int(pres.sum()), 1) * 100          # how often a room with people reads empty
    fa = fp / max(int((~pres).sum()), 1) * 100         # how often an empty room reads occupied
    print(f"  {tag:24s} 4class acc {acc:5.2f}  balanced {bas:5.2f}")
    print(f"  {'':24s} occupied: precision {prec:5.2f}%  recall {recall:5.2f}%  F1 {f1:5.2f}"
          f"   empty rooms called occupied {fa:4.1f}%   people missed {miss:4.1f}%")
    return dict(acc=acc, bas=bas, perClass=[float(v) if np.isfinite(v) else None for v in rec],
                prec=prec, recall=recall, f1=f1, falseAlarmPct=fa, missPct=miss,
                fp=fp, fn=fn, n=int(len(y)))


def gate_study(x, mag_tau=(0.05, 0.1, 0.15, 0.2, 0.3)):
    """Motion gate: if the frame is barely different from the last one, the state
    cannot have changed, so the network does not need to run."""
    d = np.abs(np.diff(x, axis=0)).mean(axis=(1, 2))       # mean |change| in C
    print("\nmotion gate on the held out stream (frames skipped, no inference):")
    for tau in mag_tau:
        print(f"  tau {tau:4.2f} C  ->  skip {100 * (d < tau).mean():5.1f}% of frames")
    return [(tau, float((d < tau).mean())) for tau in mag_tau]


# ---------------------------------------------------------------- main
def main():
    S = load_sessions()
    print("LINAIGE sessions (low confidence frames dropped)")
    for k, v in S.items():
        print(f"  session {k}: {len(v['y']):6d} frames  labels {np.bincount(v['y'], minlength=NCLS)}"
              f"  room {v['roomC']:.1f} C  dropped {v['dropped']}")

    results = {}
    for test in [2, 3, 4, 5]:
        rng = np.random.default_rng(100 + test)
        tr = [s for s in SESSIONS if s != test]
        px = np.concatenate([front_end(S[s]["x"]).reshape(-1, 64) for s in tr])
        y = np.concatenate([S[s]["y"] for s in tr])
        px_te = front_end(S[test]["x"]).reshape(-1, 64); y_te = S[test]["y"]
        pxb, yb = balance(px, y, CAP, rng)
        print(f"\nfold: hold out session {test} (room {S[test]['roomC']:.1f} C, {len(y_te)} frames),"
              f" train on {len(yb)} balanced frames from the other four")
        P = train4(pxb.reshape(-1, 8, 8) / 16.0, yb, verbose=False)
        Q = quantise(P, pxb, yb)
        p_i = int8_predict(Q, px_te)
        r = scores(hold(p_i.argmax(1)), y_te, f"int8, held {HOLD_K} frames")
        p1 = int8_predict(Q, px_te); r1 = scores(p1.argmax(1), y_te, "int8, single frame")
        cm = np.zeros((NCLS, NCLS), int)
        for t, q in zip(y_te, hold(p_i.argmax(1))):
            cm[t, q] += 1
        r.update(confMat=cm.tolist(), accSingle=r1["acc"], basSingle=r1["bas"],
                 f1Single=r1["f1"], falseAlarmSingle=r1["falseAlarmPct"], missSingle=r1["missPct"])
        results[test] = r

    accs = [r["acc"] for r in results.values()]
    bass = [r["bas"] for r in results.values()]
    f1s = [r["f1"] for r in results.values()]
    print(f"\nacross 4 held out sessions: 4class acc {np.mean(accs):.2f} +- {np.std(accs):.2f}"
          f"   balanced {np.mean(bass):.2f} +- {np.std(bass):.2f}"
          f"   occupied F1 {np.mean(f1s):.2f} +- {np.std(f1s):.2f}")
    print(f"single frame, no holding:   acc {np.mean([r['accSingle'] for r in results.values()]):.2f}"
          f"   balanced {np.mean([r['basSingle'] for r in results.values()]):.2f}"
          f"   F1 {np.mean([r['f1Single'] for r in results.values()]):.2f}")
    gate = gate_study(S[5]["x"])

    # ------------------------------------------------ ship a model on all sessions
    print("\ntraining the shipped model on all five sessions")
    rng = np.random.default_rng(7)
    px_all = np.concatenate([front_end(S[s]["x"]).reshape(-1, 64) for s in SESSIONS])
    y_all = np.concatenate([S[s]["y"] for s in SESSIONS])
    pxb, yb = balance(px_all, y_all, CAP, rng)
    P = train4(pxb.reshape(-1, 8, 8) / 16.0, yb, verbose=True)
    Q = quantise(P, pxb, yb)

    # a fixed 600 frame sample of one held out session drives the page's live stream
    sample_session = 4
    px_s = front_end(S[sample_session]["x"]).reshape(-1, 64)
    y_s = S[sample_session]["y"]
    pick = np.arange(len(y_s))            # the whole session, in time order
    b64 = lambda m: base64.b64encode(np.ascontiguousarray(m).tobytes()).decode()
    wc1 = np.zeros((16, 8), np.int8); wc1[:9] = Q["qw1"]
    wc2 = np.zeros((72, 8), np.int8); wc2[:72] = Q["qw2"]
    wd = np.zeros((128, 16), np.int8); wd[:, :NCLS] = Q["qw3"]
    consts = dict(sW1=Q["sW1"], sW2=Q["sW2"], sW3=Q["sW3"], sH1=Q["sH1"], sH2=Q["sH2"], sX=T.SX,
                  b1=[round(float(v), 6) for v in Q["b1"]],
                  b2=[round(float(v), 6) for v in Q["b2"]],
                  b3=[round(float(v), 6) for v in Q["b3"]],
                  nclass=NCLS, spanC=SPAN, holdK=HOLD_K,
                  meanAcc=round(float(np.mean(accs)), 2), sdAcc=round(float(np.std(accs)), 2),
                  meanBas=round(float(np.mean(bass)), 2), sdBas=round(float(np.std(bass)), 2),
                  meanF1=round(float(np.mean(f1s)), 2),
                  singleAcc=round(float(np.mean([r["accSingle"] for r in results.values()])), 2),
                  singleBas=round(float(np.mean([r["basSingle"] for r in results.values()])), 2),
                  sampleSession=int(sample_session), sampleN=int(len(y_s)),
                  weights=int(9 * 8 + 72 * 8 + 128 * NCLS))
    js = ("// generated by chip/model/train_occupancy.py, do not edit\n"
          "const OCC_MODEL = {\n"
          f"  consts: {json.dumps(consts)},\n"
          f'  wc1: "{b64(wc1)}",\n  wc2: "{b64(wc2)}",\n  wd: "{b64(wd)}",\n'
          f'  frames: "{b64(px_s[pick].astype(np.uint8))}",   // one whole session, time order\n'
          f'  labels: "{b64(y_s[pick].astype(np.uint8))}",\n'
          f'  seam: "{b64(np.rint(S[sample_session]["x"][pick] * 16).astype(np.uint8))}",'
          "   // 1/16 C raw frames for the animation\n"
          "};\n")
    open(os.path.join(HERE, "occupancy_model.js"), "w").write(js)
    print(f"wrote model/occupancy_model.js ({len(js) / 1024:.1f} KB)")
    json.dump(dict(folds={str(k): v for k, v in results.items()},
                   meanAcc=float(np.mean(accs)), sdAcc=float(np.std(accs)),
                   meanBas=float(np.mean(bass)), sdBas=float(np.std(bass)),
                   meanF1=float(np.mean(f1s)),
                   gate=[(t, s) for t, s in gate],
                   frontEnd="per frame mean removed, 8 C span, 16 levels",
                   protocol="leave one session out, session 1 always in training"),
              open(os.path.join(HERE, "occupancy_cv.json"), "w"), indent=1)
    print("wrote model/occupancy_cv.json")


if __name__ == "__main__":
    main()
