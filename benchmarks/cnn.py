"""The one workload that is not a shape table.

`digits` is the network that exists in this repository as RTL, as INT8 weights
and as a bit exact software reference. Its shapes come from the shipped design,
not from a paper, which is why it is the only workload that can be tied back to
cycles: npu_top.v with N = 8 and a strip of 8 digits.

The tie is the whole reason this benchmark exists. Every other workload is a
shape table whose cost this project can only model.
"""

from __future__ import annotations

from models.workload_parser import Graph, Node, chain, register


@register
def digits() -> Graph:
    """8 digits per pass, conv 1 and conv 2 and the classifier. The RTL design."""
    return chain("digits", [
        Node("conv1", "conv", 288, 9, 8, note="8 digits x 36 windows, 3x3x1 kernel, 8 filters"),
        Node("conv2", "conv", 128, 72, 8, note="8 digits x 16 windows, 3x3x8 kernel, 8 filters"),
        Node("dense", "gemm", 8, 128, 10, note="4x4x8 flattened, 10 classes"),
    ])


@register
def cnn3(hw: int = 32) -> Graph:
    """A generic three layer convolution stack, used to check that the optimiser
    generalises away from the design it was tuned on."""
    from models.workload_parser import conv_gemm
    return chain("cnn3", [
        conv_gemm("c1", hw, 3, 16, 3),
        conv_gemm("c2", hw, 16, 32, 3),
        conv_gemm("c3", hw, 32, 64, 3),
        Node("fc", "gemm", 1, 64 * hw * hw, 10),
    ])
