"""Which array to build, priced on the same objective as everything else.

Adaptive allocation has two halves. The small half is how a given array is cut up
for each layer, which is what the per layer action covers. The large half is how
many processing elements exist at all, and that is a fabrication decision, so it
has to be made with the cost of the whole workload in front of it and not with a
rule of thumb.

Only the 8 by 8 INT8 array exists as RTL in this repository. The rest are priced
by the same model, which is why the table says which rows are built and which are
studies.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence

from hardware.cycle_simulator import ArraySpec
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, baseline_for

from optimizer.mapping_optimizer import Config, search

ARRAYS = ((8, 8), (8, 16), (16, 16), (16, 32), (32, 32))
BUILT = {(8, 8)}          # the shapes with RTL and synthesis behind them


@dataclass
class ArrayChoice:
    rows: int
    cols: int
    config: Config

    @property
    def pes(self) -> int:
        return self.rows * self.cols

    @property
    def in_rtl(self) -> bool:
        return (self.rows, self.cols) in BUILT

    def row(self) -> Dict[str, object]:
        return dict(array=f"{self.rows}x{self.cols}", pes=self.pes,
                    j=round(self.config.j, 4), cycles=self.config.cost.cycles,
                    util=round(self.config.cost.util, 4),
                    dram=self.config.cost.dram_bytes,
                    energy_nj=round(self.config.cost.energy_pj / 1000, 2),
                    rtl="yes" if self.in_rtl else "no, priced only")


def compare(graph: Graph, weights: Weights, arrays: Sequence = ARRAYS,
            fuse: bool = True) -> List[ArrayChoice]:
    out = []
    for rows, cols in arrays:
        spec = ArraySpec(rows, cols, "os", "int8")
        base = baseline_for(graph, spec)
        cfg = search(graph, spec, base, weights, passes=2, fuse=fuse,
                     label=f"{rows}x{cols}")
        out.append(ArrayChoice(rows, cols, cfg))
    return out


def recommend(graph: Graph, weights: Weights, cost_per_pe: float = 0.0,
              arrays: Sequence = ARRAYS, fuse: bool = True) -> ArrayChoice:
    """Pick the array with the best objective, optionally charging for area.

    With cost_per_pe at zero the biggest array always wins, which is the honest
    result of optimising cycles alone and the reason a real study has to set a
    price on silicon.
    """
    choices = compare(graph, weights, arrays, fuse)
    if cost_per_pe <= 0:
        return min(choices, key=lambda c: c.config.j)
    return min(choices, key=lambda c: c.config.j + cost_per_pe * c.pes / 1000.0)
