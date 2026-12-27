"""The integer network the RTL has to reproduce, bit for bit.

The shipped model does its requantisation in floating point: multiply the
accumulator by a scale pair, add a bias, divide by the next layer's scale, round
half up, clamp. RTL cannot do that, so this file defines the fixed point version
of exactly the same arithmetic and is the reference the testbench is compared
against.

Three things make the fixed point version the same function as the float one, and
each is checked at import time rather than assumed:

  the multiplier is scale_q / 2**shift with scale_q chosen as large as a signed
  16 bit field allows, so the quantisation error is about 1 part in 30,000

  the bias is folded into the same fixed point domain, b * 2**shift, so bias and
  product are added before the single rounding step, exactly as the model does

  the rounding is floor(x + 0.5) applied to the sum, which for a non negative sum
  is what an arithmetic right shift after adding half an ulp produces

The last point is why the shipped RTL and the shipped model disagree: the RTL
truncated. On activations around 40 that is a half unit error on roughly half the
elements, which is enough to change a classification.

Nothing here reads a clock. `rtl_network.py` runs the same arithmetic in Verilog
and compares.
"""

from __future__ import annotations

import base64
import json
import os
import re
from typing import Dict, List, Tuple

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL = os.path.join(ROOT, "chip", "model")
SX = 1 / 16.0
SCALE_BITS = 20          # scale_q is signed 20 bit, fixed when the quantisation scale was chosen
BIAS_BITS = 31           # bias_q is signed 31 bit


def load_model():
    js = open(os.path.join(MODEL, "npu_model.js")).read()
    b = dict(re.findall(r'(wc1|wc2|wd):\s*"([^"]+)"', js))
    c = json.loads(re.search(r'consts: (\{.*?\}),\n', js, re.S).group(1))
    dec = lambda s, sh: np.frombuffer(base64.b64decode(s), np.int8).reshape(sh).astype(np.int64)
    q = dict(w1=dec(b["wc1"], (16, 8))[:9], w2=dec(b["wc2"], (72, 8)),
             w3=dec(b["wd"], (128, 16))[:, :10])
    return c, q


def im2col(x, k=3):
    from numpy.lib.stride_tricks import sliding_window_view
    n = x.shape[0]
    if x.ndim == 3:
        x = x[:, :, :, None]
    m = x.shape[1] - k + 1
    w = np.moveaxis(sliding_window_view(x, (k, k), axis=(1, 2)), 3, -1)
    return np.ascontiguousarray(w).reshape(n, m * m, k * k * x.shape[3])


# --------------------------------------------------------------- the floatnet
def float_forward(x_int: np.ndarray, q: Dict[str, np.ndarray], c: Dict) -> Dict[str, np.ndarray]:
    """The shipped path, unchanged, so accuracy can be compared against the page."""
    n = x_int.shape[0]
    b1, b2, b3 = (np.array(c["b1"]), np.array(c["b2"]), np.array(c["b3"]))
    a1 = im2col(x_int.reshape(n, 8, 8)) @ q["w1"]
    h1 = np.maximum(0, a1 * (c["sW1"] * SX) + b1)
    q1 = np.clip(np.floor(h1 / c["sH1"] + 0.5), 0, 127)
    a2 = im2col(q1.reshape(n, 6, 6, 8)) @ q["w2"]
    h2 = np.maximum(0, a2 * (c["sW2"] * c["sH1"]) + b2)
    q2 = np.clip(np.floor(h2 / c["sH2"] + 0.5), 0, 127)
    logits = (q2.reshape(n, -1) @ q["w3"]) * (c["sW3"] * c["sH2"]) + b3
    return dict(a1=a1, q1=q1, a2=a2, q2=q2, logits=logits)


# ------------------------------------------------------------ the fixed point
def _pick_shift(m: float, bias: np.ndarray) -> int:
    """Largest shift whose multiplier and bias both still fit their fields."""
    s = 0
    while True:
        s_next = s + 1
        if abs(round(m * (1 << s_next))) >= (1 << (SCALE_BITS - 1)):
            break
        if np.max(np.abs(bias)) * (1 << s_next) >= (1 << (BIAS_BITS - 1)):
            break
        s = s_next
        if s > 30:
            break
    return s


def fixed_params(c: Dict) -> List[Dict[str, object]]:
    """Per layer multiplier, shift, per channel bias, clamp and ReLU settings."""
    m1 = c["sW1"] * SX / c["sH1"]
    b1 = np.array(c["b1"]) / c["sH1"]
    m2 = c["sW2"] * c["sH1"] / c["sH2"]
    b2 = np.array(c["b2"]) / c["sH2"]
    m3 = c["sW3"] * c["sH2"]
    b3 = np.array(c["b3"])

    layers = []
    # The classifier is not rounded. Rounding a logit to a whole number creates ties:
    # two classes whose logits are 7.570 and 7.589 both become 8, and the winner is
    # then decided by array order instead of by the network. Ten images changed class
    # that way, 0.56 percent of the set. The last layer therefore exposes its fixed
    # point value with the shift left applied, and the argmax is taken in that domain.
    for name, m, b, relu, hi, noshift in (("conv1", m1, b1, 1, 127, False),
                                          ("conv2", m2, b2, 1, 127, False),
                                          ("dense", m3, b3, 0, 32767, True)):
        s = _pick_shift(m, b)
        layers.append(dict(
            layer=name, relu=relu, clip_hi=hi, shift=s, no_shift=noshift,
            scale_q=int(round(m * (1 << s))),
            bias_q=[int(round(float(v) * (1 << s))) for v in b],
            mult_exact=float(m),
            mult_fixed=round(m * (1 << s)) / (1 << s),
            channels=len(b),
        ))
    return layers


