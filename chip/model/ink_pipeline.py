#!/usr/bin/env python3
"""ink_pipeline.py -- a Python port of the page's drawing pipeline.

The pad in the browser turns pointer strokes into the 8 by 8 INT8 frame the array
sees, in four steps: soft round stamps at a fixed arc length spacing, crop and scale
the ink to fill the field, centre it on its centre of mass, then average 4 by 4 blocks
down to 8 by 8. Training data for hand drawn digits has to come out of exactly the
same steps, or the model learns a different problem, so this file reproduces them
and tools/audit_ui.py can check them against the real page.

Verified bit exact against window.__NPU.pipeline in the browser by
model/check_ink_port.py.
"""
import numpy as np

INK = 32
BRUSH = {1: 1.9, 2: 2.35, 3: 3.15}
SP = 0.55


def blank():
    return np.zeros(INK * INK, np.float32)


def stamp(buf, cx, cy, r, strength):
    x0 = max(0, int(np.floor(cx - r))); x1 = min(INK - 1, int(np.ceil(cx + r)))
    y0 = max(0, int(np.floor(cy - r))); y1 = min(INK - 1, int(np.ceil(cy + r)))
    if x1 < x0 or y1 < y0:
        return
    ys, xs = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    dx = xs + 0.5 - cx
    dy = ys + 0.5 - cy
    d2 = (dx * dx + dy * dy) / (r * r)
    a = np.where(d2 <= 1.0, (1.0 - d2) * strength, 0.0).astype(np.float32)
    idx = ys * INK + xs
    cur = buf[idx]                      # fancy indexing gives a copy, so write it back
    np.minimum(1.0, cur + a, out=cur)
    buf[idx] = cur


def strokes_to_ink(strokes, r):
    buf = blank()
    for st in strokes:
        if len(st) == 0:
            continue
        if len(st) == 1:
            stamp(buf, st[0][0], st[0][1], r, 0.62)
            continue
        stamp(buf, st[0][0], st[0][1], r, 0.55)
        carry = 0.0
        for i in range(1, len(st)):
            ax, ay = st[i - 1]; bx, by = st[i]
            dx, dy = bx - ax, by - ay
            ln = float(np.hypot(dx, dy))
            if ln < 1e-9:
                continue
            ux, uy = dx / ln, dy / ln
            t = SP - carry
            while t <= ln:
                stamp(buf, ax + ux * t, ay + uy * t, r, 0.55)
                t += SP
            carry = ln - (t - SP)
    return buf


def normalise_ink(buf):
    m = buf.reshape(INK, INK) > 0.10
    if not m.any():
        return None
    ys, xs = np.nonzero(m)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    side = max(bw, bh)
    scale = (INK - 3) / side
    b = buf.reshape(INK, INK)
    out = np.zeros((INK, INK), np.float32)
    cx, cy = (x0 + x1 + 1) / 2.0, (y0 + y1 + 1) / 2.0
    ys2, xs2 = np.mgrid[0:INK, 0:INK]
    sx = (xs2 + 0.5 - INK / 2) / scale + cx
    sy = (ys2 + 0.5 - INK / 2) / scale + cy
    ix = np.floor(sx).astype(int); iy = np.floor(sy).astype(int)
    ok = (ix >= 0) & (iy >= 0) & (ix < INK - 1) & (iy < INK - 1)
    fx = sx - ix; fy = sy - iy
    v = np.zeros((INK, INK), np.float32)
    iy_c = np.clip(iy, 0, INK - 2); ix_c = np.clip(ix, 0, INK - 2)
    v = (b[iy_c, ix_c] * (1 - fx) * (1 - fy) + b[iy_c, ix_c + 1] * fx * (1 - fy)
         + b[iy_c + 1, ix_c] * (1 - fx) * fy + b[iy_c + 1, ix_c + 1] * fx * fy)
    out = np.where(ok & (v > 0.02), np.minimum(1.0, v), 0.0).astype(np.float32)
    tot = out.sum()
    if tot <= 0:
        return out
    my = (out * ys2).sum() / tot
    mx = (out * xs2).sum() / tot
    sy_s = int(np.round((INK - 1) / 2 - my))
    sx_s = int(np.round((INK - 1) / 2 - mx))
    shifted = np.zeros((INK, INK), np.float32)
    ny, nx = ys2 + sy_s, xs2 + sx_s
    ok2 = (ny >= 0) & (nx >= 0) & (ny < INK) & (nx < INK)
    shifted[ny[ok2], nx[ok2]] = out[ok2]
    return shifted


def ink_to8(buf):
    b = buf.reshape(8, 4, 8, 4).sum(axis=(1, 3))
    return np.clip(np.rint(b), 0, 16).astype(np.int32).reshape(64)


def render(strokes, brush=2):
    """strokes: list of lists of (x, y) in the 0..31 ink field. Returns 64 ints."""
    r = BRUSH.get(brush, BRUSH[2])
    raw = strokes_to_ink(strokes, r)
    norm = normalise_ink(raw)
    if norm is None:
        return np.zeros(64, np.int32)
    return ink_to8(norm)
