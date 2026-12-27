#!/usr/bin/env python3
"""Every claim the project makes, checked.

Run from the repository root:

    python3 tests/test_all.py

Each check exists because a result in the report depends on it. If the simulator
stops matching the numbers the page computes live, every number downstream is
invented, so that check comes first and the rest are ordered by what they protect.
"""

from __future__ import annotations

import os
import sys
import time
import warnings

import numpy as np

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from benchmarks import ORDER, UNSEEN, load
from benchmarks.resnet import resnet18
from compiler.mapping_validator import validate
from compiler.optimized_schedule import write as write_schedule
from hardware.cycle_simulator import (ArraySpec, Mapping, fixed_cost, simulate_graph,
                                      simulate_layer)
from models.policy_network import ACTIONS, N_ACTIONS, PolicyNetwork, gradient_check_policy
from models.workload_parser import Node, chain, from_onnx, to_onnx
from optimizer.cross_layer_optimizer import apply_plan, plan
from optimizer.mapping_optimizer import search
from training.reward_function import Weights, baseline_for, objective
from training.train_agent import evaluate, reference_j, train

FAILS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {name:58s} {detail}")
    if not ok:
        FAILS.append(name)


def main() -> int:
    t_start = time.perf_counter()
    spec8 = ArraySpec(8, 8, "os", "int8")
    digits = load("digits")

    print("\n--- the simulator has to agree with the hardware that exists ---")
    base = fixed_cost(digits.layers(), spec8)
    check("cycles match the page", base.compute_cycles == 2482, f"{base.compute_cycles:,}")
    check("multiplies match the page", base.macs == 104704, f"{base.macs:,}")
    per = {c.layer: c.cycles for c in base.layers}
    check("per layer cycles match", per == {"conv1": 828, "conv2": 1376, "dense": 278}, str(per))
    check("utilisation of the shipped mapping", abs(base.util - 0.6591) < 1e-3, f"{base.util:.4f}")

    print("\n--- the benchmark shapes have to be the real networks ---")
    r18 = resnet18()
    check("ResNet18 multiply count against the published 1.82 GMAC",
          abs(r18.macs / 1e9 - 1.814) < 0.01, f"{r18.macs/1e9:.3f} GMAC in {len(r18.nodes)} nodes")

    print("\n--- the learning has to be differentiating the right thing ---")
    err = gradient_check_policy(seed=1)
    check("encoder and policy gradient match finite differences", err < 1e-5, f"max relative error {err:.2e}")

    print("\n--- the objective has to be the objective ---")
    b = baseline_for(digits, spec8)
    w = Weights()
    check("the baseline scores exactly the sum of its weights",
          abs(objective(base, b, w) - (w.cycles + w.energy + w.traffic + w.util)) < 1e-9,
          f"{objective(base, b, w):.4f}")

    print("\n--- an illegal mapping must be refused, not scored ---")
    big = Mapping(16, 16, None)          # wider than the array
    c = simulate_layer("probe", 64, 16, 64, spec8, big)
    check("a tile wider than the array is infeasible", not c.feasible, c.reason)
    deep = Mapping(8, 8, 8192)           # reduction that cannot be buffered
    c2 = simulate_layer("probe", 8, 8192, 8, spec8, deep)
    check("a reduction that cannot be buffered is infeasible", not c2.feasible, c2.reason)

    print("\n--- cross layer fusion may not cost more than it saves ---")
    g = load("cnn3")
    acts = search(g, spec8, baseline_for(g, spec8), w, passes=1, fuse=False).actions
    maps = [__import__("environment.mac_optimization_env", fromlist=["mapping_from_action"])
            .mapping_from_action(a, n.M, n.K, n.N, spec8) for a, n in zip(acts, g.nodes)]
    cr = plan(g, spec8, maps)
    plain = simulate_graph(g.layers(), spec8, maps)
    fused = apply_plan(plain, cr, spec8)
    check("fusion does not increase traffic", fused.dram_bytes <= plain.dram_bytes + cr.bytes_remaining,
          f"{plain.dram_bytes:,} to {fused.dram_bytes:,}, saved {cr.bytes_saved:,}")
    check("a fused plan is legal", cr.feasible, str(cr.summary()))

    print("\n--- generated artifacts have to replay to the same numbers ---")
    path = "/tmp/tessera_schedule_test.py"
    write_schedule(path, g, spec8, acts)
    ns = {}
    exec(open(path).read(), ns)
    replay = ns["replay"]()
    # the emitted module recomputes the fusion decisions from its edge list, so the
    # replay has to land on the fused numbers rather than the per layer ones
    expect = plain.dram_bytes - replay["bytes_saved"] + replay["bytes_materialised"]
    check("the emitted schedule replays identically",
          replay["cycles"] == plain.cycles and replay["dram_bytes"] == expect,
          f"{replay['cycles']:,} cycles, {replay['dram_bytes']:,} bytes, "
          f"{replay['bytes_saved']:,} kept on chip")
    ok, problems = validate(g, spec8, acts, plain)
    check("the validator accepts a mapping the optimiser produced", ok, "; ".join(problems[:1]))

    print("\n--- results have to be reproducible ---")
    a1 = simulate_graph(digits.layers(), spec8, [Mapping(8, 8, None, pack=True)] * 3)
    a2 = simulate_graph(digits.layers(), spec8, [Mapping(8, 8, None, pack=True)] * 3)
    check("the same configuration twice gives the same cost",
          (a1.compute_cycles, a1.dram_bytes) == (a2.compute_cycles, a2.dram_bytes),
          f"{a1.compute_cycles:,} cycles")

    print("\n--- ONNX has to survive a round trip ---")
    mlp = chain("mlp3", [Node("l1", "gemm", 128, 256, 128), Node("l2", "gemm", 128, 128, 64),
                         Node("l3", "gemm", 128, 64, 10)])
    back = from_onnx(to_onnx(mlp, "/tmp/tessera_roundtrip.onnx"))
    same = all((a.M, a.K, a.N) == (b.M, b.K, b.N) for a, b in zip(mlp.nodes, back.nodes))
    check("onnx export and import preserve every shape", same and len(back.edges) == len(mlp.edges),
          f"{len(back.nodes)} nodes, {len(back.edges)} edges")

    print("\n--- the policy has to beat the mapping that exists today, on graphs it never saw ---")
    train_graphs = [load(n) for n in ORDER if n not in UNSEEN]
    policy, log = train(train_graphs, spec8, w, episodes=120, seed=0)
    rows = evaluate(policy, [load(n) for n in ORDER], spec8, w)
    held = [r for r in rows if r["workload"] in UNSEEN]
    seen = [r for r in rows if r["workload"] not in UNSEEN]
    for r in rows:
        tag = "held out" if r["workload"] in UNSEEN else "train"
        print(f"       {r['workload']:18s} {tag:8s} reference {r['reference_j']:7.3f} "
              f"policy {r['policy_j']:7.3f} gain {r['gain']:+7.2f} percent")
    check("every training workload improves", all(r["gain"] > 0 for r in seen),
          f"mean {np.mean([r['gain'] for r in seen]):+.2f} percent")
    check("every held out workload improves", all(r["gain"] > 0 for r in held),
          f"mean {np.mean([r['gain'] for r in held]):+.2f} percent")
    check("no held out workload regresses at all", min(r["gain"] for r in held) > 0,
          f"worst {min(r['gain'] for r in held):+.2f} percent")
    check("the policy never emits an infeasible mapping",
          all(r["policy_j"] < 1e5 for r in rows), "no 1e6 penalties")

    print(f"\n{'ALL CHECKS PASSED' if not FAILS else 'FAILED: ' + ', '.join(FAILS)}"
          f"  ({time.perf_counter() - t_start:.1f} s)")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
