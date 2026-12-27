"""Phase 4: put memory in the joint allocation, then see if it pays.

The optimiser until now allocated MACs, tiles, dataflow and residency against an
analytical cycle count that assumed memory was free. It is not free: the model in
`hardware/memory_arch.py` says a one bank store starves the mesh by 4.7x and that
a single buffer cannot hide any transfer at all. So bank count, buffer copies and
whether the whole weight block stays resident belong in the same allocation
problem as the tiles, because they trade against each other.

What is searched
----------------
Per layer: the actions the shipped optimiser already searches (tile, dataflow,
residency, k split, subarray bands, packing). Per design: the memory
configuration, banks in {1, 2, 4, 8, 16}, one or two buffers, weights resident or
streamed, sized to the scratchpad the array declares. Both are searched together
by coordinate descent, one pass over the layers, one over the memory, repeated
until neither improves.

The whole thing is table driven. Each layer's actions are simulated once, because
a layer's cost does not depend on what any other layer chose, and after that a
combination is a sum. That is the difference between a search that takes forty
seconds per workload and one that takes four.

What it is compared against
---------------------------
Three things a reasonable engineer would build, not straw men:

  textbook tiling + generous memory   analytical tiling per layer, 8 banks,
                                      double buffered. Memory done right, mapping
                                      done by the rule.
  textbook tiling + minimal memory    analytical tiling, 1 bank, single buffer.
  shipped search + generous memory    every layer coordinate descended over the
                                      full action set, memory fixed at its best.

The joint search has to beat all three on the same objective with the same
legality rules. Where it does not, that is reported too: on a compute bound
network with enough bandwidth, the mapping does not care how many banks it has,
and pretending otherwise would be the kind of claim this project is trying not to
make.

Every number here is analytical. `hardware/rtl_network.py` is what establishes
that the datapath these proposals describe is correct.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from math import ceil
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from benchmarks import ORDER, UNSEEN, load                             # noqa: E402
from hardware.cycle_simulator import ArraySpec, Cost, simulate_layer   # noqa: E402
from hardware.memory_arch import (MemConfig, TileStream, simulate_memory)  # noqa: E402
from models.policy_network import ACTIONS, Action                       # noqa: E402
from models.workload_parser import Graph, Node                          # noqa: E402
from training.reward_function import (Baseline, Weights, baseline_for,   # noqa: E402
                                      objective)
from environment.mac_optimization_env import mapping_from_action         # noqa: E402
from optimizer.tile_optimizer import analytical_tiling                   # noqa: E402

SHORTLIST = 24          # per layer, for the refinement pass


# -----------------------------------------------------------------------------
# memory configurations that fit the array's declared scratchpad
# -----------------------------------------------------------------------------


def mem_config_for(spec: ArraySpec, banks: int, double_buffered: bool,
                   weight_resident: bool = True,
                   dma_bytes_per_cycle: int = 8) -> MemConfig:
    """Sizes come from the scratchpad budget; banks and buffering are the choices.

    The design has `local_bytes` and it has to live inside them, so a
    configuration that does not fit is illegal rather than astronomically
    expensive. That is what stops the search from buying its way out.
    """
    total = spec.local_bytes
    return MemConfig(banks=banks, double_buffered=double_buffered,
                     prefetch_depth=(1 if double_buffered else 0),
                     dma_bytes_per_cycle=dma_bytes_per_cycle,
                     weight_buffer_bytes=max(256, total // 4),
                     act_buffer_bytes=max(512, (3 * total) // 4),
                     weight_resident=weight_resident)


def mem_grid(spec: ArraySpec, dma: int = 8) -> Tuple[MemConfig, ...]:
    return tuple(
        mem_config_for(spec, b, db, res, dma)
        for b in (1, 2, 4, 8, 16)
        for db in (False, True)
        for res in (True, False)
    )


# -----------------------------------------------------------------------------
# per layer tables
# -----------------------------------------------------------------------------


@dataclass
class LayerRow:
    action: Action
    cost: Cost
    stream: TileStream


_TABLES: Dict[Tuple, List[LayerRow]] = {}


def table_for(node: Node, spec: ArraySpec) -> List[LayerRow]:
    key = (node.tag, node.M, node.K, node.N, spec.rows, spec.cols,
           spec.local_bytes, spec.precision, spec.dram_bw)
    hit = _TABLES.get(key)
    if hit is not None:
        return hit
    rows: List[LayerRow] = []
    for a in ACTIONS:
        mp = mapping_from_action(a, node.M, node.K, node.N, spec)
        c = simulate_layer(node.tag, node.M, node.K, node.N, spec, mp)
        if not c.feasible:
            continue
        tm = min(mp.tm or spec.rows, spec.rows)
        tn = min(mp.tn or spec.cols, spec.cols)
        tk = mp.tk or node.K
        tiles = max(1, ceil(node.M / tm) * ceil(node.N / tn) * ceil(node.K / tk))
        mesh = (tm - 1) + (tk - 1) + (tn - 1) + 1
        rows.append(LayerRow(a, c, TileStream(name=node.tag, tiles=tiles, rows=tm,
                                              klen=tk, cols=tn,
                                              mesh_cycles=max(1, mesh))))
    if not rows:
        alt = analytical_tiling(spec, node.M, node.K, node.N)
        mp = mapping_from_action(alt, node.M, node.K, node.N, spec)
        c = simulate_layer(node.tag, node.M, node.K, node.N, spec, mp)
        rows = [LayerRow(alt, c, TileStream(node.tag, 1, spec.rows, node.K, spec.cols, 1))]
    _TABLES[key] = rows
    return rows


def pick(rows: Sequence[LayerRow], action: Action) -> Optional[LayerRow]:
    for r in rows:
        if r.action == action:
            return r
    return None


def analytical_rows(graph: Graph, spec: ArraySpec) -> List[LayerRow]:
    out = []
    for n in graph.nodes:
        rows = table_for(n, spec)
        want = analytical_tiling(spec, n.M, n.K, n.N)
        out.append(pick(rows, want) or rows[0])
    return out


# -----------------------------------------------------------------------------
# pricing
# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Priced:
    """The numbers the objective reads, with stalls already inside the cycles."""

    cycles: int
    macs: int
    pes: int
    energy_pj: float
    dram_bytes: int
    feasible: bool = True

    @property
    def util(self) -> float:
        return self.macs / (self.cycles * self.pes) if self.cycles and self.pes else 0.0


@dataclass
class Joint:
    rows: List[LayerRow]
    mem: MemConfig
    cycles: int
    compute: int
    stall: int
    util: float
    dram: int
    j: float
    label: str = ""
    evaluations: int = 0

    @property
    def actions(self) -> List[Action]:
        return [r.action for r in self.rows]

    def row(self) -> Dict[str, object]:
        return dict(label=self.label, cycles=self.cycles, compute=self.compute,
                    stall=self.stall, util=round(self.util, 4), dram=self.dram,
                    banks=self.mem.banks, double_buffered=self.mem.double_buffered,
                    prefetch=self.mem.prefetch_depth,
                    weights_resident=self.mem.weight_resident,
                    dma_bw=self.mem.dma_bytes_per_cycle,
                    j=round(self.j, 4), evaluations=self.evaluations,
                    actions=[str(r.action) for r in self.rows])


def price(rows: Sequence[LayerRow], mem: MemConfig, base: Baseline,
          w: Weights) -> Optional[Joint]:
    """Cycles and objective for one mapping and one memory configuration."""
    streams = [r.stream for r in rows]
    res = simulate_memory(streams, mem)
    if not res.fits:
        return None
    macs = sum(r.cost.macs for r in rows)
    pes = rows[0].cost.pes if rows else 0
    energy = sum(r.cost.energy_pj for r in rows)
    priced = _Priced(cycles=res.cycles, macs=macs, pes=pes, energy_pj=energy,
                     dram_bytes=res.dram_bytes)
    j = objective(priced, base, w)
    return Joint(list(rows), mem, res.cycles, res.compute_cycles, res.stall_cycles,
                 priced.util, res.dram_bytes, j)


def best_memory(rows: Sequence[LayerRow], base: Baseline, w: Weights,
                grid: Sequence[MemConfig]) -> Tuple[Optional[Joint], int]:
    best, evals = None, 0
    for mem in grid:
        cand = price(rows, mem, base, w)
        evals += 1
        if cand is not None and (best is None or cand.j < best.j - 1e-12):
            best = cand
    return best, evals


# -----------------------------------------------------------------------------
# searches
# -----------------------------------------------------------------------------


def _descend(graph: Graph, spec: ArraySpec, base: Baseline, w: Weights,
             start: Sequence[LayerRow], mem: MemConfig, passes: int,
             shortlist: Optional[int] = None) -> Tuple[Joint, int]:
    """Coordinate descent over the layers with the memory held fixed."""
    tables = [table_for(n, spec) for n in graph.nodes]
    if shortlist:
        tables = [sorted(t, key=lambda r: r.cost.cycles)[:shortlist] for t in tables]
    cur = [pick(tables[i], r.action) or tables[i][0] for i, r in enumerate(start)]
    best = price(cur, mem, base, w)
    evals = 1
    if best is None:
        return Joint(list(start), mem, 0, 0, 0, 0.0, 0, 1e6,
                     label="illegal with this memory", evaluations=1), 1
    for _ in range(passes):
        improved = False
        for i in range(len(graph.nodes)):
            for cand_row in tables[i]:
                if cand_row.action == best.rows[i].action:
                    continue
                trial = list(best.rows)
                trial[i] = cand_row
                cand = price(trial, mem, base, w)
                evals += 1
                if cand is not None and cand.j < best.j - 1e-12:
                    best, improved = cand, True
        if not improved:
            break
    best.evaluations = evals
    return best, evals


def joint_search(graph: Graph, spec: ArraySpec, w: Weights, passes: int = 2,
                 dma: int = 8) -> Joint:
    """One search over mapping and memory together."""
    base = baseline_for(graph, spec)
    grid = mem_grid(spec, dma)
    start = analytical_rows(graph, spec)
    # first find the best memory for the textbook mapping, then refine the mapping
    # against that memory, then let the memory move again. Cheap, and it does not
    # get stuck on the arbitrary default of eight banks.
    best, evals = best_memory(start, base, w, grid)
    if best is None:
        raise RuntimeError(f"{graph.name}: no legal memory configuration")
    for _ in range(passes):
        moved, e = _descend(graph, spec, base, w, best.rows, best.mem, passes=1,
                            shortlist=SHORTLIST)
        best, evals = moved, evals + e
        moved_mem, e = best_memory(best.rows, base, w, grid)
        evals += e
        if moved_mem is None or abs(moved_mem.j - best.j) < 1e-12:
            break
        best = moved_mem
    best.evaluations = evals
    best.label = "joint mapping and memory"
    return best


def shipped_search(graph: Graph, spec: ArraySpec, w: Weights, mem: MemConfig,
                   passes: int = 2) -> Joint:
    """The optimiser as shipped: full per layer search, memory not a variable."""
    base = baseline_for(graph, spec)
    out, evals = _descend(graph, spec, base, w, analytical_rows(graph, spec), mem,
                          passes=passes)
    out.label = "shipped layer search"
    return out


def textbook(graph: Graph, spec: ArraySpec, w: Weights, mem: MemConfig,
             label: str) -> Joint:
    base = baseline_for(graph, spec)
    out = price(analytical_rows(graph, spec), mem, base, w)
    if out is None:
        return Joint(analytical_rows(graph, spec), mem, 0, 0, 0, 0.0, 0, 1e6,
                     label=label + " (illegal)", evaluations=1)
    out.label = label
    out.evaluations = 1
    return out


def ladder(graph: Graph, spec: ArraySpec, w: Weights, dma: int) -> Dict[str, Joint]:
    """Five design points, from the day the project started to the joint search.

    The point of a ladder rather than a single comparison is that it says where
    any gain came from. If most of it is in the memory rows, the mapping search
    was not the interesting part; if it is in the mapping rows, the memory work
    bought nothing on this network. Both are worth knowing and neither can be
    read from a single number.
    """
    base = baseline_for(graph, spec)
    grid = mem_grid(spec, dma)
    day_one = mem_config_for(spec, 1, False, True, dma)
    generous = mem_config_for(spec, 8, True, True, dma)

    out: Dict[str, Joint] = {}
    # 1. the textbook mapping on the memory the RTL had on day one
    out["textbook tiling, day one memory"] = textbook(
        graph, spec, w, day_one, "textbook tiling, day one memory")
    # 2. the shipped per layer search, same memory
    out["shipped layer search, day one memory"] = shipped_search(
        graph, spec, w, day_one)
    out["shipped layer search, day one memory"].label = "shipped layer search, day one memory"
    # 3. the textbook mapping but with the best memory that fits it
    tb_rows = analytical_rows(graph, spec)
    tb_best, ev = best_memory(tb_rows, base, w, grid)
    if tb_best is not None:
        tb_best.label = "textbook tiling, best fit memory"
        tb_best.evaluations = ev
        out[tb_best.label] = tb_best
    # 4. the shipped search, then the best memory: sequential, one way, no
    #    co-design. This is the strong conventional baseline.
    seq = shipped_search(graph, spec, w, generous)
    seq_best, ev = best_memory(seq.rows, base, w, grid)
    if seq_best is not None:
        # keep the mapping the full search found even if a different memory fits it
        # better: that is what sequential optimisation gives you
        seq_best.rows = seq.rows
        seq_best = price(seq_best.rows, seq_best.mem, base, w) or seq_best
        seq_best.label = "shipped layer search + best fit memory"
        seq_best.evaluations = seq.evaluations + ev
        out[seq_best.label] = seq_best
    # 5. both at once
    out["joint mapping and memory"] = joint_search(graph, spec, w, dma=dma)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="joint mapping and memory allocation")
    ap.add_argument("--workloads", default=",".join(ORDER))
    ap.add_argument("--dma", type=int, default=None,
                    help="bytes per cycle off chip; default runs 8 and 2")
    args = ap.parse_args(argv)

    w = Weights.for_objective("latency")
    spec = ArraySpec(8, 8)
    dmas = [args.dma] if args.dma else [8, 2]
    names = args.workloads.split(",")

    print("phase 4: memory in the joint allocation")
    print(f"  analytical, 8x8 array, {spec.local_bytes} B scratchpad, latency objective, "
          f"{len(ACTIONS)} layer actions per layer")
    print("  five design points per workload, from day one memory to joint allocation\n")

    blob_rows: List[Dict[str, object]] = []
    summary: Dict[str, Dict[str, object]] = {}
    for dma in dmas:
        print(f"  {dma} bytes per cycle off chip")
        print("  workload            design point                          cycles     "
              "objective   vs strongest")
        wins = 0
        for name in names:
            g = load(name)
            t0 = time.time()
            points = ladder(g, spec, w, dma)
            joint = points["joint mapping and memory"]
            legal = {k: v for k, v in points.items()
                     if v.j < 1e5 and k != "joint mapping and memory"}
            strongest = min(legal.values(), key=lambda v: v.j) if legal else None
            for label, pt in points.items():
                r = pt.row()
                gain = None
                if strongest is not None and pt.j < 1e5:
                    gain = round(100 * (pt.j - joint.j) / pt.j, 2)
                r.update(workload=name, held_out=name in UNSEEN, dma=dma,
                         gain_vs_joint=gain,
                         beats_strongest=(pt is joint and strongest is not None
                                          and joint.j < strongest.j - 1e-12))
                blob_rows.append(r)
                tag = "  <-- strongest baseline" if strongest is pt else ""
                gt = "" if gain is None else f"{gain:+7.2f}%"
                print(f"  {name:14s} {label:36s} {pt.cycles:>12,}  {pt.j:9.3f}  "
                      f"{gt:>8s}{tag}")
            if strongest is not None and joint.j < strongest.j - 1e-12:
                wins += 1
                rel = 100 * (strongest.j - joint.j) / strongest.j
                print(f"  {'':14s} joint beats {strongest.label} by {rel:+.2f}% "
                      f"[{time.time() - t0:.1f}s]")
            else:
                print(f"  {'':14s} joint does not beat the strongest baseline "
                      f"[{time.time() - t0:.1f}s]")
            print()
        summary[str(dma)] = dict(workloads=len(names), joint_wins=wins)
        print(f"  at {dma} B/cycle the joint search is the best of the five on "
              f"{wins} of {len(names)} workloads\n")

    blob = dict(
        claim="analytical",
        note=("joint allocation over layer schedules and the memory subsystem. "
              "Cycles include memory stalls. The datapath these proposals describe "
              "is checked separately and bit exactly by hardware/rtl_network.py on "
              "400 held out images, so this is about allocation, not correctness"),
        spec=dict(rows=spec.rows, cols=spec.cols, local_bytes=spec.local_bytes),
        memory_grid=[dict(banks=b, double_buffered=db, weights_resident=res)
                     for b in (1, 2, 4, 8, 16) for db in (False, True)
                     for res in (True, False)],
        summary=summary, rows=blob_rows, shortlist=SHORTLIST,
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(blob, open(os.path.join(ROOT, "reports", "memory_joint.json"), "w"), indent=1)
    print("  wrote reports/memory_joint.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
