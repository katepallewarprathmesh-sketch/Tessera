"""Four ways to choose a schedule, all measured the same way.

The point of a baseline is to be strong. A random search that only tries the
first tile size is not a baseline, it is a straw man, so all four of these search
the same 864 action space the agent searches, with the same simulator, and are
charged for every evaluation they spend.

Reported for each: the objective reached, the hardware numbers of the winner, the
number of simulator calls it took, and the wall clock. A learned policy that wins
on hardware numbers but needs a thousand times the search to do it has not won
anything, so the cost of searching is reported next to the result.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

import numpy as np

from hardware.cycle_simulator import ArraySpec, GraphCost, simulate_graph
from models.policy_network import ACTIONS, Action
from models.workload_parser import Graph
from training.reward_function import Baseline, Weights, objective

from environment.mac_optimization_env import apply_actions
from optimizer.tile_optimizer import analytical_tiling


@dataclass
class Result:
    name: str
    j: float
    cycles: int
    energy_pj: float
    dram: int
    util: float
    evaluations: int
    seconds: float
    actions: List[Action] = field(default_factory=list)

    def row(self) -> Dict[str, object]:
        return dict(name=self.name, j=round(self.j, 4), cycles=self.cycles,
                    energy_nj=round(self.energy_pj / 1000, 2), dram=self.dram,
                    util=round(self.util, 4), evaluations=self.evaluations,
                    seconds=round(self.seconds, 2))


class _Scorer:
    """One place that prices an action list, so the evaluation count is honest."""

    def __init__(self, graph: Graph, spec: ArraySpec, base: Baseline, w: Weights):
        self.graph, self.spec, self.base, self.w = graph, spec, base, w
        self.n = 0

    def __call__(self, actions: Sequence[Action]):
        self.n += 1
        cost = simulate_graph(self.graph.layers(), self.spec, apply_actions(self.graph, actions, self.spec))
        return cost, objective(cost, self.base, self.w)

    def result(self, name: str, actions: Sequence[Action], cost: GraphCost, j: float,
               t0: float) -> Result:
        return Result(name, j, cost.cycles, cost.energy_pj, cost.dram_bytes, cost.util,
                      self.n, time.perf_counter() - t0, list(actions))


def analytical(graph: Graph, spec: ArraySpec, base: Baseline, w: Weights) -> Result:
    """One configuration from the textbook rule. No search at all."""
    sc = _Scorer(graph, spec, base, w)
    t0 = time.perf_counter()
    acts = [analytical_tiling(spec, n.M, n.K, n.N) for n in graph.nodes]
    cost, j = sc(acts)
    return sc.result("analytical tiling", acts, cost, j, t0)


def random_search(graph: Graph, spec: ArraySpec, base: Baseline, w: Weights,
                  budget: int = 300, seed: int = 0) -> Result:
    rng = np.random.default_rng(seed)
    sc = _Scorer(graph, spec, base, w)
    t0 = time.perf_counter()
    best = None
    for _ in range(budget):
        acts = [ACTIONS[rng.integers(len(ACTIONS))] for _ in graph.nodes]
        cost, j = sc(acts)
        if best is None or j < best[0]:
            best = (j, acts, cost)
    return sc.result("random search", best[1], best[2], best[0], t0)


def evolutionary(graph: Graph, spec: ArraySpec, base: Baseline, w: Weights,
                 budget: int = 300, pop: int = 16, seed: int = 0) -> Result:
    """A small genetic algorithm over the per layer action indices."""
    rng = np.random.default_rng(seed)
    sc = _Scorer(graph, spec, base, w)
    t0 = time.perf_counter()
    L, A = len(graph.nodes), len(ACTIONS)

    def decode(genome):
        return [ACTIONS[int(i) % A] for i in genome]

    popn = [rng.integers(0, A, L) for _ in range(pop)]
    scored = [(j, g, c) for g in popn for c, j in [sc(decode(g))]]
    best = min(scored, key=lambda t: t[0])

    while sc.n < budget:
        scored.sort(key=lambda t: t[0])
        parents = scored[:max(2, pop // 2)]
        kids = []
        for _ in range(pop):
            a = parents[rng.integers(len(parents))][1]
            b = parents[rng.integers(len(parents))][1]
            cut = rng.integers(1, max(2, L))
            child = np.concatenate([a[:cut], b[cut:]])
            for i in range(L):
                if rng.random() < 0.25:
                    child[i] = rng.integers(0, A)
            kids.append(child)
        scored = [(j, g, c) for g in kids for c, j in [sc(decode(g))]]
        cand = min(scored, key=lambda t: t[0])
        if cand[0] < best[0]:
            best = cand
    return sc.result("evolutionary search", decode(best[1]), best[2], best[0], t0)


def bayesian(graph: Graph, spec: ArraySpec, base: Baseline, w: Weights,
             budget: int = 300, init: int = 20, seed: int = 0) -> Result:
    """Gaussian process surrogate over a continuous encoding, expected improvement.

    The encoding maps each layer's action index into the unit interval, so the
    kernel sees neighbouring configurations as similar, which is the assumption
    the whole method rests on.
    """
    import warnings
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern
    from scipy.stats import norm

    warnings.filterwarnings("ignore", category=ConvergenceWarning)

    rng = np.random.default_rng(seed)
    sc = _Scorer(graph, spec, base, w)
    t0 = time.perf_counter()
    L, A = len(graph.nodes), len(ACTIONS)

    def decode(x):
        idx = np.clip((x * A).astype(int), 0, A - 1)
        return [ACTIONS[int(i)] for i in idx]

    X = rng.random((init, L))
    y = np.array([sc(decode(x))[1] for x in X])

    gp = GaussianProcessRegressor(kernel=Matern(nu=2.5), normalize_y=True,
                                  alpha=1e-6, n_restarts_optimizer=1, random_state=seed)
    best = None
    while sc.n < budget:
        gp.fit(X, y)
        pool = rng.random((256, L))
        mu, sd = gp.predict(pool, return_std=True)
        mu_best = y.min()
        z = (mu_best - mu) / np.maximum(sd, 1e-9)
        ei = (mu_best - mu) * norm.cdf(z) + sd * norm.pdf(z)
        x = pool[int(np.argmax(ei))]
        cost, j = sc(decode(x))
        X = np.vstack([X, x])
        y = np.append(y, j)
        if best is None or j < best[0]:
            best = (j, decode(x), cost)
    return sc.result("bayesian optimisation", best[1], best[2], best[0], t0)
