"""Classical per layer tiling, the strongest non learning baseline.

Exhaustive over the same action space the agent uses, so a comparison against it
is a comparison of search strategies and not of search spaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Sequence, Tuple

from hardware.cycle_simulator import ArraySpec, Cost, Mapping, simulate_layer
from models.policy_network import ACTIONS, Action
from models.workload_parser import Graph

from environment.mac_optimization_env import mapping_from_action


def enumerate_actions(spec: ArraySpec) -> Tuple[Action, ...]:
    """Everything the agent can pick, which is also everything the baselines try."""
    return ACTIONS


def layer_candidates(tag: str, M: int, K: int, N: int, spec: ArraySpec,
                     actions: Sequence[Action] = None):
    """The cost of every legal schedule for one layer."""
    out = []
    for a in (actions or ACTIONS):
        mp = mapping_from_action(a, M, K, N, spec)
        c = simulate_layer(tag, M, K, N, spec, mp)
        if c.feasible:
            out.append((a, mp, c))
    return out


def best_for_layer(tag: str, M: int, K: int, N: int, spec: ArraySpec, key):
    """key(cost) -> comparable score, lower is better."""
    best = None
    for a, mp, c in layer_candidates(tag, M, K, N, spec):
        s = key(c)
        if best is None or s < best[0]:
            best = (s, a, mp, c)
    if best is None:
        return None, None
    return best[1], best[3]


def analytical_tiling(spec: ArraySpec, M: int = 1, K: int = 1, N: int = 1) -> Action:
    """The textbook rule: whole array tile, weights resident, K tiled to fit.

    The K part is not decoration. A reduction of 3,072 does not fit a 32 KB
    scratchpad in one pass, so an engineer who does not tile K produces a mapping
    that cannot run at all. The rule picks the smallest split that fits, which is
    what a person would do, so that beating this baseline means something.
    """
    from environment.mac_optimization_env import mapping_from_action
    from hardware.cycle_simulator import simulate_layer
    tile = max(spec.rows, spec.cols)
    best = None
    for split in (1, 4, 16, 64):
        a = Action(tile, "os", "weights", split)
        c = simulate_layer("probe", M, K, N, spec, mapping_from_action(a, M, K, N, spec))
        if c.feasible:
            return a
        best = a
    return best
