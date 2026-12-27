"""Joint search over every layer's schedule, with a Pareto front.

The layers share one array, so their choices are not independent once the
objective includes utilisation or an off chip bandwidth limit. This does
coordinate descent over the layers, scoring the whole graph at every step, and
then produces a Pareto front rather than a single winner, because there is no
single winner: a configuration that saves energy by costing cycles is not worse,
it is different, and the choice between them is the designer's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from hardware.cycle_simulator import ArraySpec, Cost, GraphCost, Mapping
from models.policy_network import ACTIONS, Action
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, objective

from environment.mac_optimization_env import mapping_from_action


def aggregate(costs: Sequence[Cost], spec: ArraySpec, fuse_savings: int = 0) -> GraphCost:
    g = GraphCost(layers=list(costs), fuse_savings=fuse_savings,
                  dram_bw=spec.dram_bw, precision=spec.precision)
    return g


def fixed_actions(spec: ArraySpec) -> Action:
    return Action(max(spec.rows, spec.cols), "os", "none", 1)


@dataclass
class Config:
    actions: List[Action]
    cost: GraphCost
    j: float
    label: str = ""

    def summary(self) -> Dict[str, float]:
        return dict(cycles=self.cost.cycles, util=self.cost.util, dram=self.cost.dram_bytes,
                    energy_pj=self.cost.energy_pj, j=self.j)


def _score(graph: Graph, spec: ArraySpec, costs, maps, base: Baseline,
           weights: Weights, fuse: bool):
    """Price a configuration, including the tensor hand offs when asked to.

    With fuse on, a tile that is small enough for the producer and the consumer to
    share a buffer scores better, because the tensor never leaves the chip. That
    is the whole difference between layer wise and cross layer optimisation, and
    it is a change to the objective rather than a post processing step."""
    if not fuse:
        cost = aggregate(costs, spec)
    else:
        from optimizer.cross_layer_optimizer import apply_plan, plan
        cross = plan(graph, spec, maps)
        cost = apply_plan(aggregate(costs, spec), cross, spec)
        if not cross.feasible:
            return cost, 1e6
    return cost, objective(cost, base, weights)


def search(graph: Graph, spec: ArraySpec, base: Baseline, weights: Weights,
           passes: int = 2, actions: Sequence[Action] = ACTIONS,
           start: Optional[Sequence[Action]] = None, label: str = "coordinate descent",
           fuse: bool = False) -> Config:
    # price every candidate for every layer once, then only aggregate
    table: List[List[Tuple[Action, Cost, Mapping]]] = []
    for n in graph.nodes:
        rows = []
        for a in actions:
            mp = mapping_from_action(a, n.M, n.K, n.N, spec)
            c = _cost(n.tag, n.M, n.K, n.N, spec, a)
            if c.feasible:
                rows.append((a, c, mp))
        table.append(rows)

    cur = [a for a in (start or [fixed_actions(spec)] * len(graph.nodes))]
    cur = [_as_legal(a, spec, table[i], i, graph) for i, a in enumerate(cur)]
    cur_cost = [_cost_for(table[i], cur[i]) for i in range(len(graph.nodes))]
    cur_map = [_map_for(table[i], cur[i]) for i in range(len(graph.nodes))]
    best_cost, best_j = _score(graph, spec, cur_cost, cur_map, base, weights, fuse)

    for _ in range(passes):
        improved = False
        for i in range(len(graph.nodes)):
            for a, c, mp in table[i]:
                trial = list(cur_cost)
                trial[i] = c
                mps = list(cur_map)
                mps[i] = mp
                cost, j = _score(graph, spec, trial, mps, base, weights, fuse)
                if j < best_j - 1e-12:
                    best_j, cur[i], cur_cost[i], cur_map[i] = j, a, c, mp
                    best_cost = cost
                    improved = True
        if not improved:
            break

    return Config(list(cur), best_cost, best_j, label)


def _cost(tag, M, K, N, spec, action: Action) -> Cost:
    from hardware.cycle_simulator import simulate_layer
    return simulate_layer(tag, M, K, N, spec, mapping_from_action(action, M, K, N, spec))


def _cost_for(rows, action: Action) -> Cost:
    for a, c, _ in rows:
        if a == action:
            return c
    raise KeyError(action)


def _map_for(rows, action: Action) -> Mapping:
    for a, _, mp in rows:
        if a == action:
            return mp
    raise KeyError(action)


def _as_legal(action: Action, spec: ArraySpec, rows, i: int, graph: Graph) -> Action:
    try:
        _cost_for(rows, action)
        return action
    except KeyError:
        if not rows:
            # no action fits this layer at this scratchpad size. Falling back to
            # rows[0] used to raise an IndexError three frames away from the cause;
            # say what actually happened instead.
            raise ValueError(
                f"{graph.name}: layer {graph.nodes[i].tag} has no legal mapping on a "
                f"{spec.local_bytes} byte scratchpad") from None
        return rows[0][0]


def pareto(graph: Graph, spec: ArraySpec, base: Baseline,
           grid: Sequence[Weights] = None) -> List[Config]:
    """Sweep the weights and keep the configurations nothing else beats.

    A configuration is dominated when another one is at least as good on cycles,
    energy and bytes and strictly better on one of them.
    """
    grid = grid or [
        Weights(1, 0.05, 0.05, 0.05), Weights(0.05, 1, 0.05, 0.05),
        Weights(0.05, 0.05, 1, 0.05), Weights(1, 1, 1, 0.5),
        Weights(2, 0.5, 1, 0.25), Weights(0.5, 2, 1, 0.25),
    ]
    found: List[Config] = []
    for k, w in enumerate(grid):
        cfg = search(graph, spec, base, w, passes=2, label=f"weights {k}")
        found.append(cfg)

    nd: List[Config] = []
    for c in found:
        dominated = False
        for o in found:
            if o is c:
                continue
            ge = (o.cost.cycles <= c.cost.cycles and o.cost.energy_pj <= c.cost.energy_pj
                  and o.cost.dram_bytes <= c.cost.dram_bytes)
            gt = (o.cost.cycles < c.cost.cycles or o.cost.energy_pj < c.cost.energy_pj
                  or o.cost.dram_bytes < c.cost.dram_bytes)
            if ge and gt:
                dominated = True
                break
        if not dominated:
            nd.append(c)
    # de duplicate configurations that reach the same point
    seen, out = set(), []
    for c in nd:
        key = (c.cost.cycles, round(c.cost.energy_pj, 3), c.cost.dram_bytes)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return sorted(out, key=lambda c: c.cost.cycles)
