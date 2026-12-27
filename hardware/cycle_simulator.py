"""The simulator the rest of the project is graded by.

Every layer is one GEMM, C[M][N] = A[M][K] x B[K][N]. A schedule chooses three
tile sizes, a dataflow and what stays resident, and this module turns that into
cycles, multiply count, processing element utilisation, bytes moved at each
memory level, buffer occupancy and a modelled energy. It is an analytical model,
not a cycle accurate RTL simulation, and it is tied to reality in one specific
way: with the existing fixed mapping it has to reproduce the numbers the Tessera
page computes live, 2,482 cycles and 104,704 multiplies. If it ever stops doing
that, the regression test fails.

Wavefront cost of one output tile on an array of R rows by C columns:

    (tm - 1) fill + (tk - 1) stream + (tn - 1) shift + 1 retire

so a tile costs tm + tk + tn - 2 cycles. Ragged edge tiles cost less, and they
are counted as what they are rather than rounded up to a full tile.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from typing import Dict, List, Optional, Sequence, Tuple

from .energy_model import acc_bytes, breakdown, PRECISIONS
from .memory_model import MemorySpec, Traffic, buffer_peak_bytes, fits

DATAFLOWS = ("os", "ws", "rs")


@dataclass(frozen=True)
class ArraySpec:
    """An accelerator. 8 by 8 INT8 is the design that exists in RTL today."""

    rows: int = 8
    cols: int = 8
    dataflow: str = "os"
    precision: str = "int8"
    local_bytes: int = 32 * 1024
    dram_bw: int = 16
    pack: bool = False           # let the next tile's rows enter while this one drains
    mesh_fixed: bool = False      # the array is a fixed mesh and small tiles still cross it

    def __post_init__(self):
        if self.dataflow not in DATAFLOWS:
            raise ValueError(f"unknown dataflow {self.dataflow}")
        if self.precision not in PRECISIONS:
            raise ValueError(f"unknown precision {self.precision}")
        if self.rows < 1 or self.cols < 1:
            raise ValueError("an array needs at least one PE")

    @property
    def pes(self) -> int:
        return self.rows * self.cols

    def memory(self) -> MemorySpec:
        return MemorySpec(self.local_bytes, self.dram_bw, self.precision)


@dataclass(frozen=True)
class Mapping:
    """One schedule for one layer. None means use the whole array."""

    tm: Optional[int] = None
    tn: Optional[int] = None
    tk: Optional[int] = None
    order: Tuple[str, str, str] = ("m", "n", "k")
    resident: str = "none"         # none | weights | acts | both
    subarrays: int = 1             # split the array into this many row bands
    pack: bool = False             # overlap tile ramps inside a band

    def tiles(self, spec: ArraySpec, M: int, K: int, N: int) -> Tuple[int, int, int]:
        return self.tm or spec.rows, self.tn or spec.cols, self.tk or K


@dataclass
class Cost:
    layer: str
    cycles: int
    macs: int
    pes: int
    traffic: Traffic
    buffer_peak: int
    energy_pj: float
    feasible: bool
    reason: str = ""

    @property
    def util(self) -> float:
        return self.macs / (self.cycles * self.pes) if self.cycles else 0.0

    @property
    def intensity(self) -> float:
        return self.macs / self.traffic.total_bytes if self.traffic.total_bytes else 0.0

    def as_row(self) -> Dict[str, float]:
        return dict(
            layer=self.layer, cycles=self.cycles, macs=self.macs,
            util=self.util, traffic=self.traffic.total_bytes,
            dram=self.traffic.dram_bytes, buffer=self.buffer_peak,
            energy_pj=self.energy_pj, feasible=self.feasible,
        )


def _edge_tiles(total: int, tile: int) -> List[int]:
    """Every tile along one dimension, edge tile included and honest."""
    out = []
    left = total
    while left > 0:
        out.append(min(tile, left))
        left -= tile
    return out or [0]


def simulate_layer(tag: str, M: int, K: int, N: int, spec: ArraySpec,
                   mapping: Mapping) -> Cost:
    tm, tn, tk = mapping.tiles(spec, M, K, N)
    # traffic is counted in bits and converted once, because an int4 element is
    # half a byte and integer division would silently report zero bytes moved
    wbits = PRECISIONS[spec.precision]["bits"]
    bits_to_bytes = lambda b: int(round(b / 8))
    if tm > spec.rows or tn > spec.cols:
        return Cost(tag, 0, 0, spec.pes, Traffic(), 0, 0.0, False,
                    f"tile {tm}x{tn} does not fit a {spec.rows}x{spec.cols} array")

    bands = max(1, min(mapping.subarrays, max(1, spec.rows // max(1, tm))))
    band_rows = spec.rows // bands
    if tm > band_rows:
        return Cost(tag, 0, 0, spec.pes, Traffic(), 0, 0.0, False,
                    f"tile {tm}x{tn} does not fit a band of {band_rows} rows")

    n_m, n_n, n_k = ceil(M / tm), ceil(N / tn), ceil(K / tk)
    # Closed form instead of walking every tile: the tile sizes along a dimension
    # sum to that dimension, so
    #   sum over tiles of (m + k + n - 2) = n_k n_n M + n_m n_n K + n_m n_k N - 2 n_m n_n n_k
    # which is exact and stays cheap when a layer has thousands of tiles.
    per_tile_total = n_k * n_n * M + n_m * n_n * K + n_m * n_k * N - 2 * n_m * n_n * n_k
    tiles = n_m * n_n
    if spec.mesh_fixed:
        # Measured on the RTL: a tile of 4 by 4 on an 8 by 8 mesh costs the same as an
        # 8 by 8 tile with the same K, because the wavefront crosses the whole mesh
        # whether or not the far lanes carry live data. The tile dependent formula
        # below describes an array that is shaped to the tile, which is what a
        # sub-array partition would give and what this RTL does not have.
        cycles = tiles * (2 * spec.rows + K - 2) if n_k == 1 else tiles * n_k * (2 * spec.rows + tk - 2)
    elif mapping.pack or spec.pack:
        # one ramp per band, then K cycles per output tile with the pipeline
        # never draining between tiles
        cycles = ceil(tiles / bands) * K + (tm + tn - 2)
    else:
        cycles = ceil(per_tile_total / bands)

    macs = M * K * N

    # traffic, by dataflow. Resident blocks are fetched from off chip once.
    w_tile, a_tile = tk * tn * wbits, tm * tk * wbits
    if spec.dataflow == "os":
        w_fetch = (n_n * n_k) if mapping.resident in ("weights", "both") else (n_m * n_n * n_k)
        a_fetch = (n_m * n_k) if mapping.resident in ("acts", "both") else (n_m * n_n * n_k)
    elif spec.dataflow == "ws":
        w_fetch = n_n * n_k                      # weights sit in the array by construction
        a_fetch = n_m * n_n * n_k
    else:                                         # row stationary
        w_fetch = n_n * n_k
        a_fetch = n_m * n_k
    if bands > 1 and mapping.resident not in ("weights", "both"):
        w_fetch *= bands                    # each band streams its own copy
    traffic = Traffic(
        weights_local=bits_to_bytes(w_fetch * w_tile),
        weights_dram=bits_to_bytes(w_fetch * w_tile),
        acts_local=bits_to_bytes(a_fetch * a_tile),
        acts_dram=bits_to_bytes(a_fetch * a_tile),
    )

    # Partial sums spill when the reduction is cut into k tiles and k is not the
    # innermost loop: the sweep leaves the tile before its accumulation is done, so
    # the accumulator has to be written out and read back. Loop order is therefore
    # not cosmetic in this model, it decides whether the accumulators survive in
    # the array between reduction steps.
    k_innermost = mapping.order[-1] == "k"
    spill = 0 if k_innermost else n_m * n_n * max(0, n_k - 1) * 2 * tm * tn * acc_bytes(spec.precision)
    traffic.spill_local = spill

    peak = buffer_peak_bytes(tm, tn, tk, spec.precision, copies=2 if spec.pack else 1)
    traffic.peak_buffer = peak
    ok = fits(peak, spec.memory())
    reason = "" if ok else f"tile needs {peak:,} bytes, scratchpad is {spec.local_bytes:,}"

    e = breakdown(macs, traffic.local_bytes, traffic.dram_bytes, spill, spec.precision)
    return Cost(tag, cycles, macs, spec.pes, traffic, peak, e.total_pj, ok, reason)


@dataclass
class GraphCost:
    layers: List[Cost] = field(default_factory=list)
    fuse_savings: int = 0            # bytes removed by cross layer fusion
    dram_bw: int = 16
    precision: str = "int8"
    extra_dram: int = 0              # tensor hand offs that had to be materialised

    @property
    def cycles(self) -> int:
        compute = sum(c.cycles for c in self.layers)
        dram = self.dram_bytes / self.dram_bw if self.dram_bw else 0
        return int(max(compute, dram))

    @property
    def compute_cycles(self) -> int:
        return sum(c.cycles for c in self.layers)

    @property
    def macs(self) -> int:
        return sum(c.macs for c in self.layers)

    @property
    def pes(self) -> int:
        return self.layers[0].pes if self.layers else 0

    @property
    def util(self) -> float:
        return self.macs / (self.cycles * self.pes) if self.layers and self.cycles else 0.0

    @property
    def traffic(self) -> Traffic:
        t = Traffic()
        for c in self.layers:
            t = t.add(c.traffic)
        return t

    @property
    def dram_bytes(self) -> int:
        return max(0, sum(c.traffic.dram_bytes for c in self.layers)
                   - self.fuse_savings + self.extra_dram)

    @property
    def energy_pj(self) -> float:
        from .energy_model import byte_energy
        e = sum(c.energy_pj for c in self.layers)
        if not self.fuse_savings:
            return e
        prec = self.layers[0].traffic and getattr(self, "precision", "int8")
        return max(0.0, e - byte_energy(self.fuse_savings, "dram", prec))

    @property
    def feasible(self) -> bool:
        return all(c.feasible for c in self.layers)

    def summary(self) -> Dict[str, float]:
        return dict(cycles=self.cycles, compute_cycles=self.compute_cycles,
                    macs=self.macs, util=self.util, dram=self.dram_bytes,
                    energy_pj=self.energy_pj, feasible=self.feasible)


def simulate_graph(layers: Sequence[Tuple[str, int, int, int]], spec: ArraySpec,
                   mappings: Sequence[Mapping]) -> GraphCost:
    cost = GraphCost(dram_bw=spec.dram_bw)
    for (tag, M, K, N), mp in zip(layers, mappings):
        cost.layers.append(simulate_layer(tag, M, K, N, spec, mp))
    return cost


def fixed_mapping(spec: ArraySpec) -> Mapping:
    """The mapping that exists today: whole array, whole K in one pass, nothing resident."""
    return Mapping(None, None, None, ("m", "n", "k"), "none")


def fixed_cost(layers: Sequence[Tuple[str, int, int, int]], spec: ArraySpec) -> GraphCost:
    return simulate_graph(layers, spec, [fixed_mapping(spec)] * len(layers))
