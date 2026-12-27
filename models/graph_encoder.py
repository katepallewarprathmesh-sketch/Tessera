"""A graph encoder with a hand written backward pass.

PyTorch and PyTorch Geometric are not available here and adding a 2 GB dependency
to a repository whose point is that it runs anywhere would be the wrong trade.
So this is a two round message passing encoder written directly in numpy, with
its analytic gradient checked against finite differences in the tests. If the
gradient check fails, the agent trains on noise, so the check is not decoration.

Node features are the ones that decide cost, nothing else: log M, log K, log N,
arithmetic intensity, and a one hot over the four operator kinds. A layer does
not care what it is called.
"""

from __future__ import annotations

import numpy as np

from models.workload_parser import Graph, OPS

FEATS = 4 + len(OPS)


def node_features(graph: Graph) -> np.ndarray:
    """One row per node, scaled so no single column dominates the first layer."""
    rows = []
    for n in graph.nodes:
        onehot = [1.0 if n.op == op else 0.0 for op in OPS]
        rows.append([
            np.log1p(n.M) / 12.0,
            np.log1p(n.K) / 12.0,
            np.log1p(n.N) / 12.0,
            min(4.0, np.log1p(n.arithmetic_intensity)) / 4.0,
            *onehot,
        ])
    return np.asarray(rows, dtype=np.float64)


def adjacency(graph: Graph) -> np.ndarray:
    """Symmetric, self excluded, row normalised laplacian free mean aggregator."""
    n = len(graph.nodes)
    a = np.zeros((n, n))
    for i, j in graph.edges:
        a[i, j] = 1.0
        a[j, i] = 1.0
    return a


class GraphEncoder:
    """h1 = relu(W1 x + b1), h2 = relu(W2 [h1 ; mean neighbour h1] + b2), pool to g."""

    def __init__(self, hidden: int = 16, seed: int = 0):
        rng = np.random.default_rng(seed)
        self.hidden = hidden
        self.W1 = rng.normal(0, 1.0 / np.sqrt(FEATS), (hidden, FEATS))
        self.b1 = np.zeros(hidden)
        self.W2 = rng.normal(0, 1.0 / np.sqrt(2 * hidden), (hidden, 2 * hidden))
        self.b2 = np.zeros(hidden)

    # ------------------------------------------------------------------ forward
    def forward(self, graph: Graph):
        x = node_features(graph)                      # (n, F)
        a = adjacency(graph)
        deg = a.sum(axis=1, keepdims=True)
        deg[deg == 0] = 1.0
        p = a / deg                                   # (n, n) mean over neighbours

        z1 = x @ self.W1.T + self.b1                  # (n, H)
        h1 = np.maximum(z1, 0.0)
        nb = p @ h1                                   # (n, H)
        cat = np.concatenate([h1, nb], axis=1)        # (n, 2H)
        z2 = cat @ self.W2.T + self.b2
        h2 = np.maximum(z2, 0.0)

        g_mean = h2.mean(axis=0)
        g_max = h2.max(axis=0)
        emb = np.concatenate([g_mean, g_max])         # (2H,)
        cache = dict(x=x, p=p, h1=h1, nb=nb, cat=cat, z1=z1, z2=z2, h2=h2, n=x.shape[0])
        return emb, cache

    # ----------------------------------------------------------------- backward
    def backward(self, cache, grad_emb: np.ndarray):
        """Gradients given d objective / d pooled embedding."""
        n = cache["h2"].shape[0]
        H = self.hidden
        g_mean, g_max = grad_emb[:H], grad_emb[H:]
        dh2 = np.tile(g_mean / n, (n, 1))
        h2 = cache["h2"]
        argmax = h2.argmax(axis=0)
        for j in range(H):
            dh2[argmax[j], j] += g_max[j]
        return self.backward_nodes(cache, dh2)

    def backward_nodes(self, cache, dh2: np.ndarray):
        """Gradients given d objective / d per node embedding, which is what a
        per layer policy needs because each layer chooses its own action."""
        H = self.hidden
        dz2 = dh2 * (cache["z2"] > 0)
        dW2 = dz2.T @ cache["cat"]
        db2 = dz2.sum(axis=0)
        dcat = dz2 @ self.W2                        # (n, 2H)

        dh1 = dcat[:, :H].copy()
        dnb = dcat[:, H:]
        # neighbour term flows back through the same h1 that was pooled
        dh1 += cache["p"].T @ dnb

        dz1 = dh1 * (cache["z1"] > 0)
        dW1 = dz1.T @ cache["x"]
        db1 = dz1.sum(axis=0)
        return dict(W1=dW1, b1=db1, W2=dW2, b2=db2)

    # ------------------------------------------------------------------- misc
    def params(self):
        return dict(W1=self.W1, b1=self.b1, W2=self.W2, b2=self.b2)

    def load(self, grads, lr: float):
        self.W1 -= lr * grads["W1"]
        self.b1 -= lr * grads["b1"]
        self.W2 -= lr * grads["W2"]
        self.b2 -= lr * grads["b2"]

    @property
    def dim(self) -> int:
        return 2 * self.hidden
