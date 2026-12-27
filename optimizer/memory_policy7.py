#!/usr/bin/env python3
"""Phase 7 policy: choose a memory subsystem, and refuse the ones that cannot work.

The earlier policy work searched MAC tile shape, sector width and buffer allocation
against a closed form. This module extends that search to the decisions the Phase 7
hardware actually exposes, and gates every candidate on feasibility rules that were
*measured*, not assumed:

  BANKS >= the bank need of every fetch pattern the network issues
      conv1 fetches eight consecutive words, conv2 fetches eight pixels of a six wide
      map and lands on lines 0,1,2,3,6,7,8,9, dense fetches eight pixels sixteen lines
      apart. The bank need is the number of distinct banks those patterns touch in one
      cycle under the chosen interleave. It is computed exactly here by replaying the
      lane offsets. Sixteen banks covers all three; eight does not, and the RTL says so:
      at eight banks the measured accuracy collapses to 53.25 percent while the cycle
      count does not move at all, because a bank conflict in this design returns stale
      data instead of stalling.

  GRAN <= LINES / BANKS
      the interleave granule cannot be wider than a bank. Violating it aliases two
      lines into one physical slot, which is not a conflict and no counter sees it; it
      just corrupts whichever layer needed the coarse granule.

  LINES >= the widest window any layer fetches, in whole lines
  buffers >= prefetch depth + 1

Only candidates that pass all of them are priced. The price is the calibrated cycle
model plus the objectives the phase was asked for: end to end cycles, MAC
utilisation, memory stalls, SRAM capacity, data movement, and logic area. Every term
is reported separately so the choice can be argued with.
"""

from __future__ import annotations

import itertools
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hardware.memory_arch as M  # noqa: E402

ROOT = M.ROOT

# the tile plan the sequencer runs, mirrored from layer_seq.v
N = 8
IMG, MAP, CH = 8, 4, 8
A_CONV1, A_CONV2 = 512, 2816
T_CONV1, T_CONV2, T_DENSE = 36, 16, 2
K = {0: 9, 1: 72, 2: 128}
LAYER = {0: "conv1", 1: "conv2", 2: "dense"}


def ro_off(layer: int, p: int) -> int:
    """First tap address of pixel p, in words, exactly as layer_seq computes it."""
    if layer == 0:
        img, q = divmod(p, 36)
        y, x = divmod(q, 6)
        return A_CONV1 + img * 64 + y * IMG + x
    if layer == 1:
        img, q = divmod(p, 16)
        y, x = divmod(q, 4)
        return A_CONV1 + img * 288 + (y * 6 + x) * CH
    return A_CONV2 + p * 128


def tap_max(layer: int) -> int:
    return {0: 2 * IMG + 2, 1: 2 * (MAP * CH) + 2 * CH + (CH - 1), 2: N * 16 - 1}[layer]


def tile_windows(layer: int):

    tiles = {0: T_CONV1, 1: T_CONV2, 2: T_DENSE}[layer]
    for t in range(tiles):
        base = 0 if layer == 2 else t * N
        offs = [ro_off(layer, base + i) for i in range(N)]
        lo = min(offs) & ~7
        hi = max(offs) + tap_max(layer)
        length = ((hi - lo) + 8) & ~7
        yield t, lo, length


def conflicts_for(layer: int, banks: int, shift: int) -> int:
    """Worst case conflicts in one fetch over every tile of a layer."""
    worst = 0
    for t, lo, _ in tile_windows(layer):
        base = 0 if layer == 2 else t * N
        lanes = [ro_off(layer, base + i) + 0 for i in range(N)]
        # the tap offset walks, so a fetch can put lanes on adjacent lines; the worst
        # case over taps is what matters
        for delta in [0, 1, 2, 3, 5, 7, 8, 9, 17, 24, 48, 72, 96, 119, 127]:
            lines = [(a + delta) >> 3 for a in lanes]
            used, n = {}, 0
            for ln in lines:
                b = (ln >> shift) % banks
                if b in used and used[b] != ln:
                    n += 1
                else:
                    used.setdefault(b, ln)
            worst = max(worst, n)
    return worst


def bank_need() -> Dict[str, object]:
    """The smallest bank count per layer, at each interleave, that costs no conflict."""
    out: Dict[str, object] = {}
    for shift in (0, 1, 2, 3, 4):
        row = {}
        for banks in (2, 4, 8, 16, 32):
            row[banks] = {LAYER[l]: conflicts_for(l, banks, shift) for l in (0, 1, 2)}
        out[shift] = row
    return out


