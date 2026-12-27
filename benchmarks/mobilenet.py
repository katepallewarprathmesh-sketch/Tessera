"""MobileNetV2, built from its inverted residual table.

Each block is three matrix multiplies: a 1 by 1 expansion, a 3 by 3 depthwise
convolution that is K = 9 per channel, and a 1 by 1 projection. The depthwise
layer is where a systolic array wastes the most, because K is 9 and 9 is shorter
than the array is deep, so this benchmark exists to make the optimiser face a
layer that cannot be filled.
"""

from __future__ import annotations

from models.workload_parser import Graph, Node, chain, conv_gemm, register

# (expansion, channels, repeats, stride) for the published 224 input network
BLOCKS = (
    (1, 16, 1, 1), (6, 24, 2, 2), (6, 32, 3, 2), (6, 64, 4, 2),
    (6, 96, 3, 1), (6, 160, 3, 2), (6, 320, 1, 1),
)


@register
def mobilenetv2(input_hw: int = 224) -> Graph:
    nodes = [conv_gemm("stem", input_hw, 3, 32, 3, 2)]
    hw = input_hw // 2
    cin = 32
    for bi, (expand, cout, repeats, stride) in enumerate(BLOCKS):
        mid = cin * expand
        for r in range(repeats):
            step = stride if r == 0 else 1
            if expand != 1:
                nodes.append(Node(f"b{bi}r{r}exp", "conv", hw * hw if step == 1 else (hw // step) ** 2,
                                  cin, mid, note="1x1 expansion"))
            out_hw = hw // step
            nodes.append(Node(f"b{bi}r{r}dw", "depthwise", out_hw * out_hw, 9, mid,
                              note="3x3 depthwise, K is 9"))
            nodes.append(Node(f"b{bi}r{r}prj", "conv", out_hw * out_hw, mid, cout,
                              note="1x1 projection"))
            hw = out_hw
            cin = cout
    nodes.append(conv_gemm("head", hw, cin, 1280, 1))
    nodes.append(Node("fc", "gemm", 1, 1280, 1000))
    return chain("mobilenetv2", nodes)
