"""The benchmark registry the CLI and the tests both draw from."""

from __future__ import annotations

from models.workload_parser import Graph, REGISTRY

from . import cnn, gemm, mobilenet, resnet, transformer  # noqa: F401  (registration side effect)

# the order the report prints, smallest to largest
ORDER = ("digits", "cnn3", "gemm_square", "gemm_shapes", "transformer_block",
         "attention_only", "mobilenetv2", "resnet18")

# partition used for the generalisation claim: the agent trains on these and is
# measured on the rest, so a number it reports on an unseen workload means it
UNSEEN = ("transformer_block", "attention_only", "mobilenetv2")


def load(name: str) -> Graph:
    if name not in REGISTRY:
        raise KeyError(f"unknown workload {name}, try one of {sorted(REGISTRY)}")
    return REGISTRY[name]()


def all_workloads():
    return [load(n) for n in ORDER]