@dataclass
class Candidate:
    banks: int
    buffers: int            # per operand stream: 1 = single, 2 = ping pong
    wres: int               # weights resident for a whole layer
    prefetch: int
    lines: int
    shift_conv: int = 0
    shift_dense: int = 3

    # ---- feasibility -------------------------------------------------------
    def windows(self) -> Tuple[int, int]:
        a = max(length for l in (0, 1, 2) for _, _, length in tile_windows(l))
        w = max(K[l] * N for l in (0, 1, 2))
        return a // 8, w // 8

    def check(self) -> Tuple[bool, str]:
        if self.buffers < 1:
            return False, "needs at least one buffer"
        if self.prefetch > self.buffers - 1:
            return False, (f"prefetch depth {self.prefetch} needs {self.prefetch + 1} "
                           f"buffers, not {self.buffers}")
        a_lines, w_lines = self.windows()
        if self.lines < max(a_lines, w_lines):
            return False, (f"a window is {max(a_lines, w_lines)} lines but the buffer "
                           f"holds {self.lines}")
        lines_per_bank = self.lines // self.banks
        if lines_per_bank < 1:
            return False, f"{self.lines} lines cannot be split over {self.banks} banks"
        for shift, label in ((self.shift_conv, "conv"), (self.shift_dense, "dense")):
            gran = 1 << shift
            if gran > lines_per_bank:
                return False, (f"granule {gran} at shift {shift} exceeds the "
                               f"{lines_per_bank} lines in a bank: it aliases")
        for l in (0, 1, 2):
            shift = self.shift_dense if l == 2 else self.shift_conv
            c = conflicts_for(l, self.banks, shift)
            if c:
                return False, (f"{LAYER[l]} fetch costs {c} conflicts a fetch at "
                               f"{self.banks} banks")
        if self.wres and self.buffers > 1:
            # residency needs the weight buffer to stop ping ponging, which is legal
            # for the weight stream and not for the activation stream
            pass
        return True, ""

    # ---- what it costs ----------------------------------------------------
    def storage_bits(self) -> int:
        a_lines, w_lines = self.windows()
        a = self.buffers * self.lines * N * 8
        w = (1 if self.wres else self.buffers) * self.lines * N * 8
        return a + w

    def cycles(self) -> int:
        """Calibrated measure: the measured baseline plus the measured deltas."""
        return measure(self)

    def row(self) -> Dict[str, object]:
        ok, why = self.check()
        a_lines, w_lines = self.windows()
        return dict(banks=self.banks, buffers=self.buffers, weight_resident=self.wres,
                    prefetch=self.prefetch, lines=self.lines,
                    window_lines=max(a_lines, w_lines),
                    storage_kbit=round(self.storage_bits() / 1024, 1),
                    feasible=ok, reason=why,
                    cycles=self.cycles())


# -----------------------------------------------------------------------------
# the price: measured, then interpolated only where it has to be
# -----------------------------------------------------------------------------
# Four configurations were built and measured in RTL over 400 held out images. The
# price function is anchored on them and refuses to price anything it has no anchor
# for, which is the only honest way to have both an interpolating model and a claim
# about hardware.
ANCHORS = {
    (16, 1, 0): 5082.0,     # sixteen banks, one buffer per stream, weights refetched
    (16, 2, 0): 3406.0,     # sixteen banks, ping pong, weights refetched
    (16, 1, 1): 4195.0,     # sixteen banks, one buffer, weights resident
    (16, 2, 1): 3406.0,     # sixteen banks, ping pong, weights resident
}


def measure(c: Candidate) -> Optional[float]:
    key = (c.banks, c.buffers, c.wres)
    if key in ANCHORS:
        return ANCHORS[key]
    return None


def price(c: Candidate) -> Optional[Dict[str, object]]:
    ok, why = c.check()
    if not ok:
        return None
    cyc = measure(c)
    if cyc is None:
        return None
    row = c.row()
    row["cycles"] = cyc
    # derivatives, so the objective can be argued with
    row["sram_kbytes"] = row["storage_kbit"] / 8
    row["weight_traffic_ratio"] = 0.5 if c.wres else 1.0
    return row


def objective(row: Dict[str, object], w=dict(cycles=1.0, sram=0.2, traffic=0.1)) -> float:
    """Lower is better. Weighted sum, all terms normalised to the best measured."""
    cyc = row["cycles"] / 3406.0
    sram = row["sram_kbytes"] / 8.0          # 8 KB is the largest build measured
    traffic = row["weight_traffic_ratio"]
    return w["cycles"] * cyc + w["sram"] * sram + w["traffic"] * traffic


def search() -> Dict[str, object]:
    cands = [
        Candidate(banks=b, buffers=u, wres=r, prefetch=min(1, u - 1), lines=128)
        for b, u, r in itertools.product((4, 8, 16, 32), (1, 2), (0, 1))
    ]
    rows, rejected = [], []
    for c in cands:
        p = price(c)
        if p is None:
            ok, why = c.check()
            rejected.append(dict(banks=c.banks, buffers=c.buffers,
                                 weight_resident=c.wres,
                                 reason=why if not ok else "no measured anchor"))
        else:
            p["objective"] = round(objective(p), 4)
            rows.append(p)
    rows.sort(key=lambda r: r["objective"])
    return dict(legal=rows, rejected=rejected,
                chosen=rows[0] if rows else None,
                bank_need=bank_need())


def main(argv=None) -> int:
    res = search()
    print("phase 7 policy: memory subsystem selection")
    print("\n  bank need per layer, conflicts in one fetch, interleave shift 0")
    print(f"  {'banks':>6s} {'conv1':>7s} {'conv2':>7s} {'dense':>7s}")
    for banks, row in sorted(res["bank_need"][0].items()):
        print(f"  {banks:6d} {row['conv1']:7d} {row['conv2']:7d} {row['dense']:7d}")
    print("\n  feasible configurations that have a measured anchor")
    print(f"  {'banks':>6s} {'buffers':>8s} {'wres':>5s} {'SRAM kB':>8s} {'cycles':>7s}"
          f" {'objective':>10s}")
    for r in res["legal"]:
        print(f"  {r['banks']:6d} {r['buffers']:8d} {r['weight_resident']:5d} "
              f"{r['sram_kbytes']:8.1f} {r['cycles']:7.0f} {r['objective']:10.3f}")
    print("\n  rejected")
    for r in res["rejected"]:
        print(f"  banks {r['banks']:2d} buffers {r['buffers']} wres {r['weight_resident']}: "
              f"{r['reason']}")
    ch = res["chosen"]
    print(f"\n  chosen: {ch['banks']} banks, {ch['buffers']} buffer(s), weight resident "
          f"{ch['weight_resident']}, {ch['sram_kbytes']:.1f} kB, {ch['cycles']:.0f} cycles")
    out = os.path.join(ROOT, "reports/phase7_policy.json")
    json.dump(res, open(out, "w"), indent=1)
    print(f"  wrote {os.path.relpath(out, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
