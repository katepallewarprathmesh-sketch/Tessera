"""Refuse to emit a schedule that cannot run.

A generated mapping is only useful if it is legal, and the failure mode this
guards against is subtle: a configuration that scores well in the model because
the model was never asked whether the tile fits, the buffer holds, or the fused
edges are adjacent in the schedule. Every one of those is checked here, and the
report refuses to write artifacts if any check fails.
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from hardware.cycle_simulator import ArraySpec, GraphCost, Mapping, simulate_layer
from models.policy_network import Action
from models.workload_parser import Graph

from environment.mac_optimization_env import mapping_from_action
from optimizer.cross_layer_optimizer import plan


def validate(graph: Graph, spec: ArraySpec, actions: Sequence[Action],
             cost: GraphCost) -> Tuple[bool, List[str]]:
    problems: List[str] = []

    if len(actions) != len(graph.nodes):
        problems.append(f"{len(actions)} actions for {len(graph.nodes)} layers")

    for n, a in zip(graph.nodes, actions):
        mp = mapping_from_action(a, n.M, n.K, n.N, spec)
        bands = max(1, min(mp.subarrays, spec.rows // max(1, mp.tm or spec.rows)))
        band_rows = spec.rows // bands
        if (mp.tm or spec.rows) > band_rows:
            problems.append(f"{n.tag}: tile of {mp.tm} rows does not fit a {band_rows} row band")
        if (mp.tn or spec.cols) > spec.cols:
            problems.append(f"{n.tag}: tile of {mp.tn} cols does not fit {spec.cols} columns")
        rec = simulate_layer(n.tag, n.M, n.K, n.N, spec, mp)
        if not rec.feasible:
            problems.append(f"{n.tag}: {rec.reason}")

    # the schedule has to respect the graph's dependencies
    order = graph.topological()
    pos = {idx: k for k, idx in enumerate(order)}
    for a, b in graph.edges:
        if pos[a] >= pos[b]:
            problems.append(f"schedule runs layer {b} before its input from layer {a}")

    cross = plan(graph, spec, [mapping_from_action(a, n.M, n.K, n.N, spec)
                               for a, n in zip(actions, graph.nodes)])
    if not cross.feasible:
        problems.append("fused hand off is not legal: " + "; ".join(cross.notes[:2]))

    # self consistency: the reported cycles must be the cycles the mapping implies
    recomputed = sum(
        simulate_layer(n.tag, n.M, n.K, n.N, spec, mapping_from_action(a, n.M, n.K, n.N, spec)).cycles
        for n, a in zip(graph.nodes, actions))
    if cost.compute_cycles != recomputed:
        problems.append(f"reported {cost.compute_cycles:,} cycles, mapping implies {recomputed:,}")

    return (not problems), problems
