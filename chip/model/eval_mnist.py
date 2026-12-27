"""WORKSPACE NOTE: data/mnist_x.npy and data/mnist_y.npy are not kept in the
workspace (15 MB of dead weight for an abandoned experiment). This script will
not run without regenerating them. The UCI optical digits path in train_cnn2.py
is the one the project uses.
Out of distribution check: score MNIST digits with the shipped NPU-1 model.

MNIST is a different dataset from the UCI 8x8 digits the network trained on: different writers,
different capture, 28x28 instead of 8x8. Downscaled to 8x8 and quantised to the same 0..16 range,
it is the honest test of what happens outside the training distribution.
"""
import base64, json, re
import numpy as np

SX = 1 / 16.0
rnd = lambda a: np.floor(a + 0.5)


def im2col(x, k=3):
    if x.ndim == 3:
        x = x[:, :, :, None]
    m = x.shape[1] - k + 1
    from numpy.lib.stride_tricks import sliding_window_view
    w = np.moveaxis(sliding_window_view(x, (k, k), axis=(1, 2)), 3, -1)
    return np.ascontiguousarray(w).reshape(x.shape[0], m * m, k * k * x.shape[3])


def load():
    js = open("model/npu_model.js").read()
    b = dict(re.findall(r'(wc1|wc2|wd):\s*"([^"]+)"', js))
    c = json.loads(re.search(r'consts: (\{.*?\}),\n', js, re.S).group(1))
    dec = lambda s, sh, dt: np.frombuffer(base64.b64decode(s), dt).reshape(sh).astype(np.int64)
    q = dict(w1=dec(b['wc1'], (16, 8), np.int8), w2=dec(b['wc2'], (72, 8), np.int8),
             w3=dec(b['wd'], (128, 16), np.int8))
    return c, q


def forward_int(x_int, q, c):
    n = x_int.shape[0]
    b1 = np.array(c['b1']); b2 = np.array(c['b2']); b3 = np.array(c['b3'])
    a1 = im2col(x_int.astype(np.int64).reshape(n, 8, 8)) @ q['w1'][:9]
    h1 = np.maximum(0, a1 * (c['sW1'] * SX) + b1)
    h1i = np.clip(rnd(h1 / c['sH1']), 0, 127)
    a2 = im2col(h1i.reshape(n, 6, 6, 8)) @ q['w2']
    h2 = np.maximum(0, a2 * (c['sW2'] * c['sH1']) + b2)
    h2i = np.clip(rnd(h2 / c['sH2']), 0, 127)
    lo = (h2i.reshape(n, 128) @ q['w3'])[:, :10] * (c['sW3'] * c['sH2']) + b3
    z = lo - lo.max(1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(1, keepdims=True)


def to8(X, mode="mean"):
    """28x28 uint8 -> 8x8 in 0..16, by area averaging 3.5 px per cell."""
    n = len(X)
    f = X.astype(np.float64) / 255.0
    out = np.zeros((n, 8, 8))
    edges = np.linspace(0, 28, 9)
    for i in range(8):
        for j in range(8):
            y0, y1 = int(np.floor(edges[i])), int(np.ceil(edges[i + 1]))
            x0, x1 = int(np.floor(edges[j])), int(np.ceil(edges[j + 1]))
            block = f[:, y0:y1, x0:x1]
            w = np.ones(block.shape[1:])
            wy = np.clip(np.minimum(edges[i + 1], np.arange(y0, y1) + 1) - np.maximum(edges[i], np.arange(y0, y1)), 0, 1)
            wx = np.clip(np.minimum(edges[j + 1], np.arange(x0, x1) + 1) - np.maximum(edges[j], np.arange(x0, x1)), 0, 1)
            w = np.outer(wy, wx)
            out[:, i, j] = (block * w).sum((1, 2)) / w.sum()
    return np.clip(rnd(out * 16), 0, 16)


def main():
    c, q = load()
    X = np.load("data/mnist_x.npy"); y = np.load("data/mnist_y.npy").astype(int)
    rng = np.random.default_rng(3)
    sub = rng.choice(len(X), 2000, replace=False)
    Xs, ys = X[sub], y[sub]
    print(f"scoring {len(Xs)} MNIST digits the model has never seen (different dataset entirely)")
    for name, mode in (("area 8x8", "mean"),):
        xi = to8(Xs).astype(np.int64)
        p = forward_int(xi, q, c)
        pred = p.argmax(1)
        acc = (pred == ys).mean() * 100
        print(f"  {name}: {acc:.2f}%   mean confidence {p.max(1).mean()*100:.1f}%")
        print("  per digit:", {d: round(float((pred[ys == d] == d).mean() * 100), 1) for d in range(10)})
        # where it goes wrong: the most common confusions
        cm = np.zeros((10, 10), int)
        for t, pr in zip(ys, pred):
            cm[t, pr] += 1
        pairs = sorted(((cm[t, pr], t, pr) for t in range(10) for pr in range(10) if t != pr and cm[t, pr]), reverse=True)[:5]
        print("  top confusions (true, predicted, count):", [(int(t), int(pr), int(n)) for n, t, pr in pairs])
        low = p.max(1) < 0.6
        print(f"  digits where the model is unsure (<60%): {low.mean()*100:.1f}% of them, "
              f"accuracy on those {100*(pred[low]==ys[low]).mean():.1f}%")
        json.dump(dict(n=len(Xs), acc=round(float(acc), 2),
                       perClass={str(d): round(float((pred[ys == d] == d).mean() * 100), 1) for d in range(10)}),
                  open("/tmp/mnist.json", "w"), indent=1)
    # the same engine on UCI held out digits, for the comparison the page makes
    from sklearn.datasets import load_digits
    d = load_digits(); Xd = d.data.astype(np.int64); yd = d.target.astype(int)
    idx = np.random.default_rng(11).permutation(len(Xd)); te = idx[1500:]
    p = forward_int(Xd[te], q, c)
    print(f"  UCI held out, same engine, same day: {(p.argmax(1)==yd[te]).mean()*100:.2f}%")


if __name__ == "__main__":
    main()
