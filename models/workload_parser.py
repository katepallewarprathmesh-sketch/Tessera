"""The intermediate representation every other module speaks.

A workload is a directed graph of matrix multiplies. Convolution is a matrix
multiply with a shaped weight matrix, depthwise convolution is one small matrix
multiply per channel group, and attention is two of them, so one node type
covers all of the benchmarks without pretending that an activation function is
a hardware problem.

Shapes are the only thing the hardware cares about, so the IR deliberately drops
weights. That is not a shortcut, it is the point: the cost of a layer depends on
M, K and N and on nothing else, so a ResNet with random weights costs exactly
what a ResNet with trained weights costs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

OPS = ("gemm", "conv", "depthwise", "attention")


@dataclass(frozen=True)
class Node:
    tag: str
    op: str
    M: int
    K: int
    N: int
    out_bytes: int = 0
    note: str = ""

    def __post_init__(self):
        if self.op not in OPS:
            raise ValueError(f"{self.tag}: unknown op {self.op}")
        if min(self.M, self.K, self.N) < 1:
            raise ValueError(f"{self.tag}: empty dimension")

    @property
    def macs(self) -> int:
        return self.M * self.K * self.N

    @property
    def arithmetic_intensity(self) -> float:
        """Multiply per byte of operand traffic, the number the roofline turns on."""
        bytes_moved = (self.M * self.K + self.K * self.N) if self.K else 1
        return self.macs / bytes_moved


@dataclass(frozen=True)
class Graph:
    name: str
    nodes: Tuple[Node, ...]
    edges: Tuple[Tuple[int, int], ...] = ()
    source: str = "table"

    @property
    def macs(self) -> int:
        return sum(n.macs for n in self.nodes)

    def layers(self) -> Tuple[Tuple[str, int, int, int], ...]:
        return tuple((n.tag, n.M, n.K, n.N) for n in self.nodes)

    def successors(self, i: int) -> Tuple[int, ...]:
        return tuple(b for a, b in self.edges if a == i)

    def predecessors(self, i: int) -> Tuple[int, ...]:
        return tuple(a for a, b in self.edges if b == i)

    def topological(self) -> List[int]:
        indeg = {i: len(self.predecessors(i)) for i in range(len(self.nodes))}
        ready = [i for i in range(len(self.nodes)) if indeg[i] == 0]
        order: List[int] = []
        while ready:
            i = ready.pop(0)
            order.append(i)
            for j in self.successors(i):
                indeg[j] -= 1
                if indeg[j] == 0:
                    ready.append(j)
        if len(order) != len(self.nodes):
            raise ValueError(f"{self.name}: the graph has a cycle, so no schedule exists")
        return order

    def to_json(self) -> Dict:
        return dict(
            name=self.name, source=self.source,
            nodes=[dict(tag=n.tag, op=n.op, M=n.M, K=n.K, N=n.N,
                        macs=n.macs, intensity=round(n.arithmetic_intensity, 3))
                   for n in self.nodes],
            edges=[list(e) for e in self.edges],
            total_macs=self.macs,
        )


def chain(name: str, nodes: Sequence[Node], source: str = "table") -> Graph:
    """A plain feed forward stack, which is what all of these benchmarks are."""
    return Graph(name, tuple(nodes), tuple((i, i + 1) for i in range(len(nodes) - 1)), source)


def conv_gemm(tag: str, hw: int, cin: int, cout: int, k: int, stride: int = 1,
              note: str = "") -> Node:
    """A square convolution expressed as the GEMM the array actually executes."""
    out = (hw + 2 * (k // 2) - k) // stride + 1
    return Node(tag, "conv", out * out, cin * k * k, cout, note=note or f"{out}x{out}x{cout}")


def from_onnx(path: str) -> Graph:
    """Read a real ONNX file into the IR.

    Only the operators that are matrix multiplies on this hardware are kept:
    Gemm, MatMul and Conv. Elementwise operators are dependency carriers, so they
    are dropped as nodes but the edges are stitched through them, otherwise a
    ResNet's graph would be missing every skip connection after a ReLU.
    """
    try:
        import onnx
    except ImportError as e:                     # pragma: no cover
        raise RuntimeError("onnx is not installed, use the built in tables") from e
    from onnx import numpy_helper

    model = onnx.load(path)
    g = model.graph
    shapes, consts = {}, {}
    for vi in list(g.value_info) + list(g.input) + list(g.output):
        dims = [d.dim_value for d in vi.type.tensor_type.shape.dim]
        if all(d > 0 for d in dims):
            shapes[vi.name] = tuple(dims)
    for init in g.initializer:
        arr = numpy_helper.to_array(init)
        consts[init.name] = arr.shape

    nodes: List[Node] = []
    producer: Dict[str, int] = {}          # tensor name -> producing node index
    pending: Dict[str, List[str]] = {}     # tensor name -> tensors it carries
    edges = set()

    def resolve(name: str) -> List[str]:
        """Walk back through dropped pointwise ops to the tensors that matter."""
        if name in producer:
            return [name]
        return pending.get(name, [name])

    for op_node in g.node:
        op = op_node.op_type
        if op in ("Gemm", "MatMul"):
            a, b = op_node.input[0], op_node.input[1]
            if a in shapes and b in consts:
                M, K = shapes[a][-2], shapes[a][-1]
                N = consts[b][-1]
                nodes.append(Node(f"{op_node.name or 'gemm'}{len(nodes)}", "gemm", M, K, N))
        elif op == "Conv":
            x, w = op_node.input[0], op_node.input[1]
            if x in shapes and w in consts:
                cout, cin, kh, kw = consts[w]
                H, W = shapes[x][-2], shapes[x][-1]
                strides = [1, 1]
                for attr in op_node.attribute:
                    if attr.name == "strides":
                        strides = list(attr.ints)[:2]
                out_h = (H + 2 * (kh // 2) - kh) // strides[0] + 1
                out_w = (W + 2 * (kw // 2) - kw) // strides[1] + 1
                nodes.append(Node(f"{op_node.name or 'conv'}{len(nodes)}", "conv",
                                  out_h * out_w, cin * kh * kw, cout))
        else:
            for out in op_node.output:
                carry = []
                for inp in op_node.input:
                    carry.extend(resolve(inp))
                pending[out] = carry
            continue

        idx = len(nodes) - 1
        for inp in op_node.input:
            for src in resolve(inp):
                if src in producer:
                    edges.add((producer[src], idx))
        producer[op_node.output[0]] = idx

    graph = Graph(os.path.basename(path), tuple(nodes), tuple(sorted(edges)), source="onnx")
    if not nodes:
        raise ValueError(f"{path}: no Gemm, MatMul or Conv with static shapes found")
    return graph


def to_onnx(graph: Graph, path: str) -> str:
    """Write the IR as an ONNX file, so the import path is testable without a download."""
    try:
        import onnx
        from onnx import TensorProto, helper, numpy_helper
    except ImportError as e:                     # pragma: no cover
        raise RuntimeError("onnx is not installed") from e
    import numpy as np

    inits, nodes, value_info, prev = [], [], [], None
    first = graph.nodes[0]
    for k, n in enumerate(graph.nodes):
        wname = f"w{k}"
        inits.append(numpy_helper.from_array(
            (np.random.default_rng(k).normal(0, 0.1, (n.K, n.N))).astype(np.float32), wname))
        a = "x" if prev is None else prev
        out = f"t{k}"
        nodes.append(helper.make_node("MatMul", [a, wname], [out], name=n.tag))
        value_info.append(helper.make_tensor_value_info(out, TensorProto.FLOAT, [n.M, n.N]))
        prev = out
    model = helper.make_model(
        helper.make_graph(
            nodes, graph.name,
            [helper.make_tensor_value_info("x", TensorProto.FLOAT, [first.M, first.K])],
            [helper.make_tensor_value_info(prev, TensorProto.FLOAT, [graph.nodes[-1].M, graph.nodes[-1].N])],
            initializer=inits, value_info=value_info))
    model.ir_version = 8
    onnx.save(model, path)
    return path


def register(graph_fn):
    """Keep the benchmark list in one place so the CLI and the tests agree."""
    REGISTRY[graph_fn.__name__] = graph_fn
    return graph_fn


REGISTRY: Dict[str, object] = {}
