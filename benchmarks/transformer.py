"""A decoder block, the workload where arithmetic intensity stops being the story.

Every node in this benchmark is a large GEMM with a deep K, which is exactly the
shape a systolic array likes. It is included because a learned policy that only
ever sees convolution stacks will learn convolution habits, and generalisation is
measured on workloads it was not trained on.
"""

from __future__ import annotations

from models.workload_parser import Graph, Node, chain, register


@register
def transformer_block(seq: int = 512, dim: int = 768, heads: int = 12,
                      ffn: int = 3072) -> Graph:
    head_dim = dim // heads
    nodes = [
        Node("qkv", "gemm", seq, dim, 3 * dim, note="one fused projection"),
        Node("scores", "attention", heads * seq, head_dim, seq, note="Q x K per head"),
        Node("softmax", "attention", heads * seq, seq, head_dim, note="weights x V per head"),
        Node("proj", "gemm", seq, dim, dim),
        Node("ffn1", "gemm", seq, dim, ffn),
        Node("ffn2", "gemm", seq, ffn, dim),
    ]
    return chain("transformer_block", nodes)


@register
def attention_only(seq: int = 1024, dim: int = 768, heads: int = 12) -> Graph:
    head_dim = dim // heads
    return chain("attention_only", [
        Node("scores", "attention", heads * seq, head_dim, seq),
        Node("values", "attention", heads * seq, seq, head_dim),
    ])
