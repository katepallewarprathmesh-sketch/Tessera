"""Decode the exported INT8 model and dump a reference for the browser harness."""
import json, base64, numpy as np

js = open("model/npu_model.js").read()
import re
b = dict(re.findall(r'(wc|wd|pixels): "([^"]+)"', js))
consts = json.loads(re.search(r'consts: (\{.*?\}),\n', js, re.S).group(1))

wc = np.frombuffer(base64.b64decode(b['wc']), np.int8).reshape(16, 8).astype(np.int64)
wd = np.frombuffer(base64.b64decode(b['wd']), np.int8).reshape(288, 16).astype(np.int64)
pix = np.frombuffer(base64.b64decode(b['pixels']), np.uint8).reshape(-1, 8, 64).astype(np.int64)

sWc, sWd, sH, sX = consts['sWc'], consts['sWd'], consts['sH'], consts['sX']
b1 = np.array(consts['b1']); b2 = np.array(consts['b2'])
rnd = lambda a: np.floor(a + 0.5)


def im2col(x):
    from numpy.lib.stride_tricks import sliding_window_view
    w = sliding_window_view(x, (3, 3), axis=(1, 2))       # (n,6,6,3,3)
    return w.reshape(x.shape[0], 36, 9)


n = pix.shape[0] * pix.shape[1]   # 80 digits
patches = im2col(pix.reshape(-1, 8, 8).astype(np.int64))
pp = np.zeros((n, 36, 16), np.int64); pp[:, :, :9] = patches
acc_c = pp @ wc
conv = np.maximum(0, acc_c * (sWc * sX) + b1)
h_int = np.clip(rnd(conv / sH), 0, 127).astype(np.int64)
logits = (h_int.reshape(n, 288) @ wd)[:, :10] * (sWd * sH) + b2
z = logits - logits.max(1, keepdims=True)
p = np.exp(z); p /= p.sum(1, keepdims=True)

out = {
    "argmax": p.argmax(1).tolist(),
    "conf": [round(float(v), 9) for v in p.max(1)],
    "logits": [[round(float(v), 6) for v in row] for row in logits[:8]],
    "h_int0": h_int[0].ravel().tolist(),
    "conv0": [round(float(v), 6) for v in conv[0].ravel()],
}
json.dump(out, open("/tmp/ref_cnn.json", "w"))
print("digits", n, "| written /tmp/ref_cnn.json")
print("strip 0 preds", out["argmax"][:8], "conf", [round(c, 4) for c in out["conf"][:8]])
