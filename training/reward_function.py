"""The multi objective the whole project is graded by.

    J = w1 (C/C0) + w2 (E/E0) + w3 (M/M0) + w4 / (U + eps)

with the baseline C0, E0, M0 taken from the fixed layer wise mapping on the same
array, so every score is relative to what exists today. The agent maximises the
negative of J. The weights are exposed because a different design target is a
different experiment, not a different opinion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from hardware.cycle_simulator import ArraySpec, GraphCost, fixed_cost
from models.workload_parser import Graph

EPS = 1e-9


@dataclass(frozen=True)
class Weights:
    cycles: float = 1.0
    energy: float = 1.0
    traffic: float = 1.0
    util: float = 0.5

    @staticmethod
    def for_objective(name: str) -> "Weights":
        name = name.lower()
        if name == "latency":
            return Weights(1.0, 0.25, 0.25, 0.25)
        if name == "energy":
            return Weights(0.25, 1.0, 1.0, 0.25)
        if name == "balanced":
            return Weights(1.0, 1.0, 1.0, 0.5)
        raise ValueError(f"unknown objective {name}, try latency, energy or balanced")


@dataclass(frozen=True)
class Baseline:
    cycles: int
    energy_pj: float
    dram_bytes: int
    util: float

    @staticmethod
    def of(cost: GraphCost) -> "Baseline":
        return Baseline(max(1, cost.cycles), max(1e-9, cost.energy_pj),
                        max(1, cost.dram_bytes), max(EPS, cost.util))


def baseline_for(graph: Graph, spec: ArraySpec) -> Baseline:
    return Baseline.of(fixed_cost(graph.layers(), spec))


def normalised(cost: GraphCost, base: Baseline) -> Dict[str, float]:
    return dict(
        cycles=cost.cycles / base.cycles,
        energy=cost.energy_pj / base.energy_pj,
        traffic=cost.dram_bytes / base.dram_bytes,
        util_inv=1.0 / (cost.util + EPS),
    )


def objective(cost: GraphCost, base: Baseline, w: Weights) -> float:
    """Lower is better. A mapping that violates a buffer or array constraint is
    not a cheap mapping, it is an illegal one, so it is pinned to a large value
    rather than scored."""
    if not cost.feasible:
        return 1e6
    # Every term is relative to the baseline, including the utilisation term, so
    # the weights are comparable with each other. The baseline itself scores
    # w1 + w2 + w3 + w4 exactly, which is checked in the tests.
    util_term = (1.0 / (cost.util + EPS)) / (1.0 / (base.util + EPS))
    return (w.cycles * cost.cycles / base.cycles
            + w.energy * cost.energy_pj / base.energy_pj
            + w.traffic * cost.dram_bytes / base.dram_bytes
            + w.util * util_term)


def reward(cost: GraphCost, base: Baseline, w: Weights) -> float:
    return -objective(cost, base, w)
