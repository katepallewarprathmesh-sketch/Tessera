"""Plain matrix multiplies, the smallest thing that can still be mis-scheduled."""

from __future__ import annotations

from models.workload_parser import Graph, Node, chain, register


@register
def gemm_square(n: int = 512) -> Graph:
    return chain("gemm_square", [Node("gemm", "gemm", n, n, n)])


@register
def gemm_shapes() -> Graph:
    """A square, a tall thin and a deep one, which want different tile shapes."""
    return chain("gemm_shapes", [
        Node("square", "gemm", 512, 512, 512),
        Node("thin", "gemm", 4096, 16, 4096, note="K is shorter than the array is deep"),
        Node("deep", "gemm", 64, 8192, 64, note="K is the only large dimension"),
    ])
