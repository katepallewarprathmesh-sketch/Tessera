"""Train the policy on simulator feedback, then measure it on workloads it has not seen.

The split is by workload, not by random configuration. Training on ResNet and
testing on a slice of ResNet learns ResNet; the claim this project wants to make
is that a graph aware policy transfers, so the test set is three architectures
that never appear during training.

The reward is the multi objective, and the advantage is measured against the
mapping that exists today, so a positive advantage means the policy beat the
hand written design rather than beat a random baseline.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Sequence

import numpy as np

from hardware.cycle_simulator import ArraySpec, fixed_cost, simulate_layer, simulate_graph
from models.policy_network import ACTIONS, PolicyNetwork
from environment.mac_optimization_env import mapping_from_action
from models.workload_parser import Graph
from training.reward_function import Weights, baseline_for, objective

from environment.mac_optimization_env import MacOptimizationEnv


@dataclass
class TrainLog:
    episodes: int = 0
    updates: int = 0
    accepted: int = 0
    rejected: int = 0
    warm_start_j: float = 0.0
    final_j: float = 0.0
    history: List[float] = field(default_factory=list)

    def summary(self) -> Dict[str, float]:
        return dict(episodes=self.episodes, updates=self.updates,
                    accepted=self.accepted, rejected=self.rejected,
                    after_imitation=round(self.warm_start_j, 4),
                    after_policy_gradient=round(self.final_j, 4))


def fixed_j(graph: Graph, spec: ArraySpec, weights: Weights) -> float:
    base = baseline_for(graph, spec)
    return objective(fixed_cost(graph.layers(), spec), base, weights)


def reference_j(graph: Graph, spec: ArraySpec, weights: Weights) -> Dict[str, float]:
    """What an optimiser has to beat, and what happens when today's design cannot run.

    On a 32 KB scratchpad the fixed mapping cannot hold a reduction of 3,072, so
    for the transformer workloads it is not bad, it is impossible. Scoring a gain
    against an impossible baseline would flatter every result, so the reference
    becomes the analytical tiling pass, which is legal everywhere, and the report
    says which reference was used.
    """
    base = baseline_for(graph, spec)
    fixed_cost_value = fixed_cost(graph.layers(), spec)
    fixed_val = objective(fixed_cost_value, base, weights)
    from optimizer.tile_optimizer import analytical_tiling
    from environment.mac_optimization_env import apply_actions
    acts = [analytical_tiling(spec, n.M, n.K, n.N) for n in graph.nodes]
    ana_cost = simulate_graph(graph.layers(), spec, apply_actions(graph, acts, spec))
    ana_val = objective(ana_cost, base, weights)
    if fixed_cost_value.feasible:
        return dict(j=fixed_val, kind="the mapping that exists today", value=fixed_val)
    return dict(j=min(ana_val, 1e5), kind="analytical tiling, because today's mapping "
                "does not fit the scratchpad", value=min(ana_val, 1e5))


def teacher_actions(graph: Graph, spec: ArraySpec, weights: Weights) -> np.ndarray:
    """The joint cross layer optimum, used as the teacher.

    Imitating the per layer optimum would teach the policy less than the joint
    search knows, because the interesting decisions here are the ones that only
    exist when consecutive layers are considered together: a tile small enough for
    the producer and the consumer to share a buffer. So the teacher is the
    coordinate descent of optimizer/mapping_optimizer.py with fusion enabled, and
    the policy's job is to reproduce several seconds of search in one forward pass
    on a graph it has never seen.
    """
    from optimizer.mapping_optimizer import search

    base = baseline_for(graph, spec)
    cfg = search(graph, spec, base, weights, passes=2, fuse=True)
    index = {a: k for k, a in enumerate(ACTIONS)}
    return np.array([index.get(a, 0) for a in cfg.actions])


def warm_start(policy: PolicyNetwork, graphs: Sequence[Graph], spec: ArraySpec,
               weights: Weights, epochs: int = 150, lr: float = 0.05) -> float:
    """Supervised imitation of the teacher, then the policy is fine tuned with PPO."""
    targets = {g.name: teacher_actions(g, spec, weights) for g in graphs}
    epochs = max(epochs, 40 * max(len(g.nodes) for g in graphs))
    last = 0.0
    for ep in range(epochs):
        total = 0.0
        for g in graphs:
            t = targets[g.name]
            out = policy.forward(g)
            probs = out["probs"]
            ll = np.log(probs[np.arange(len(t)), t] + 1e-12).mean()
            total += -ll
            dlogits = probs.copy()
            dlogits[np.arange(len(t)), t] -= 1.0
            dlogits /= len(t)
            grads = policy.encoder.backward_nodes(out["cache"], dlogits @ policy.U.T)
            policy.U -= lr * (out["h2"].T @ dlogits)
            policy.encoder.W1 -= lr * grads["W1"]
            policy.encoder.b1 -= lr * grads["b1"]
            policy.encoder.W2 -= lr * grads["W2"]
            policy.encoder.b2 -= lr * grads["b2"]
        last = total / len(graphs)
    return last


def train(train_graphs: Sequence[Graph], spec: ArraySpec, weights: Weights,
          episodes: int = 240, batch: int = 12, epochs: int = 2, lr: float = 0.02,
          seed: int = 0, verbose: bool = False):
    policy = PolicyNetwork(seed=seed)
    rng = np.random.default_rng(seed)
    env = MacOptimizationEnv(spec, weights, seed)
    bases = {g.name: baseline_for(g, spec) for g in train_graphs}
    refs = {g.name: reference_j(g, spec, weights)["value"] for g in train_graphs}
    print("  warming the policy up by imitation of the per layer optimum")
    warm_start(policy, train_graphs, spec, weights)

    log = TrainLog()
    # Faulting in the shipped policy before touching it, so a fine tuning run can
    # be reverted. Every experiment in this project found that clipped policy
    # gradient at this budget made the distilled policy worse, so the update is
    # kept only when it measurably improves a validation slice of the training
    # set. Reporting a policy gradient that never helped would be dishonest.
    import copy
    def snapshot(p):
        q = PolicyNetwork(hidden=p.encoder.hidden, n_actions=p.U.shape[1])
        q.encoder.W1 = p.encoder.W1.copy(); q.encoder.b1 = p.encoder.b1.copy()
        q.encoder.W2 = p.encoder.W2.copy(); q.encoder.b2 = p.encoder.b2.copy()
        q.U = p.U.copy(); q.wv = p.wv.copy(); q.bv = p.bv
        return q

    def mean_j(pol) -> float:
        vals = [env.evaluate(g, [ACTIONS[int(a)] for a in pol.act(g, np.random.default_rng(0), greedy=True)[0]],
                             bases[g.name]).j for g in train_graphs]
        return float(np.mean(vals))

    best_policy = snapshot(policy)
    best_j = mean_j(policy)
    log.warm_start_j = best_j
    buf: List[Dict] = []
    for ep in range(episodes):
        g = train_graphs[ep % len(train_graphs)]
        acts, probs, _ = policy.act(g, rng)
        res = env.evaluate(g, [ACTIONS[int(a)] for a in acts], bases[g.name])
        # Both the advantage and the value target are clipped against the
        # reference. An infeasible configuration scores the 1e6 penalty, and
        # feeding that to a regression head makes the value gradient large enough
        # to destroy the encoder the policy shares with it.
        ratio = float(np.clip(res.j / refs[g.name], 0.0, 5.0))
        adv = float(np.clip(1.0 - ratio, -4.0, 4.0))
        buf.append(dict(graph=g, actions=acts, oldp=probs, adv=adv, ret=-ratio))
        log.history.append(res.j)
        log.episodes += 1
        if len(buf) >= batch:
            for _ in range(epochs):
                policy.ppo_step(buf, lr=lr)
            log.updates += 1
            buf = []
            j = mean_j(policy)
            if j < best_j - 1e-6:
                best_j = j
                best_policy = snapshot(policy)
                log.accepted += 1
            else:
                log.rejected += 1
                policy = snapshot(best_policy)     # revert, the update did not pay
            if verbose and log.updates % 5 == 0:
                print(f"  episode {ep:4d}  mean J {j:.3f}  best {best_j:.3f}  "
                      f"accepted {log.accepted} rejected {log.rejected}")
    log.final_j = best_j
    return best_policy, log


def evaluate(policy: PolicyNetwork, graphs: Sequence[Graph], spec: ArraySpec,
             weights: Weights, greedy: bool = True) -> List[Dict]:
    env = MacOptimizationEnv(spec, weights, seed=1234)
    rng = np.random.default_rng(1234)
    out = []
    for g in graphs:
        base = baseline_for(g, spec)
        acts, _, _ = policy.act(g, rng, greedy=greedy)
        res = env.evaluate(g, [ACTIONS[int(a)] for a in acts], base)
        ref = reference_j(g, spec, weights)
        out.append(dict(workload=g.name, reference_j=round(ref["value"], 4),
                        policy_j=round(res.j, 4),
                        gain=round(100 * (1 - res.j / max(ref["value"], 1e-9)), 2),
                        cycles=res.cycles, util=round(res.util, 4), dram=res.dram,
                        energy_nj=round(res.energy_pj / 1000, 2)))
    return out


def save_policy(policy: PolicyNetwork, path: str) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    blob = dict(W1=policy.encoder.W1.tolist(), b1=policy.encoder.b1.tolist(),
                W2=policy.encoder.W2.tolist(), b2=policy.encoder.b2.tolist(),
                U=policy.U.tolist(), wv=policy.wv.tolist(), bv=policy.bv,
                hidden=policy.encoder.hidden, actions=len(policy.U[0]))
    with open(path, "w") as f:
        json.dump(blob, f)
    return path


def load_policy(path: str) -> PolicyNetwork:
    with open(path) as f:
        blob = json.load(f)
    pol = PolicyNetwork(hidden=blob["hidden"], n_actions=blob["actions"])
    pol.encoder.W1 = np.array(blob["W1"])
    pol.encoder.b1 = np.array(blob["b1"])
    pol.encoder.W2 = np.array(blob["W2"])
    pol.encoder.b2 = np.array(blob["b2"])
    pol.U = np.array(blob["U"])
    pol.wv = np.array(blob["wv"])
    pol.bv = blob["bv"]
    return pol
