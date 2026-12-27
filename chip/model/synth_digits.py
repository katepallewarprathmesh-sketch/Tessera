#!/usr/bin/env python3
"""synth_digits.py -- hand drawn training glyphs, made through the page's own pad.

A stroke skeleton per digit shape, jittered the way a hand jitters it: slant, scale,
rotation, translation, per point noise, and any of the three brush weights. Rendered
through model/ink_pipeline.py, which is a bit exact port of the browser pad.

The point of the different 4 topologies is that the open topped 4 is what the pad was
getting wrong: with the top open it collapses towards a 1 after the crop and centre
step, and with a heavy brush the bar smears into the stem. So the model has to see
open top, closed top, and heavy fours, drawn several ways, not one canonical shape.

These templates are deliberately NOT the ones in tools/check_page.py. The harness
gallery stays unseen so it can still measure the result honestly.
"""
import numpy as np
import ink_pipeline as IP

# each entry: (list of polylines in the 0..31 ink field)
SHAPES = {
    0: [
        [[(16, 4), (10, 9), (8, 16), (10, 24), (16, 28), (22, 24), (24, 16), (22, 9), (16, 4)]],
        [[(15, 5), (11, 12), (11, 21), (15, 27), (20, 26), (23, 20), (23, 11), (18, 5), (15, 5)]],
    ],
    1: [
        [[(16, 4), (16, 28)]],
        [[(13, 8), (16, 4), (16, 28)]],
        [[(16, 4), (16, 28)], [(12, 27), (20, 27)]],
        # the printed serif one: flag and base bar together. Without this the pad
        # read it as a 2, because the flag curves like the top of a 2 and the base
        # bar closes it off like the foot of a 2.
        [[(13, 8), (16, 4), (16, 27)], [(12, 27), (20, 27)]],
        [[(11, 10), (16, 5), (16, 26)], [(10, 28), (21, 28)]],
        [[(11, 27), (21, 27)], [(16, 4), (16, 27)]],
    ],
    2: [
        [[(9, 9), (13, 5), (19, 5), (22, 10), (21, 15), (9, 26), (24, 26)]],
        [[(10, 8), (16, 4), (21, 8), (20, 14), (9, 25), (23, 27)]],
    ],
    3: [
        [[(9, 7), (16, 4), (22, 8), (20, 14), (14, 16), (21, 19), (22, 25), (15, 28), (9, 25)]],
        [[(10, 6), (20, 6), (19, 13), (13, 16), (20, 19), (20, 26), (10, 27)]],
    ],
    4: [
        # open top: the shape the pad kept getting wrong
        [[(21, 5), (9, 19), (25, 19), (21, 5), (21, 28)]],
        [[(21, 5), (9, 19), (25, 19)], [(21, 5), (21, 28)]],
        [[(22, 4), (10, 18), (23, 18)], [(22, 18), (22, 28)]],
        # closed top triangle
        [[(9, 5), (9, 27)], [(9, 5), (23, 17)], [(23, 17), (23, 28)], [(8, 17), (25, 17)]],
        # heavy, bar drawn last
        [[(22, 5), (22, 27)], [(22, 18), (7, 18)], [(22, 5), (10, 19)]],
        # narrow and upright, bar just under the top
        [[(20, 5), (11, 20), (24, 20)], [(20, 5), (20, 28)]],
    ],
    5: [
        [[(23, 5), (10, 5), (10, 14), (18, 14), (22, 18), (21, 25), (14, 28), (9, 25)]],
        [[(22, 4), (10, 4), (11, 15), (19, 15), (22, 20), (19, 26), (11, 27)]],
    ],
    6: [
        [[(22, 5), (13, 9), (9, 18), (10, 25), (16, 28), (22, 24), (21, 17), (15, 15), (10, 18)]],
        [[(21, 4), (14, 10), (10, 19), (12, 26), (18, 27), (22, 22), (17, 16), (11, 18)]],
    ],
    7: [
        [[(9, 5), (24, 5), (13, 28)]],
        [[(9, 6), (25, 6), (14, 26)], [(17, 15), (22, 24)]],
    ],
    8: [
        [[(16, 4), (10, 9), (12, 15), (16, 16), (22, 13), (21, 7), (16, 4)],
          [(16, 16), (21, 20), (20, 26), (16, 28), (11, 26), (11, 20), (16, 16)]],
        [[(16, 5), (11, 8), (13, 15), (20, 16), (22, 10), (17, 5), (12, 10), (13, 16),
          (20, 21), (21, 26), (16, 28), (11, 25), (12, 19), (16, 16)]],
    ],
    9: [
        [[(22, 10), (17, 5), (11, 8), (11, 14), (17, 16), (22, 12), (22, 5)],
          [(22, 12), (21, 28)]],
        [[(21, 9), (16, 4), (11, 9), (14, 15), (20, 13), (21, 7)], [(20, 14), (20, 28)]],
    ],
}


def jitter(stroke, rng, scale=1.0, rot=0.0, shear=0.0, dx=0.0, dy=0.0, noise=0.35):
    out = []
    c, s = np.cos(rot), np.sin(rot)
    for x, y in stroke:
        px, py = x - 16.0, y - 16.0
        px *= scale; py *= scale
        px += shear * py
        rx, ry = px * c - py * s, px * s + py * c
        out.append((rx + 16.0 + dx + rng.normal(0, noise),
                    ry + 16.0 + dy + rng.normal(0, noise)))
    return out


def render_digit(d, rng, brush=None):
    """One glyph: a stroke skeleton with a hand's worth of error, through the pad."""
    shape = SHAPES[d][rng.integers(len(SHAPES[d]))]
    scale = rng.uniform(0.88, 1.10)
    rot = np.deg2rad(rng.uniform(-7, 7))
    shear = rng.uniform(-0.12, 0.12)
    dx, dy = rng.uniform(-1.6, 1.6), rng.uniform(-1.6, 1.6)
    strokes = []
    for st in shape:
        pts = jitter(st, rng, scale, rot, shear, dx, dy)
        pts = [(min(30.5, max(1.0, p[0])), min(30.5, max(1.0, p[1]))) for p in pts]
        # a hand is not a ruler: resample the polyline with a little wobble
        dense = []
        for a, b in zip(pts[:-1], pts[1:]):
            n = max(1, int(np.hypot(b[0] - a[0], b[1] - a[1]) / 1.4))
            for k in range(n):
                t = k / n
                dense.append((a[0] + (b[0] - a[0]) * t + rng.normal(0, 0.18),
                              a[1] + (b[1] - a[1]) * t + rng.normal(0, 0.18)))
        dense.append(pts[-1])
        strokes.append(dense)
    b = brush if brush is not None else int(rng.integers(1, 4))
    return IP.render(strokes, b), b


def make_set(n_per_class, seed=11):
    rng = np.random.default_rng(seed)
    X, y = [], []
    for d in range(10):
        for _ in range(n_per_class):
            px, _b = render_digit(d, rng)
            X.append(px); y.append(d)
    return np.array(X, np.int32), np.array(y, np.int64)
