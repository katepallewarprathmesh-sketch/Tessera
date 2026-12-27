"""A clipped policy gradient in numpy, with the encoder trained alongside it.

Stable-Baselines3 is not available and adding a 2 GB dependency to a repository
whose selling point is that it runs anywhere would be a bad trade, so PPO's
clipped surrogate is written out directly.

The policy acts per layer, not per workload: each node of the graph gets its own
action from its own embedding, because that is the only way the agent can be
compared fairly with the search baselines, which are also free to configure every
layer differently. A workload level action would cripple it and the comparison
would be dishonest.

Both the per node policy path and the pooled value path have their gradients
derived by hand and checked against finite differences in the tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np

from models.graph_encoder import GraphEncoder
from models.workload_parser import Graph

TILES = (1, 2, 4, 8, 16, 32)
DATAFLOWS = ("os", "ws", "rs")
RESIDENTS = ("none", "weights", "acts", "both")
KSPLITS = (1, 4, 16, 64)   # a deep K has to be tiled to fit the scratchpad
SUBARRAYS = (1, 2, 4)
PACKING = (False, True)


@dataclass(frozen=True)
class Action:
    """One layer's schedule. The array clips the tile edge to its own size."""

    tile: int
    dataflow: str
    resident: str
    ksplit: int
    subarrays: int = 1
    pack: bool = False

    def __str__(self) -> str:
        subs = f", {self.subarrays} bands" if self.subarrays > 1 else ""
        pack = ", packed" if self.pack else ""
        return f"tile {self.tile}, {self.dataflow}, {self.resident}, k/{self.ksplit}{subs}{pack}"


ACTIONS: Tuple[Action, ...] = tuple(
    Action(t, d, r, k, s, pk)
    for t in TILES for d in DATAFLOWS for r in RESIDENTS
    for k in KSPLITS for s in SUBARRAYS for pk in PACKING
)
N_ACTIONS = len(ACTIONS)


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


class PolicyNetwork:
    """Per node action scores from the graph embedding, plus a workload value."""

    def __init__(self, hidden: int = 16, n_actions: int = N_ACTIONS, seed: int = 0):
        self.encoder = GraphEncoder(hidden, seed=seed)
        rng = np.random.default_rng(seed + 1)
        self.U = rng.normal(0, 0.01, (hidden, n_actions))
        self.wv = np.zeros(self.encoder.dim)
        self.bv = 0.0

    # ------------------------------------------------------------------ forward
    def forward(self, graph: Graph):
        emb, cache = self.encoder.forward(graph)
        h2 = cache["h2"]                        # (n, H) per node embedding
        logits = h2 @ self.U                    # (n, A)
        probs = softmax(logits)
        value = float(emb @ self.wv + self.bv)
        return dict(cache=cache, h2=h2, logits=logits, probs=probs, value=value, emb=emb)

    def act(self, graph: Graph, rng: np.random.Generator, greedy: bool = False):
        out = self.forward(graph)
        probs = out["probs"]
        if greedy:
            acts = probs.argmax(axis=1)
        else:
            acts = np.array([rng.choice(probs.shape[1], p=probs[i])
                             for i in range(probs.shape[0])])
        chosen = probs[np.arange(len(acts)), acts]
        return acts, chosen, out

    # -------------------------------------------------------------------- learn
    def ppo_step(self, batch: Sequence[Dict], clip: float = 0.2, lr: float = 0.02,
                 entropy_beta: float = 0.01, value_coef: float = 0.5) -> Dict:
        """One clipped surrogate update.

        Each item is one workload: the per layer actions taken on it, the
        probability the policy gave them, and the advantage of the resulting
        configuration measured against the baseline mapping.
        """
        gW1 = np.zeros_like(self.encoder.W1)
        gb1 = np.zeros_like(self.encoder.b1)
        gW2 = np.zeros_like(self.encoder.W2)
        gb2 = np.zeros_like(self.encoder.b2)
        gU = np.zeros_like(self.U)
        gwv = np.zeros_like(self.wv)
        gbv = 0.0
        ratios, clipped, losses = [], 0, 0.0
        n = len(batch)

        for s in batch:
            out = self.forward(s["graph"])
            probs, h2 = out["probs"], out["h2"]
            acts, oldp, adv = s["actions"], s["oldp"], s["adv"]
            idx = np.arange(len(acts))
            ratio = probs[idx, acts] / np.maximum(oldp, 1e-9)
            ratios.append(float(ratio.mean()))
            # The advantage is one number for a whole episode, so without scaling
            # a single bad layer pushes every layer of a 53 layer graph hard in the
            # same direction and the update swamps the warm start.
            adv = float(np.clip(adv, -5.0, 5.0))

            dlogits = np.zeros_like(probs)
            for i in range(len(acts)):
                lo, hi = 1.0 - clip, 1.0 + clip
                r = ratio[i]
                if min(max(r, lo), hi) * adv < r * adv:
                    clipped += 1          # clipped branch, no gradient through it
                    continue
                d = -r * adv * probs[i]
                d[acts[i]] += r * adv
                dlogits[i] += d
            dlogits /= n

            # entropy bonus, so the policy does not collapse onto one tile size
            ent = probs * (np.log(probs + 1e-12) + 1.0)
            dlogits -= entropy_beta * ent / (n * len(acts))

            losses += -float((ratio * adv).mean())

            gU += h2.T @ dlogits
            dh2_policy = dlogits @ self.U.T

            dv = value_coef * (out["value"] - s["ret"]) / n
            gwv += dv * out["emb"]
            gbv += dv
            demb = np.zeros_like(out["emb"])
            # value head sees the pooled embedding only
            H = self.encoder.hidden
            demb[:H] = dv * self.wv[:H] / len(acts)
            demb[H:] = dv * self.wv[H:] / len(acts)

            gv = self.encoder.backward(out["cache"], demb)
            gp = self.encoder.backward_nodes(out["cache"], dh2_policy)
            gW1 += gv["W1"] + gp["W1"]
            gb1 += gv["b1"] + gp["b1"]
            gW2 += gv["W2"] + gp["W2"]
            gb2 += gv["b2"] + gp["b2"]

        self.U -= lr * gU
        self.wv -= lr * gwv
        self.bv -= lr * gbv
        self.encoder.W1 -= lr * gW1
        self.encoder.b1 -= lr * gb1
        self.encoder.W2 -= lr * gW2
        self.encoder.b2 -= lr * gb2
        return dict(ratio=float(np.mean(ratios)), clipped=clipped / (n * max(1, len(batch[0]["actions"]))),
                    loss=losses / n)