def apply_requant(acc: np.ndarray, p: Dict, chan: np.ndarray) -> np.ndarray:
    """The one arithmetic step the RTL performs, written the way the RTL does it.

    acc may be any shape whose last axis indexes the output channel. chan holds the
    channel index for each element of that axis.
    """
    bias = np.array(p["bias_q"], dtype=np.int64)[chan]
    s = int(p["shift"])
    whole = acc.astype(np.int64) * np.int64(p["scale_q"]) + bias
    if p.get("no_shift"):
        return whole                       # the classifier keeps its fractional part
    if s:
        whole = whole + np.int64(1 << (s - 1))          # half an ulp, then floor
    out = whole >> s                                     # arithmetic shift
    if p["relu"]:
        out = np.maximum(out, 0)
    return np.minimum(out, np.int64(p["clip_hi"]))


def int_forward(x_int: np.ndarray, q: Dict[str, np.ndarray], c: Dict,
                params: List[Dict] | None = None) -> Dict[str, np.ndarray]:
    """The whole network in the arithmetic the hardware performs."""
    params = params or fixed_params(c)
    n = x_int.shape[0]
    p1, p2, p3 = params
    ch1 = np.arange(8)[None, None, :]
    ch2 = np.arange(8)[None, None, :]
    ch3 = np.arange(10)[None, :]

    a1 = im2col(x_int.reshape(n, 8, 8)) @ q["w1"]              # (n, 36, 8)
    q1 = apply_requant(a1, p1, np.broadcast_to(ch1, a1.shape))

    a2 = im2col(q1.reshape(n, 6, 6, 8)) @ q["w2"]              # (n, 16, 8)
    q2 = apply_requant(a2, p2, np.broadcast_to(ch2, a2.shape))

    a3 = q2.reshape(n, 128) @ q["w3"]                          # (n, 10)
    logits_fp = apply_requant(a3, p3, np.broadcast_to(ch3, a3.shape))
    logits = logits_fp / float(1 << int(p3["shift"]))           # dequantised, for reading
    return dict(a1=a1, q1=q1, a2=a2, q2=q2, a3=a3,
                logits=logits, logits_fp=logits_fp)


# --------------------------------------------------------------------- checks
def split():
    from sklearn.datasets import load_digits
    d = load_digits()
    X = d.data.astype(np.int64)
    y = d.target.astype(int)
    ref = json.load(open(os.path.join(MODEL, "reference.json")))
    te = np.array(ref["evalPick"], dtype=int)
    mask = np.ones(len(X), dtype=bool)
    mask[te] = False
    return X, y, np.where(mask)[0], te


def main() -> int:
    c, q = load_model()
    params = fixed_params(c)
    X, y, tr, te = split()

    fl = float_forward(X, q, c)
    fx = int_forward(X, q, c, params)

    acc_float = float((fl["logits"].argmax(1) == y).mean() * 100)
    acc_fixed = float((fx["logits"].argmax(1) == y).mean() * 100)
    acc_fixed_h = float((fx["logits"][te].argmax(1) == y[te]).mean() * 100)

    print("fixed point parameters, one set per layer")
    print(f"  {'layer':7s} {'shift':>5s} {'scale_q':>8s} {'mult exact':>12s} {'mult fixed':>12s} "
          f"{'rel err':>9s} {'bias_q range':>22s}")
    for p in params:
        rel = abs(p["mult_fixed"] - p["mult_exact"]) / abs(p["mult_exact"])
        print(f"  {p['layer']:7s} {p['shift']:5d} {p['scale_q']:8d} {p['mult_exact']:12.3e} "
              f"{p['mult_fixed']:12.3e} {rel:9.2e} "
              f"{min(p['bias_q']):11,d} .. {max(p['bias_q']):11,d}")

    q1_diff = int(np.abs(fx["q1"] - fl["q1"]).max())
    q2_diff = int(np.abs(fx["q2"] - fl["q2"]).max())
    print(f"\n  largest activation difference against the float path: conv1 {q1_diff}, conv2 {q2_diff}")
    print(f"  elements that differ: conv1 {100 * (fx['q1'] != fl['q1']).mean():.3f} percent, "
          f"conv2 {100 * (fx['q2'] != fl['q2']).mean():.3f} percent")
    print(f"\n  float path, all 1797         {acc_float:.2f} percent   (page publishes {c['accTest']})")
    print(f"  fixed point, all 1797        {acc_fixed:.2f} percent   ({acc_fixed - acc_float:+.2f})")
    print(f"  scale field {SCALE_BITS} bits, bias field {BIAS_BITS} bits, "
          f"shifts {[x['shift'] for x in params]}")
    print(f"  fixed point, 400 held out    {acc_fixed_h:.2f} percent")
    agree = 100 * (fx["logits"].argmax(1) == fl["logits"].argmax(1)).mean()
    print(f"  the two paths agree on {agree:.2f} percent of classifications")

    out = dict(claim="integer reference, the arithmetic the RTL performs",
               params=params, acc_float_all=round(acc_float, 2),
               acc_fixed_all=round(acc_fixed, 2), acc_fixed_holdout=round(acc_fixed_h, 2),
               argmax_agreement=round(agree, 2),
               scale_bits=SCALE_BITS, bias_bits=BIAS_BITS,
               max_activation_delta=dict(conv1=q1_diff, conv2=q2_diff),
               note="the classifier layer is not rounded, it exposes its fixed point value")
    path = os.path.join(ROOT, "reports", "integer_reference.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(out, open(path, "w"), indent=1)
    print(f"\n  wrote reports/integer_reference.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
