"""Cross layer execution: what it costs to hand a tensor from one layer to the next.

The per layer model prices what happens inside a layer. Between layers there is a
tensor, and unless the schedule keeps it on chip it is written out and read back,
which for these workloads is often more expensive than the arithmetic next to it.

Two things are decided here: whether a producer and a consumer can share a tile
small enough to stay resident, and what the schedule order has to be so that the
sharing is legal. Nothing is fused that does not fit, and the fit is checked
against the same scratchpad the per layer buffer check uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from hardware.cycle_simulator import ArraySpec, GraphCost, Mapping
from hardware.energy_model import width_bytes
from hardware.memory_model import buffer_peak_bytes
from models.workload_parser import Graph


@dataclass
class Step:
    index: int
    tag: str
    mapping: Mapping
    fused_from: int = -1


@dataclass
class CrossLayerPlan:
    steps: List[Step]
    fused: List[tuple]
    bytes_saved: int
    bytes_remaining: int
    feasible: bool
    notes: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, object]:
        return dict(steps=len(self.steps), fused_edges=len(self.fused),
                    bytes_saved=self.bytes_saved, bytes_remaining=self.bytes_remaining,
                    feasible=self.feasible)


def intermediate_bytes(graph: Graph, spec: ArraySpec) -> List[int]:
    """Bytes of each node's output tensor, which is what a hand off costs."""
    w = width_bytes(spec.precision)
    return [n.M * n.N * w for n in graph.nodes]


def plan(graph: Graph, spec: ArraySpec, mappings: Sequence[Mapping]) -> CrossLayerPlan:
    order = graph.topological()
    sizes = intermediate_bytes(graph, spec)
    fused, notes = [], []
    saved = 0
    remaining = 0

    steps = [Step(i, graph.nodes[i].tag, mappings[i]) for i in order]

    for a, b in graph.edges:
        producer, consumer = mappings[a], mappings[b]
        # the producer's output tile and the consumer's input tile have to be
        # live at the same time for the hand off to stay on chip
        pa = buffer_peak_bytes(producer.tm or spec.rows, producer.tn or spec.cols,
                               producer.tk or graph.nodes[a].K, spec.precision)
        cb = buffer_peak_bytes(consumer.tm or spec.rows, consumer.tn or spec.cols,
                               consumer.tk or graph.nodes[b].K, spec.precision)
        fits = (pa + cb) <= spec.local_bytes
        tensor = sizes[a]
        if fits:
            fused.append((a, b))
            saved += 2 * tensor        # the write and the read that do not happen
            for st in steps:
                if st.index == b:
                    st.fused_from = a
        else:
            remaining += 2 * tensor
            notes.append(f"{graph.nodes[a].tag} to {graph.nodes[b].tag}: "
                         f"{pa + cb:,} bytes do not fit {spec.local_bytes:,}, materialised")

    # legality: a fused edge must appear next to each other in the schedule
    pos = {st.index: k for k, st in enumerate(steps)}
    feasible = all(pos[b] == pos[a] + 1 for a, b in fused if a in pos and b in pos)
    if not feasible:
        notes.append("fused edges are not adjacent in the schedule, so the shared "
                     "buffer would be overwritten before it is read")

    return CrossLayerPlan(steps, fused, saved, remaining, feasible, notes)


def apply_plan(cost: GraphCost, cross: CrossLayerPlan, spec: ArraySpec) -> GraphCost:
    """Fold the hand off traffic into a graph cost without touching the per layer work."""
    out = GraphCost(layers=cost.layers, fuse_savings=cross.bytes_saved,
                    dram_bw=spec.dram_bw, precision=spec.precision)
    out.extra_dram = cross.bytes_remaining
    return out