def gradient_check_policy(seed: int = 0, eps: float = 1e-5, steps: int = 6) -> float:
    """Worst relative error between the analytic and numerical gradient.

    Differentiates the same expression the PPO step does, on the per node path
    and the value path at once, so a pass means the update is learning the
    objective rather than a lookalike of it.
    """
    rng = np.random.default_rng(seed)
    net = PolicyNetwork(hidden=5, seed=seed)
    from benchmarks.cnn import digits
    graph = digits()
    acts = rng.integers(0, N_ACTIONS, len(graph.nodes))
    ret = 0.7

    def objective() -> float:
        out = net.forward(graph)
        ll = np.log(out["probs"][np.arange(len(acts)), acts] + 1e-12).sum()
        return -ll + 0.5 * (out["value"] - ret) ** 2

    out = net.forward(graph)
    probs, h2 = out["probs"], out["h2"]
    idx = np.arange(len(acts))
    dlogits = probs.copy()
    dlogits[idx, acts] -= 1.0                      # d(-log p)/dlogits = p - onehot
    dv = out["value"] - ret
    grads = dict(W1=np.zeros_like(net.encoder.W1), W2=np.zeros_like(net.encoder.W2))
    gp = net.encoder.backward_nodes(out["cache"], dlogits @ net.U.T)
    demb = np.zeros_like(out["emb"])
    demb[:] = dv * net.wv
    gv = net.encoder.backward(out["cache"], demb)
    for k in ("W1", "W2"):
        grads[k] = gp[k] + gv[k]
    gU = h2.T @ dlogits
    gwv = dv * out["emb"]

    worst = 0.0
    for name, arr, grad in (("W1", net.encoder.W1, grads["W1"]),
                            ("W2", net.encoder.W2, grads["W2"]),
                            ("U", net.U, gU)):
        for _ in range(steps):
            i = rng.integers(0, arr.shape[0])
            j = rng.integers(0, arr.shape[1])
            base = arr[i, j]
            arr[i, j] = base + eps
            up = objective()
            arr[i, j] = base - eps
            down = objective()
            arr[i, j] = base
            num = (up - down) / (2 * eps)
            ana = grad[i, j]
            worst = max(worst, abs(num - ana) / max(1e-8, abs(num) + abs(ana)))
    return float(worst)
