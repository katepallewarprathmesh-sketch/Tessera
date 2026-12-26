"""5 fold cross validation with the exact shipped recipe.

Every fold trains from scratch on 4/5 of the data and scores the remaining fold, which that model
has never seen. That makes the reported number an estimate of held out accuracy that does not
depend on one lucky split.
"""
import json, sys
import numpy as np
from sklearn.datasets import load_digits

full = open("model/train_cnn2.py").read()
src = full.split("# ---------------------------------------------------------------- distortions")[0]
distort = full.split("# ---------------------------------------------------------------- distortions")[1].split("def report(")[0]
g = {}
exec(src, g)
exec('import numpy as np\n' + distort, g)

d = load_digits()
Xf = d.data.astype(np.float64).reshape(-1, 8, 8) / 16.0
y = d.target.astype(int)
SX = g['SX']
rnd = g['rnd']

idx = np.random.default_rng(11).permutation(len(Xf))
folds = np.array_split(idx, 5)
accs, accs_i = [], []
for k in range(5):
    te = folds[k]
    tr = np.concatenate([folds[j] for j in range(5) if j != k])
    P = g['train'](Xf[tr], y[tr], drop=0.3, rotaug=True, inkw=True, seed=k)
    lo = g['forward'](Xf[te], P)[-1]
    acc_f = (lo.argmax(1) == y[te]).mean() * 100
    # full integer path with per fold calibration, scored on train only
    W1, b1, W2, b2, W3, b3 = P
    qw1, sW1 = g['qz'](W1, f"fold{k} conv1") if False else g['qz'](W1, "conv1")
    qw2, sW2 = g['qz'](W2, "conv2")
    qw3, sW3 = g['qz'](W3, "dense")
    xi = d.data.astype(np.int64)
    h1 = np.maximum(0, g['im2col'](Xf[tr].reshape(-1, 8, 8, 1)) @ W1 + b1)
    sH1 = float(np.percentile(h1, 99.9) / 127.0)
    h1i = np.clip(rnd(h1 / sH1), 0, 127)
    h2 = np.maximum(0, g['im2col'](h1i.reshape(-1, 6, 6, 8)) * sH1 @ W2 + b2)
    sH2 = float(np.percentile(h2, 99.9) / 127.0)
    best = (-1, 1.0, 1.0)
    for a1 in (0.7, 0.85, 1.0, 1.2, 1.45, 1.75):
        for a2 in (0.7, 0.85, 1.0, 1.2, 1.45, 1.75):
            pp = g['forward_int'](xi[tr], ((sW1, qw1), (sW2, qw2), (sW3, qw3)),
                                  (sH1 * a1, sH2 * a2), (b1, b2, b3))[3]
            a = (pp.argmax(1) == y[tr]).mean()
            if a > best[0]:
                best = (a, a1, a2)
    pi = g['forward_int'](xi[te], ((sW1, qw1), (sW2, qw2), (sW3, qw3)),
                          (sH1 * best[1], sH2 * best[2]), (b1, b2, b3))[3]
    acc_i = (pi.argmax(1) == y[te]).mean() * 100
    accs.append(acc_f); accs_i.append(acc_i)
    print(f"fold {k}: float {acc_f:.2f}%  int8 {acc_i:.2f}%  (trained on {len(tr)}, tested on {len(te)})",
          flush=True)

print(f"\nfloat  mean {np.mean(accs):.2f}%  sd {np.std(accs):.2f}%  min {np.min(accs):.2f}%")
print(f"int8   mean {np.mean(accs_i):.2f}%  sd {np.std(accs_i):.2f}%  min {np.min(accs_i):.2f}%")
json.dump(dict(folds=len(accs), float=accs, int8=accs_i,
               mean=round(float(np.mean(accs_i)), 2), sd=round(float(np.std(accs_i)), 2),
               min=round(float(np.min(accs_i)), 2)), open("/tmp/crossval.json", "w"), indent=1)
print("wrote /tmp/crossval.json")
