"""Emit the mapping artifact, with its provenance attached.

A configuration without provenance is a rumour. Every artifact this writes
carries the array, the precision, the objective weights, the workload it was
optimised for, and an explicit statement of what the numbers are: simulated from
an analytical model, not measured on silicon.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Dict, Sequence

from hardware.cycle_simulator import ArraySpec, GraphCost, Mapping
from models.policy_network import Action
from models.workload_parser import Graph

from environment.mac_optimization_env import mapping_from_action

SIMULATED_NOTE = ("cycles, bytes and energy are produced by hardware/cycle_simulator.py "
                  "and hardware/energy_model.py. They are analytical model output, not "
                  "RTL simulation and not silicon measurement.")


def mapping_dict(graph: Graph, spec: ArraySpec, actions: Sequence[Action]) -> Dict:
    layers = []
    for n, a in zip(graph.nodes, actions):
        mp = mapping_from_action(a, n.M, n.K, n.N, spec)
        layers.append(dict(
            layer=n.tag, op=n.op, M=n.M, K=n.K, N=n.N,
            tile=dict(tm=mp.tm, tn=mp.tn, tk=mp.tk),
            order=list(mp.order), resident=mp.resident,
            subarrays=mp.subarrays, pack=mp.pack,
            action=str(a),
        ))
    return dict(
        workload=graph.name,
        array=dict(rows=spec.rows, cols=spec.cols, pes=spec.pes,
                   precision=spec.precision, local_bytes=spec.local_bytes,
                   dram_bw=spec.dram_bw),
        layers=layers,
        provenance=dict(generated=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        simulator="hardware/cycle_simulator.py",
                        claim="analytical model", note=SIMULATED_NOTE),
    )


def write(path: str, graph: Graph, spec: ArraySpec, actions: Sequence[Action],
          cost: GraphCost, extra: Dict = None) -> str:
    blob = mapping_dict(graph, spec, actions)
    blob["metrics"] = dict(cycles=cost.cycles, compute_cycles=cost.compute_cycles,
                           util=round(cost.util, 5), dram_bytes=cost.dram_bytes,
                           energy_pj=round(cost.energy_pj, 2), feasible=cost.feasible)
    if extra:
        blob.update(extra)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(blob, f, indent=1)
    return path
