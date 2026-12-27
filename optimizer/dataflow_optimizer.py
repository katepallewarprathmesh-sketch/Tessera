"""Which dataflow to spend, chosen by measuring rather than by argument.

Output stationary keeps the accumulator in the array, weight stationary keeps the
weight in the PE, row stationary keeps both. On a fixed array the wavefront cost
is the same for all three, so the difference is entirely in what has to be
fetched again, which is exactly what this module reports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from hardware.cycle_simulator import ArraySpec, Mapping, simulate_layer


@dataclass
class DataflowChoice:
    dataflow: str
    cycles: int
    dram_bytes: int
    energy_pj: float


def compare(tag: str, M: int, K: int, N: int, spec: ArraySpec,
            tm: int, tn: int, tk: int, resident: str) -> Dict[str, DataflowChoice]:
    out = {}
    for df in ("os", "ws", "rs"):
        s = ArraySpec(spec.rows, spec.cols, df, spec.precision, spec.local_bytes,
                      spec.dram_bw, spec.pack)
        c = simulate_layer(tag, M, K, N, s, Mapping(tm, tn, tk, ("m", "n", "k"), resident))
        out[df] = DataflowChoice(df, c.cycles, c.traffic.dram_bytes, c.energy_pj)
    return out


def best(tag: str, M: int, K: int, N: int, spec: ArraySpec, tm: int, tn: int,
         tk: int, resident: str) -> DataflowChoice:
    return min(compare(tag, M, K, N, spec, tm, tn, tk, resident).values(),
               key=lambda d: (d.energy_pj, d.cycles))
