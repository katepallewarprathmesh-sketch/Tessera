"""Hardware aware cost, built from measurements and clearly labelled by fidelity.

The optimiser in `optimizer/` explores a large mapping space with a closed form
cost model. This module answers a narrower and more useful question: for the
configurations this repository can actually be built and simulated, what are the
cycles and the area, and which array size wins once those are measured rather
than modelled.

Four levels of evidence appear here and they are never mixed in one column:

  analytical   the optimiser's formula, applies to every workload and every
               mapping, and is the only level available for the levers the RTL
               does not implement
  rtl          a cycle count or a result that came out of Icarus Verilog running
               the mesh in chip/rtl, bit exact against an integer reference
  synthesized  cell counts and standard cell area from Yosys
  estimated    nothing here is placed, routed or timed, so no frequency and no
               power figure is produced at all

Energy and traffic stay analytical, because the repository has no way to measure
them. They are reported next to the measured columns, in their own columns.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hardware.cycle_simulator import ArraySpec, Mapping, simulate_graph
from hardware.rtl_validate import run_tile
from hardware.synth import synthesise_mesh, liberty_path

CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "reports", "rtl_latency_cache.json")


# --------------------------------------------------------------- measurements
def _load_cache() -> Dict[str, int]:
    if os.path.isfile(CACHE):
        try:
            return {k: int(v) for k, v in json.load(open(CACHE)).items()}
        except Exception:
            return {}
    return {}


def _save_cache(cache: Dict[str, int]) -> None:
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(cache, open(CACHE, "w"), indent=1)


def measure_tile(N: int, klen: int, cache: Optional[Dict[str, int]] = None) -> Optional[int]:
    """Cycle count of one full tile, measured in the RTL, cached on disk.

    The sweep in rtl_validate showed that a partly filled tile costs exactly the
    same as a full one on this mesh, because the wavefront crosses the whole array
    either way. So one measurement per (N, K) covers every tile of that layer.
    """
    cache = _load_cache() if cache is None else cache
    key = f"N{N}_K{klen}"
    if key in cache:
        return cache[key]
    res = run_tile(N, N, klen, N=N)
    if res.cycles_rtl is None:
        return None
    cache[key] = int(res.cycles_rtl)
    _save_cache(cache)
    return cache[key]


# npu_top holds 4096 weight bytes addressed as layer_id * LAYER_STRIDE + cyc * N + i
# with LAYER_STRIDE 1024, so one layer of weights can be at most 1024 bytes: 128 taps
# on an 8 lane mesh. A layer deeper than this has a measured mesh latency but cannot
# be streamed by the buffer that exists, and that distinction is kept in the label.
WBUF_BYTES = 4096
LAYER_STRIDE = 1024


def streamable(n: int, klen: int) -> bool:
    return klen * n <= LAYER_STRIDE and klen * n <= WBUF_BYTES


def analytic_tile(N: int, klen: int) -> int:
    return (N - 1) + (klen - 1) + (N - 1) + 1


# ---------------------------------------------------------------------- model
@dataclass
class LayerPPA:
    layer: str
    M: int
    K: int
    Nn: int
    tiles: int
    cycles_rtl: Optional[int]
    cycles_analytic: int
    claim: str


@dataclass
class ArrayPPA:
    n: int
    cycles: int
    rtl_backed_cycles: int
    area_um2: Optional[float]
    energy_pj: float
    dram_bytes: int
    macs: int
    cells: int
    flops: int
    layers: List[LayerPPA] = field(default_factory=list)

    @property
    def rtl_share(self) -> float:
        return self.rtl_backed_cycles / self.cycles if self.cycles else 0.0

    @property
    def util(self) -> float:
        return self.macs / (self.cycles * self.n * self.n) if self.cycles else 0.0

    def row(self) -> Dict[str, object]:
        return dict(array=f"{self.n}x{self.n}", cycles=self.cycles,
                    claim="rtl where every layer is streamable, analytical otherwise",
                    rtl_share=round(self.rtl_share, 4),
                    area_um2=None if self.area_um2 is None else round(self.area_um2, 1),
                    area_claim="synthesized, sky130_hd, no placement or routing",
                    energy_pj=round(self.energy_pj, 1), energy_claim="analytical",
                    dram_bytes=self.dram_bytes, dram_claim="analytical",
                    macs=self.macs, util=round(self.util, 4),
                    cells=self.cells, flops=self.flops)


def evaluate_array(graph_layers: Sequence[Tuple[str, int, int, int]], n: int,
                   synth: bool = True, cache: Optional[Dict[str, int]] = None) -> ArrayPPA:
    """Cost one array size for a workload, using measured tiles wherever they exist."""
    spec = ArraySpec(n, n, mesh_fixed=True)
    mapping = Mapping()
    cache = _load_cache() if cache is None else cache
    base = simulate_graph(graph_layers, spec, [mapping] * len(graph_layers))

    layers: List[LayerPPA] = []
    total = measured = 0
    for (tag, M, K, Nn), cost in zip(graph_layers, base.layers):  # noqa: B007
        n_m = -(-M // n)
        n_n = -(-Nn // n)
        tiles = n_m * n_n
        rtl = measure_tile(n, K, cache)
        per_tile_analytic = analytic_tile(n, K)
        if rtl is not None and streamable(n, K):
            cycles = tiles * rtl
            measured += cycles
            claim = "rtl"
        else:
            cycles = tiles * per_tile_analytic
            claim = ("rtl mesh latency, but the weight buffer cannot stream this layer"
                     if rtl is not None else "analytical")
        total += cycles
        layers.append(LayerPPA(tag, M, K, Nn, tiles, None if rtl is None else tiles * rtl,
                               tiles * per_tile_analytic, claim))

    cells = flops = 0
    area = None
    if synth:
        s = synthesise_mesh(N=n)
        cells, flops = s.cells_generic, s.flops
        area = s.area_um2

    return ArrayPPA(n, total, measured, area, base.energy_pj,
                    base.dram_bytes, base.macs, cells, flops, layers)


def pareto(rows: Sequence[ArrayPPA], objective: str = "cycles") -> List[ArrayPPA]:
    """Keep the rows that nothing else beats on both cycles and area."""
    kept = []
    for r in rows:
        dominated = False
        for o in rows:
            if o is r:
                continue
            better_c = o.cycles <= r.cycles
            better_a = (r.area_um2 is None or o.area_um2 is None or o.area_um2 <= r.area_um2)
            strictly = o.cycles < r.cycles or (o.area_um2 is not None and r.area_um2 is not None
                                               and o.area_um2 < r.area_um2)
            if better_c and better_a and strictly:
                dominated = True
                break
        if not dominated:
            kept.append(r)
    order = {"cycles": lambda x: x.cycles, "area": lambda x: x.area_um2 or 1e18,
             "energy": lambda x: x.energy_pj}.get(objective, lambda x: x.cycles)
    return sorted(kept, key=order)


def by_objective(rows: Sequence[ArrayPPA], objective: str = "cycles") -> ArrayPPA:
    if objective == "area":
        return min(rows, key=lambda r: r.area_um2 if r.area_um2 is not None else 1e18)
    if objective == "energy":
        return min(rows, key=lambda r: r.energy_pj)
    if objective == "cycles":
        return min(rows, key=lambda r: r.cycles)
    # a combined score, cycles times area, which prefers small and fast over either
    return min(rows, key=lambda r: r.cycles * (r.area_um2 or 1.0))


def main(argv=None) -> int:
    from benchmarks import load

    names = ["digits", "resnet18"]
    out = {}
    print("hardware aware array selection, cycles from RTL where the RTL exists")
    for name in names:
        g = load(name)
        layers = [(n.tag, n.M, n.K, n.N) for n in g.nodes]
        rows = [evaluate_array(layers, n) for n in (4, 8, 16)]
        front = pareto(rows)
        best = by_objective(rows, "cycles")
        print(f"\n  {name}, {len(layers)} layers, {rows[0].macs:,} MACs")
        print(f"    {'array':7s} {'cycles':>10s} {'rtl share':>10s} {'area um2':>10s} "
              f"{'dram B':>10s} {'energy pJ':>10s} {'util':>6s}")
        for r in rows:
            area = "n/a" if r.area_um2 is None else f"{r.area_um2:,.0f}"
            mark = "  pareto" if r in front else ""
            print(f"    {r.n}x{r.n:<5d} {r.cycles:10,d} {r.rtl_share:10.1%} {area:>10s} "
                  f"{r.dram_bytes:10,d} {r.energy_pj:10,.1f} {r.util:6.3f}{mark}")
        print(f"    fastest measured option: {best.n}x{best.n}, {best.cycles:,} cycles, "
              f"{'n/a' if best.area_um2 is None else format(best.area_um2, ',.0f') + ' um2'}")
        out[name] = dict(layers=[dict(layer=l.layer, M=l.M, K=l.K, N=l.Nn, tiles=l.tiles,
                                      cycles_rtl=l.cycles_rtl, cycles_analytic=l.cycles_analytic,
                                      claim=l.claim) for l in best.layers],
                         arrays=[r.row() for r in rows],
                         pareto=[f"{r.n}x{r.n}" for r in front],
                         chosen=f"{best.n}x{best.n}")

    path = "reports/hardware_ppa.json"
    os.makedirs("reports", exist_ok=True)
    json.dump(dict(claim="cycles rtl per tile where the mesh was simulated, analytical otherwise; "
                         "area synthesized with sky130_hd; energy and traffic analytical; no timing",
                   library="sky130_hd.lib" if liberty_path() else None,
                   workloads=out), open(path, "w"), indent=1)
    print(f"\n  wrote {path}")
    print("  no frequency is claimed: the toolchain here has no static timing analysis")
    return 0


if __name__ == "__main__":
    sys.exit(main())
