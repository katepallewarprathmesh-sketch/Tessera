"""ResNet18 as the shape table the architecture actually defines.

Not hand typed: the stage table below is the published ResNet18 structure, and
every conv shape is derived from it by the same rule the network uses, so the
node count and the multiply count can be checked against the reference model
(17 convolutions, 3 downsample convolutions, 1 classifier).
"""

from __future__ import annotations

from models.workload_parser import Graph, Node, chain, conv_gemm, register

STAGES = ((64, 2, 1), (128, 2, 2), (256, 2, 2), (512, 2, 2))


@register
def resnet18(input_hw: int = 224) -> Graph:
    nodes = [conv_gemm("stem", input_hw, 3, 64, 7, 2)]
    hw = input_hw // 2          # stride 2 on a padded 7x7
    hw //= 2                    # maxpool
    cin = 64
    for s, (cout, blocks, stride) in enumerate(STAGES, start=1):
        for b in range(blocks):
            step = stride if b == 0 else 1
            out_hw = hw // step          # only the first conv of a block strides
            nodes.append(conv_gemm(f"s{s}b{b}a", hw, cin, cout, 3, step))
            nodes.append(conv_gemm(f"s{s}b{b}b", out_hw, cout, cout, 3, 1))
            if b == 0 and (cin != cout or step != 1):
                nodes.append(Node(f"s{s}ds", "conv", out_hw * out_hw, cin, cout,
                                  note="1x1 projection"))
            hw = out_hw
            cin = cout
    nodes.append(Node("fc", "gemm", 1, 512, 1000))
    return chain("resnet18", nodes)
