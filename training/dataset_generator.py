"""Simulator backed training data, so the learning never sees a guessed number.

Two things are generated here. A table of sampled configurations and their
measured cost, which is used to sanity check the agent against brute force on
small workloads, and an episode list, which is what the PPO loop consumes.

Everything in the CSV was produced by hardware/cycle_simulator.py. If the
simulator is wrong the dataset is wrong, which is why the simulator has its own
regression against the numbers the page computes live.
"""

from __future__ import annotations

import csv
import os
from typing import Dict, Iterable, List

import numpy as np

from hardware.cycle_simulator import ArraySpec, simulate_graph
from models.policy_network import ACTIONS
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, objective

from environment.mac_optimization_env import apply_actions


def sample_configs(graph: Graph, spec: ArraySpec, base: Baseline, weights: Weights,
                   n: int = 200, seed: int = 0) -> List[Dict]:
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        acts = [ACTIONS[rng.integers(len(ACTIONS))] for _ in graph.nodes]
        cost = simulate_graph(graph.layers(), spec, apply_actions(graph, acts, spec))
        rows.append(dict(workload=graph.name, nodes=len(graph.nodes),
                         array=f"{spec.rows}x{spec.cols}",
                         cycles=cost.cycles, util=round(cost.util, 5),
                         dram=cost.dram_bytes,
                         energy_pj=round(cost.energy_pj, 2),
                         feasible=int(cost.feasible),
                         objective=round(objective(cost, base, weights), 5)))
    return rows


def write_dataset(path: str, rows: Iterable[Dict]) -> str:
    rows = list(rows)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


def episodes_for(graphs: Iterable[Graph], spec: ArraySpec, weights: Weights,
                 n: int = 40, seed: int = 0) -> List[Dict]:
    """Random rollouts kept as records, used to warm start the value head."""
    out = []
    for g in graphs:
        from training.reward_function import baseline_for
        base = baseline_for(g, spec)
        for r in sample_configs(g, spec, base, weights, n=n, seed=seed):
            out.append(r)
    return out
