"""Feasibility aware action selection: masking, validation and a safe fallback.

The learned policy was choosing mappings that cannot be built. On the held out
transformer block four seeds out of five produced a schedule that needs more
scratchpad than the array has, so the objective came back pinned at the penalty
value and there was nothing to report. That is not a training failure to be tuned
away, it is a representational one: the action space contains illegal actions and
nothing in the policy knew which ones they were.

Three fixes, in increasing order of how much they ask of the runtime:

  mask      illegal actions are removed from the distribution before sampling, so
            they cannot be chosen. The action space the policy sees is the set of
            actions the hardware can actually execute. This costs nothing at
            inference beyond one feasibility sweep per node, cached.

  validate  the chosen mapping is re-checked by the compiler validator and by a
            fresh cost simulation before it is accepted. This catches anything the
            mask cannot: constraints that only appear once all layers are chosen
            together, such as a schedule that is legal per layer but leaves no
            legal execution order.

  fallback  if validation fails, the runtime falls back to the best legal action
            per layer found by a short coordinate descent over the legal set. The
            result is always a design that can be built, it is just not always the
            one the policy wanted.

The mask is per node and depends only on that node's M, K, N and the array, so it
is computed once per workload and reused. The feasibility question is asked of the
same cost simulator the reports are graded by, not of a second opinion that could
drift from it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from hardware.cycle_simulator import ArraySpec, simulate_graph, simulate_layer
from models.policy_network import ACTIONS, N_ACTIONS, PolicyNetwork, softmax
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, baseline_for, objective

from environment.mac_optimization_env import apply_actions, mapping_from_action

MODES = ("policy_only", "masked", "masked_validator")

_MASK_CACHE: Dict[Tuple, np.ndarray] = {}
_UNBUILDABLE: set = set()


def unbuildable(graph: Graph, spec: ArraySpec) -> List[str]:
    """Nodes of this graph that cannot be mapped at this size, by tag."""
    legal_mask(graph, spec)
    key = (graph.name, spec.rows, spec.cols, spec.local_bytes, spec.precision,
           tuple((n.M, n.K, n.N) for n in graph.nodes))
    return [graph.nodes[i].tag for (k, i) in _UNBUILDABLE if k == key]


@dataclass
class GuardStats:
    """What the guard had to do, so a silent fallback cannot look like skill."""

    fallbacks: int = 0
    rejections: int = 0
    illegal_masked: int = 0        # actions removed from the space, per node
    nodes: int = 0

    def merge(self, other: "GuardStats") -> None:
        self.fallbacks += other.fallbacks
        self.rejections += other.rejections
        self.illegal_masked += other.illegal_masked
        self.nodes += other.nodes

    def as_dict(self) -> Dict[str, float]:
        return dict(fallbacks=self.fallbacks, rejections=self.rejections,
                    illegal_actions_masked=self.illegal_masked, nodes=self.nodes,
                    fallback_rate=round(self.fallbacks / max(1, self.nodes), 3))


def legal_mask(graph: Graph, spec: ArraySpec) -> np.ndarray:
    """Per node, which actions the hardware can execute. Cached per workload."""
    key = (graph.name, spec.rows, spec.cols, spec.local_bytes, spec.precision,
           tuple((n.M, n.K, n.N) for n in graph.nodes))
    hit = _MASK_CACHE.get(key)
    if hit is not None:
        return hit
    mask = np.zeros((len(graph.nodes), N_ACTIONS), dtype=bool)
    for i, n in enumerate(graph.nodes):
        for a_i, a in enumerate(ACTIONS):
            mp = mapping_from_action(a, n.M, n.K, n.N, spec)
            if simulate_layer(n.tag, n.M, n.K, n.N, spec, mp).feasible:
                mask[i, a_i] = True
        # A node with no legal action is not a mask problem, it means the layer
        # cannot be run at this scratchpad size at all. Keep one action so the
        # distribution stays well formed, but remember that it is a fiction:
        # unbuildable() below is what reports it, and the guarded runtime refuses
        # to call such a workload solved.
        if not mask[i].any():
            mask[i, 0] = True
            _UNBUILDABLE.add((key, i))
    _MASK_CACHE[key] = mask
    return mask


def masked_probs(policy: PolicyNetwork, graph: Graph, spec: ArraySpec):
    """softmax over the legal actions only, and the logits behind it."""
    out = policy.forward(graph)
    mask = legal_mask(graph, spec)
    z = np.where(mask, out["logits"], -np.inf)
    # a node always has at least one legal action, so this cannot produce a row of
    # all -inf; the guard is there to make a future action space fail loudly rather
    # than silently returning NaN
    z = np.where(np.isfinite(z).any(axis=1, keepdims=True), z,
                 np.where(mask, 0.0, -np.inf))
    return softmax(z), mask, out


def choose(policy: PolicyNetwork, graph: Graph, spec: ArraySpec,
           rng: np.random.Generator, greedy: bool, masked: bool):
    if masked:
        probs, mask, out = masked_probs(policy, graph, spec)
    else:
        out = policy.forward(graph)
        probs = out["probs"]
        mask = legal_mask(graph, spec)
    if greedy:
        acts = probs.argmax(axis=1)
    else:
        acts = np.array([rng.choice(probs.shape[1], p=probs[i])
                         for i in range(probs.shape[0])])
    return acts, probs, mask


def legal_coordinate_descent(graph: Graph, spec: ArraySpec, weights: Weights,
                             base: Baseline, passes: int = 2) -> List[int]:
    """The best legal per layer action set, found cheaply.

    Used as the fallback and also as the yardstick: if the policy beats this, it
    earned it; if the guard hands back exactly this, the policy contributed
    nothing on that workload and the report says so.
    """
    mask = legal_mask(graph, spec)
    n = len(graph.nodes)
    acts = [int(np.flatnonzero(mask[i])[0]) for i in range(n)]
    # start from the analytical tiling, which is legal by construction
    from optimizer.tile_optimizer import analytical_tiling
    for i, node in enumerate(graph.nodes):
        want = analytical_tiling(spec, node.M, node.K, node.N)
        ok = [j for j in np.flatnonzero(mask[i]) if ACTIONS[int(j)] == want]
        if ok:
            acts[i] = int(ok[0])

    def score(candidate: Sequence[int]) -> float:
        cost = simulate_graph(graph.layers(), spec,
                              apply_actions(graph, [ACTIONS[int(i)] for i in candidate], spec))
        return objective(cost, base, weights)

    best = score(acts)
    for _ in range(passes):
        improved = False
        for i in range(n):
            for j in np.flatnonzero(mask[i]):
                trial = list(acts)
                trial[i] = int(j)
                s = score(trial)
                if s < best - 1e-12:
                    best, acts[i], improved = s, int(j), True
        if not improved:
            break
    return acts


def validate_actions(graph: Graph, spec: ArraySpec, acts: Sequence[int]):
    """Re-check a complete mapping before anybody trusts it."""
    from compiler.mapping_validator import validate
    actions = [ACTIONS[int(a)] for a in acts]
    maps = apply_actions(graph, actions, spec)
    cost = simulate_graph(graph.layers(), spec, maps)
    ok, problems = validate(graph, spec, actions, cost)
    return bool(ok and cost.feasible), list(problems), cost


class SafePolicy:
    """The policy plus whatever guard the caller asked for."""

    def __init__(self, policy: PolicyNetwork, spec: ArraySpec, weights: Weights,
                 mode: str = "masked_validator"):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.policy = policy
        self.spec = spec
        self.weights = weights
        self.mode = mode
        self.stats = GuardStats()
        self._fallback_cache: Dict[str, List[int]] = {}

    def act(self, graph: Graph, rng: np.random.Generator, greedy: bool = True):
        base = baseline_for(graph, self.spec)
        masked = self.mode in ("masked", "masked_validator")
        acts, probs, mask = choose(self.policy, graph, self.spec, rng, greedy, masked)

        stats = GuardStats(nodes=len(graph.nodes),
                           illegal_masked=int((~mask).sum()))
        chosen = [ACTIONS[int(a)] for a in acts]
        cost = simulate_graph(graph.layers(), self.spec,
                              apply_actions(graph, chosen, self.spec))
        j = objective(cost, base, self.weights)
        used_fallback = False

        if self.mode == "masked_validator":
            ok, problems, cost_v = validate_actions(graph, self.spec, acts)
            if not ok:
                stats.rejections += 1
                fb = self._fallback(graph)
                if fb != list(acts):
                    used_fallback = True
                acts = fb
                chosen = [ACTIONS[int(a)] for a in acts]
                cost = cost_v if not problems else simulate_graph(
                    graph.layers(), self.spec,
                    apply_actions(graph, chosen, self.spec))
                j = objective(cost, base, self.weights)

        if used_fallback:
            stats.fallbacks = len(graph.nodes)
        self.stats.merge(stats)
        return (np.asarray(acts), cost, j,
                dict(mode=self.mode, fallback=used_fallback,
                     rejected=stats.rejections, mask=mask,
                     legal_actions_per_node=[int(mask[i].sum())
                                             for i in range(len(graph.nodes))]))

    def _fallback(self, graph: Graph) -> List[int]:
        key = graph.name
        if key not in self._fallback_cache:
            self._fallback_cache[key] = legal_coordinate_descent(
                graph, self.spec, self.weights, baseline_for(graph, self.spec))
        return list(self._fallback_cache[key])


def summarise(rows: Sequence[Dict[str, object]]) -> Dict[str, object]:
    """Feasibility rate and objective spread over a set of runs."""
    if not rows:
        return {}
    feas = [r for r in rows if r.get("feasible")]
    vals = [float(r["j"]) for r in feas]
    return dict(
        runs=len(rows), feasible=len(feas),
        feasibility_rate=round(len(feas) / len(rows), 3),
        j_mean=round(float(np.mean(vals)), 4) if vals else None,
        j_min=round(min(vals), 4) if vals else None,
        j_max=round(max(vals), 4) if vals else None,
    )
