"""The environment the agent and every baseline act in.

One episode is one workload. The agent chooses a schedule for every layer, the
simulator prices the whole graph, and the reward is the negative of the multi
objective in training/reward_function.py. Nothing here is allowed to estimate a
number the simulator does not produce: if the simulator cannot price a
configuration, that configuration is infeasible and scores as such.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np

from hardware.cycle_simulator import ArraySpec, GraphCost, Mapping, simulate_graph
from models.policy_network import Action
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, objective, reward


def mapping_from_action(action: Action, M: int, K: int, N: int, spec: ArraySpec) -> Mapping:
    """Turn one action into a concrete schedule, clipped to what the array allows."""
    tm = max(1, min(action.tile, spec.rows))
    tn = max(1, min(action.tile, spec.cols))
    tk = max(1, int(np.ceil(K / action.ksplit))) if action.ksplit > 1 else K
    # a band has to hold at least one tile row, so the band count is clipped
    subs = max(1, min(action.subarrays, spec.rows // tm))
    return Mapping(tm, tn, tk, ("m", "n", "k"), action.resident, subs, action.pack)


def apply_actions(graph: Graph, actions: Sequence[Action], spec: ArraySpec) -> List[Mapping]:
    return [mapping_from_action(a, n.M, n.K, n.N, spec)
            for a, n in zip(actions, graph.nodes)]


@dataclass
class Episode:
    graph: str
    cost: GraphCost
    j: float
    reward: float
    cycles: int
    util: float
    dram: int
    energy_pj: float
    feasible: bool


class MacOptimizationEnv:
    def __init__(self, spec: ArraySpec, weights: Weights, seed: int = 0):
        self.spec = spec
        self.weights = weights
        self.rng = np.random.default_rng(seed)

    def evaluate(self, graph: Graph, actions: Sequence[Action], base: Baseline) -> Episode:
        maps = apply_actions(graph, actions, self.spec)
        cost = simulate_graph(graph.layers(), self.spec, maps)
        j = objective(cost, base, self.weights)
        return Episode(graph.name, cost, j, reward(cost, base, self.weights),
                       cost.cycles, cost.util, cost.dram_bytes, cost.energy_pj, cost.feasible)

    def random_actions(self, graph: Graph) -> List[Action]:
        from models.policy_network import ACTIONS
        return [ACTIONS[self.rng.integers(0, len(ACTIONS))] for _ in graph.nodes]

    def fixed_actions(self, graph: Graph) -> List[Action]:
        return [Action(max(self.spec.rows, self.spec.cols), "os", "none", 1) for _ in graph.nodes]
