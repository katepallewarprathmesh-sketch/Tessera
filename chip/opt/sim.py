"""cycle cost of one inference, as a function of how the array is allocated.

Every layer is one GEMM, C[M][N] = A[M][K] x B[K][N], with K streamed in a
single pass. On a systolic array of r rows by c columns an output tile costs

    (r - 1) + (K - 1) + (c - 1) + 1 = r + K + c - 2

cycles: r - 1 to fill the rows, K - 1 for the stream to reach the last of them,
c - 1 to shift across the columns, and one to retire. Those three overlaps are
what a fixed mapping throws away, and they are the whole subject of adaptive
allocation: a layer with a small K spends most of its life filling and draining.

The model is checked against the page: the fixed 8 by 8 mapping has to reproduce
2,482 cycles and 104,704 multiplies, or the numbers here mean nothing.

    python3 chip/opt/sim.py            # verification, baseline and the Pareto set
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, asdict, replace
from itertools import product
from typing import List

# ---------------------------------------------------------------- the workload
# Shapes are read from the RTL parameters and the exported model, not invented:
# npu_top.v fixes N = 8, IMG = 8, MAP = 6, MAP2 = 4, and the classifier is 10 wide.
MESH = 64          # PEs in the array, 8 x 8
DIGITS = 8         # a strip is 8 digits and they share every pass


@dataclass(frozen=True)
class Layer:
    tag: str
    M: int         # output rows, one per output value
    K: int         # reduction depth, streamed
    N: int         # output columns
    weights: int   # INT8 weight bytes held for one column tile


LAYERS: List[Layer] = [
    Layer("conv1", DIGITS * 36, 9, 8, 9 * 8),
    Layer("conv2", DIGITS * 16, 72, 8, 72 * 8),
    Layer("dense", DIGITS, 128, 10, 128 * 10),
]


@dataclass(frozen=True)
class Policy:
    """How the 64 PEs are handed to one layer."""

    rows: int = 8
    cols: int = 8
    subarrays: int = 1   # identical sub-arrays, each rows by cols
    pack: bool = False   # let the next tile's rows arrive while this one drains
    weights_resident: bool = False   # keep the weight block on chip across tiles

    def pes(self) -> int:
        return self.rows * self.cols * self.subarrays


# ------------------------------------------------------------------- costing
def tile_lengths(layer: Layer, pol: Policy) -> List[int]:
    """Cycles for every output tile, ragged edges included."""
    out = []
    for mt in range(math.ceil(layer.M / pol.rows)):
        rows = min(pol.rows, layer.M - mt * pol.rows)
        for nt in range(math.ceil(layer.N / pol.cols)):
            cols = min(pol.cols, layer.N - nt * pol.cols)
            out.append(rows + layer.K + cols - 2)
    return out


def cycles(layer: Layer, pol: Policy) -> int:
    """Wall cycles for the layer once its tiles are spread over the sub-arrays."""
    tiles = tile_lengths(layer, pol)
    if pol.pack:
        # The ramp is paid once per sub-array instead of once per tile: rows of the
        # next tile start entering while the last ones of the current tile drain, so
        # only the steady K part is charged per tile.
        ramps = (pol.rows - 1) + (pol.cols - 1)
        per_sub = math.ceil(len(tiles) / pol.subarrays)
        return per_sub * layer.K + ramps
    # Uneven tiles, so hand the longest first and take the busiest sub-array.
    bins = [0] * pol.subarrays
    for length in sorted(tiles, reverse=True):
        bins[bins.index(min(bins))] += length
    return max(bins)


def macs(layer: Layer) -> int:
    return layer.M * layer.K * layer.N


def weight_traffic(layer: Layer, pol: Policy) -> int:
    """INT8 bytes pulled from memory for the weight operand.

    A weight byte stays put for `rows` multiplies inside a tile. Across tiles the
    block is the same for every row tile and every digit, so it is reloaded once
    per tile unless a resident buffer holds it.
    """
    tiles = math.ceil(layer.M / pol.rows) * math.ceil(layer.N / pol.cols)
    if pol.weights_resident:
        return layer.weights
    # One tile needs the K by cols weight block, and a weight byte is held for the
    # whole tile so it feeds `rows` multiplies before it is replaced. Every sub-array
    # needs its own copy, but they are the same bytes, so fetch once and broadcast.
    block = layer.K * pol.cols
    return tiles * block


def act_traffic(layer: Layer, pol: Policy) -> int:
    """Activation bytes: each input row is read once per output column tile."""
    return layer.M * layer.K * math.ceil(layer.N / pol.cols)


def cost(pol_by_layer: List[Policy]) -> dict:
    rows = []
    for layer, pol in zip(LAYERS, pol_by_layer):
        c = cycles(layer, pol)
        real = macs(layer)
        rows.append(dict(
            layer=layer.tag, rows=pol.rows, cols=pol.cols, subs=pol.subarrays,
            pack=pol.pack, resident=pol.weights_resident,
            cycles=c, macs=real,
            slots=c * MESH,
            util=real / (c * MESH),
            w_bytes=weight_traffic(layer, pol),
            a_bytes=act_traffic(layer, pol),
        ))
    return dict(
        layers=rows,
        cycles=sum(r["cycles"] for r in rows),
        macs=sum(r["macs"] for r in rows),
        slots=sum(r["slots"] for r in rows),
        w_bytes=sum(r["w_bytes"] for r in rows),
        a_bytes=sum(r["a_bytes"] for r in rows),
    )


BASELINE = [Policy(8, 8, 1, False, False) for _ in LAYERS]


def verify() -> None:
    """The fixed mapping has to land on the numbers the page computes live."""
    got = cost(BASELINE)
    assert got["cycles"] == 2482, got["cycles"]
    assert got["macs"] == 104704, got["macs"]
    per = {r["layer"]: r["cycles"] for r in got["layers"]}
    assert per == {"conv1": 828, "conv2": 1376, "dense": 278}, per


# ---------------------------------------------------------------- the search
def legal(pol: Policy) -> bool:
    return pol.rows >= 1 and pol.cols >= 1 and pol.pes() <= MESH


def candidates(layer: Layer):
    for rows, cols in product((1, 2, 4, 8), (1, 2, 4, 8)):
        if rows * cols > MESH:
            continue
        subs = MESH // (rows * cols)
        for pack in (False, True):
            for resident in (False, True):
                yield Policy(rows, cols, subs, pack, resident)


def per_layer_best(layer: Layer, key):
    """Layers run in sequence, so the best policy for each is independent."""
    best = None
    for pol in candidates(layer):
        c = cycles(layer, pol)
        v = key(layer, pol, c)
        if best is None or v < best[0]:
            best = (v, pol)
    return best[1]


def show(title: str, res: dict, base: dict) -> None:
    print(f"\n{title}")
    print(f"  {'layer':7s} {'alloc':>10s} {'cycles':>8s} {'vs base':>8s} {'util':>6s} "
          f"{'w bytes':>9s} {'a bytes':>10s}")
    for r in res["layers"]:
        b = next(x for x in base["layers"] if x["layer"] == r["layer"])
        alloc = f"{r['rows']}x{r['cols']}x{r['subs']}" + ("p" if r["pack"] else "") + \
                ("r" if r["resident"] else "")
        print(f"  {r['layer']:7s} {alloc:>10s} {r['cycles']:8,d} "
              f"{100 * (1 - r['cycles'] / b['cycles']):7.1f}% {100 * r['util']:5.1f}% "
              f"{r['w_bytes']:9,d} {r['a_bytes']:10,d}")
    print(f"  {'total':7s} {'':>10s} {res['cycles']:8,d} "
          f"{100 * (1 - res['cycles'] / base['cycles']):7.1f}% "
          f"{100 * res['macs'] / (res['cycles'] * MESH):5.1f}% "
          f"{res['w_bytes']:9,d} {res['a_bytes']:10,d}")


# --------------------------------------------------------------- B, sparsity
# Measured, not assumed: a full pass on the page reports 894 of 2,304 activation
# values exactly zero after ReLU and 41,801 of 104,704 multiplies clock gated. The
# exported weights are dense, 0.0 percent zeros in conv 1 and 0.9 percent in conv 2
# and dense, so no structured sparsity is free today.
GATED_MACS = 41_801
REAL_MACS = 104_704
ACT_ZERO = 894 / 2304


def sparsity_headroom(base: dict) -> None:
    print("\nB, sparsity")
    print(f"  exact activation zeros gated today     {GATED_MACS:,} of {REAL_MACS:,} multiplies "
          f"({100 * GATED_MACS / REAL_MACS:.1f} percent), power saved, cycles unchanged")
    print(f"  activation values that are zero        {ACT_ZERO * 100:.0f} percent, unchanged by any alloc")
    print("  weights exactly zero                   0.0 to 0.9 percent, so 2 of 4 is not free")
    k_half = 0
    for layer, r in zip(LAYERS, base["layers"]):
        if layer.K % 4:
            print(f"  {layer.tag:7s} K {layer.K} is not a multiple of 4, structured 2 of 4 cannot apply")
            continue
        saved = r["cycles"] // 2
        k_half += saved
        print(f"  {layer.tag:7s} 2 of 4 along K would near halve {r['cycles']:,} cycles to about "
              f"{r['cycles'] - saved:,}, but only after pruning and proving accuracy held")
    print(f"  ceiling if 2 of 4 holds accuracy       about {k_half:,} cycles, "
          f"{100 * k_half / base['cycles']:.1f} percent of the baseline, unproven until retrained")


def main() -> None:
    verify()
    base = cost(BASELINE)
    print("fixed 8 by 8 mapping, reproduces the page exactly: "
          f"{base['cycles']:,} cycles, {base['macs']:,} multiplies, "
          f"{100 * base['macs'] / (base['cycles'] * MESH):.1f} percent of PE slots used")
    for r in base["layers"]:
        ramp = r["cycles"] - r["macs"] / MESH
        print(f"  {r['layer']:7s} {r['cycles']:6,d} cycles, {100 * r['util']:5.1f} percent used, "
              f"{ramp:6.0f} cycles of the run went on filling and draining")

    fastest = [per_layer_best(L, lambda L, p, c: c) for L in LAYERS]
    show("A, fastest allocation cycles only, ignoring data movement", cost(fastest), base)

    def bytes_first(L, p, c):
        return weight_traffic(L, p) + act_traffic(L, p)

    leanest = [per_layer_best(L, bytes_first) for L in LAYERS]
    show("C, least data movement regardless of cycles", cost(leanest), base)

    # Balance the two: cycles times bytes, the trade a real policy has to make.
    def balanced(L, p, c):
        return c * (weight_traffic(L, p) + act_traffic(L, p))

    both = [per_layer_best(L, balanced) for L in LAYERS]
    show("A and C balanced: fewest cycles per byte moved", cost(both), base)

    sparsity_headroom(base)

    out = dict(baseline=base, fastest=cost(fastest), leanest=cost(leanest), balanced=cost(both))
    with open("chip/opt/pareto.json", "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote chip/opt/pareto.json")


if __name__ == "__main__":
    main()
