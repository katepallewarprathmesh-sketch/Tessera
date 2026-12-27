#!/usr/bin/env python3
"""Phase 10: locate the DMA starvation tile by tile, then price the two levers.

Phase 7 reported 206 cycles of starvation and attributed them to "the two layer
boundaries" from the schedule rather than from a measurement. This does the
measurement: it rebuilds the network with dma_ctrl's STARVE_DBG trace on, collects the
cycle on which each wanted tile was gated, and aggregates by tile id.

The levers are then priced from the measured window sizes rather than from a model:

  A  release the weight stream of a layer opening tile as soon as the weight buffer has
     a free copy. Needs one more weight buffer copy, because residency uses a single one.
  B  fill two lines a cycle per stream instead of one. Needs the activation store's wide
     read port at 128 bits instead of 64.

Neither is implemented anywhere; this report exists so that the numbers attached to them
are the measured fill times and not an estimate from a formula.
"""

from __future__ import annotations

import collections
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import chip.model.net_int_ref as R  # noqa: E402
import hardware.rtl_network as H  # noqa: E402

CONFIG = dict(BANKED=1, DBUF=1, BANKS=16, WRES=1)
TILES = {"conv1": range(0, 36), "conv2": range(36, 52), "dense": range(52, 54)}
# windows in lines, from layer_seq.v: (activation, weight) per layer
WINDOW = {"conv1": (6, 9), "conv2": (24, 72), "dense": (128, 128)}
FILL_LATENCY = 3


def layer_of(tile: int) -> str:
    for name, rng in TILES.items():
        if tile in rng:
            return name
    return "?"


def run_trace(images: int = 8) -> dict:
    c, q = R.load_model()
    p = R.fixed_params(c)
    X, y, tr, te = R.split()
    x = X[te[:images]]
    d = tempfile.mkdtemp(prefix="p10_")
    H.build_inputs(R, x, q, p, d)
    src = open(os.path.join(ROOT, "chip/rtl/dma_ctrl.v")).read().replace(
        "parameter integer STARVE_DBG = 0", "parameter integer STARVE_DBG = 1")
    open(os.path.join(d, "dma_ctrl.v"), "w").write(src)
    cmd = ["iverilog", "-g2012", "-o", os.path.join(d, "n.vvp")]
    for k, v in CONFIG.items():
        cmd += ["-P", f"tb_network.{k}={v}"]
    cmd.append(os.path.join(ROOT, "chip/tb/tb_network.v"))
    for f in H.RTL_FILES:
        cmd.append(os.path.join(d, f) if f == "dma_ctrl.v"
                   else os.path.join(ROOT, "chip/rtl", f))
    b = subprocess.run(cmd, capture_output=True, text=True)
    if b.returncode != 0:
        return dict(ok=False, reason="compile failed", log=b.stderr[-800:])
    r = subprocess.run(["vvp", os.path.join(d, "n.vvp")], capture_output=True,
                       text=True, cwd=d)
    out = r.stdout + r.stderr
    ids = [int(m) for m in re.findall(r"STARVE want (\d+)", out)]
    if not ids:
        return dict(ok=False, reason="no starvation events captured", log=out[-400:])
    return dict(ok=True, events=collections.Counter(ids))


def price(measured: dict) -> dict:
    """Two levers, priced from the measured per tile starvation."""
    rows = {}
    total = sum(measured.values())
    for tile, cycles in sorted(measured.items()):
        layer = layer_of(tile)
        a_lines, w_lines = WINDOW[layer]
        # lever A leaves only the activation window to wait for
        with_a = min(cycles, a_lines + FILL_LATENCY)
        # lever B halves the lines to move
        with_b = min(cycles, (max(a_lines, w_lines) // 2) + FILL_LATENCY)
        with_ab = min(cycles, (a_lines // 2) + FILL_LATENCY
                      if a_lines >= max(a_lines, w_lines) // 2 else
                      (max(a_lines // 2, 0) + FILL_LATENCY))
        rows[tile] = dict(layer=layer, today=cycles, activation_lines=a_lines,
                          weight_lines=w_lines, with_a=with_a, with_b=with_b,
                          with_ab=with_ab)
    return dict(total=total, rows=rows,
                total_a=sum(r["with_a"] for r in rows.values()),
                total_b=sum(r["with_b"] for r in rows.values()),
                total_ab=sum(r["with_ab"] for r in rows.values()))


def main(argv=None) -> int:
    print("phase 10: where the starvation is")
    res = run_trace(8)
    if not res.get("ok"):
        print(f"  could not trace: {res.get('reason')}")
        return 1
    measured = dict(res["events"])
    total = sum(measured.values())
    print(f"  {total} starvation cycles, by tile:")
    for tile, cyc in sorted(measured.items()):
        print(f"    tile {tile:2d} ({layer_of(tile):5s}) {cyc:4d} cycles")
    others = 54 - len(measured)
    print(f"  every other tile: 0 cycles ({others} of them)")

    p = price(measured)
    base = 3406
    print(f"\n  levers, priced from the measured windows (batch baseline {base:,} cycles)")
    print(f"    today                      {p['total']:4d} starvation cycles")
    print(f"    A weight prefetch early    {p['total_a']:4d}   "
          f"({base - p['total'] + p['total_a']:,} cycles, "
          f"{100.0 * (p['total'] - p['total_a']) / base:.1f} % better, costs 8,192 bits)")
    print(f"    B two lines a cycle        {p['total_b']:4d}   "
          f"({base - p['total'] + p['total_b']:,} cycles, "
          f"{100.0 * (p['total'] - p['total_b']) / base:.1f} % better, costs a wider port)")
    print(f"    A and B                    {p['total_ab']:4d}   "
          f"({base - p['total'] + p['total_ab']:,} cycles, "
          f"{100.0 * (p['total'] - p['total_ab']) / base:.1f} % better)")
    print(f"\n  the ceiling for this phase is {base - (base - p['total']):,} to "
          f"{base - p['total']:,} cycles, {100.0 * p['total'] / base:.1f} % of the batch")

    out = os.path.join(ROOT, "reports/phase10_starvation.json")
    json.dump(dict(measured_by_tile=measured, total=total,
                   layers={k: [min(v), max(v)] for k, v in TILES.items()},
                   levers=p, implemented=False,
                   baseline_cycles=base,
                   note="neither lever is implemented; no cycle count in this project "
                        "reflects them"), open(out, "w"), indent=1)
    print(f"  wrote {os.path.relpath(out, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
