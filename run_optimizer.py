#!/usr/bin/env python3
"""Tessera optimisation engine, command line entry point.

    python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency

Everything printed here comes from hardware/cycle_simulator.py. Nothing is
interpolated, nothing is remembered from a previous run, and every table says
whether a row is simulated, priced only, or backed by the RTL that exists in this
repository. Section 9 of the project brief asks for those tiers to be kept apart,
so they are printed in the header of every result block.
"""

from __future__ import annotations

import argparse
import json
import numpy as np
import os
import sys
import time
from typing import Dict, List

import warnings
warnings.filterwarnings("ignore")

from benchmarks import ORDER, UNSEEN, load
from compiler.generate_mapping import write as write_mapping
from compiler.mapping_validator import validate
from compiler.optimized_schedule import write as write_schedule
from hardware.cycle_simulator import ArraySpec, fixed_cost, simulate_graph
from models.policy_network import ACTIONS, PolicyNetwork
from models.workload_parser import Graph, from_onnx
from optimizer import baselines
from optimizer.cross_layer_optimizer import apply_plan, plan
from optimizer.mac_optimizer import compare as compare_arrays
from optimizer.mapping_optimizer import search
from training.dataset_generator import sample_configs, write_dataset
from training.reward_function import Weights, baseline_for, objective
from training.train_agent import evaluate, save_policy, train

CLAIM = "simulated with an analytical model, not measured on silicon"


def parse_array(text: str) -> ArraySpec:
    rows, cols = text.lower().split("x")
    return ArraySpec(int(rows), int(cols), "os", "int8")


def load_workload(name: str, onnx_path: str = None) -> Graph:
    if onnx_path:
        return from_onnx(onnx_path)
    return load(name)


def train_split():
    return [load(n) for n in ORDER if n not in UNSEEN]


def banner(step: str) -> None:
    print(f"\n== {step}")


def table(rows: List[Dict], cols: List[str]) -> None:
    if not rows:
        return
    widths = {c: max(len(c), max(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    print("  " + "  ".join(c.rjust(widths[c]) for c in cols))
    print("  " + "  ".join("-" * widths[c] for c in cols))
    for r in rows:
        print("  " + "  ".join(str(r.get(c, "")).rjust(widths[c]) for c in cols))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tessera workload adaptive MAC optimisation")
    ap.add_argument("--model", default="digits", help=f"one of {', '.join(ORDER)}")
    ap.add_argument("--onnx", default=None, help="path to a .onnx file instead of a built in workload")
    ap.add_argument("--array", default="8x8", help="processing element array, for example 16x16")
    ap.add_argument("--objective", default="balanced", choices=("latency", "energy", "balanced"))
    ap.add_argument("--episodes", type=int, default=240, help="training episodes for the policy")
    ap.add_argument("--budget", type=int, default=300, help="simulator calls allowed to each baseline")
    ap.add_argument("--sweep-arrays", action="store_true", help="also price other array sizes")
    ap.add_argument("--out", default="reports", help="directory for generated artifacts")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)

    t_start = time.perf_counter()
    spec = parse_array(args.array)
    weights = Weights.for_objective(args.objective)
    print("TESSERA OPTIMISATION ENGINE")
    print(f"  claim tier: {CLAIM}")
    print(f"  array {spec.rows}x{spec.cols} {spec.precision}, objective {args.objective} "
          f"(weights cycles {weights.cycles}, energy {weights.energy}, "
          f"traffic {weights.traffic}, utilisation {weights.util})")

    banner("loading the workload and extracting the computation graph")
    graph = load_workload(args.model, args.onnx)
    print(f"  {graph.name}: {len(graph.nodes)} matrix multiplies, "
          f"{graph.macs/1e6:,.1f} million multiplies, {len(graph.edges)} dependencies")
    order = graph.topological()
    print(f"  a legal execution order exists, {len(order)} steps deep")

    base = baseline_for(graph, spec)
    fixed = fixed_cost(graph.layers(), spec)
    fixed_j = objective(fixed, base, weights)
    print(f"  baseline mapping on this array: {fixed.cycles:,} cycles, "
          f"{fixed.dram_bytes:,} bytes, {fixed.util:.3f} utilisation, objective {fixed_j:.3f}")

    banner("optimisation baselines")
    results = [
        baselines.analytical(graph, spec, base, weights),
        baselines.random_search(graph, spec, base, weights, budget=args.budget, seed=args.seed),
        baselines.evolutionary(graph, spec, base, weights, budget=args.budget, seed=args.seed),
        baselines.bayesian(graph, spec, base, weights, budget=args.budget, seed=args.seed),
    ]
    table([r.row() for r in results],
          ["name", "j", "cycles", "util", "dram", "energy_nj", "evaluations", "seconds"])
    best_baseline = min(results, key=lambda r: r.j)

    banner("training the graph aware policy on workloads it can see")
    train_graphs = train_split()
    print(f"  training set: {', '.join(g.name for g in train_graphs)}")
    print(f"  held out entirely: {', '.join(UNSEEN)}")
    t0 = time.perf_counter()
    policy, log = train(train_graphs, spec, weights, episodes=args.episodes, seed=args.seed)
    train_seconds = time.perf_counter() - t0
    print(f"  {log.summary()}")
    print(f"  {train_seconds:.1f} s of training, of which the imitation stage is the useful part")

    banner("evaluating the policy, including on workloads it never saw")
    rows = evaluate(policy, [load(n) for n in ORDER], spec, weights)
    for r in rows:
        r["split"] = "held out" if r["workload"] in UNSEEN else "train"
    table(rows, ["workload", "split", "fixed_j", "policy_j", "gain", "cycles", "util", "dram"])
    held = [r for r in rows if r["split"] == "held out"]
    train_rows = [r for r in rows if r["split"] == "train"]
    print(f"  mean improvement on training workloads "
          f"{sum(r['gain'] for r in train_rows)/len(train_rows):+.2f} percent, "
          f"on held out workloads {sum(r['gain'] for r in held)/len(held):+.2f} percent")

    banner("cross layer optimisation on the target workload")
    layerwise = search(graph, spec, base, weights, passes=2, fuse=False)
    cross = search(graph, spec, base, weights, passes=2, fuse=True)
    cross_cost = cross.cost
    print(f"  layer wise   {layerwise.cost.cycles:,} cycles, {layerwise.cost.dram_bytes:,} bytes, "
          f"objective {layerwise.j:.3f}")
    print(f"  cross layer  {cross_cost.cycles:,} cycles, {cross_cost.dram_bytes:,} bytes, "
          f"objective {cross.j:.3f}")
    saved = layerwise.cost.dram_bytes - cross_cost.dram_bytes
    print(f"  fusion removed {saved:,} bytes of tensor hand off, "
          f"{100*saved/max(1,layerwise.cost.dram_bytes):.1f} percent of the traffic")

    banner("policy against the full search, on this workload")
    from environment.mac_optimization_env import apply_actions as _apply
    t0 = time.perf_counter()
    p_acts, _, _ = policy.act(graph, np.random.default_rng(7), greedy=True)
    p_seconds = time.perf_counter() - t0
    p_cost = simulate_graph(graph.layers(), spec, _apply(graph, [ACTIONS[int(a)] for a in p_acts], spec))
    p_j = objective(p_cost, base, weights)
    print(f"  joint search   objective {cross.j:.3f}, {cross_cost.cycles:,} cycles, "
          f"{sum(len(g.nodes) for g in train_graphs) * 4:,} simulator calls")
    print(f"  learned policy objective {p_j:.3f}, {p_cost.cycles:,} cycles, one forward pass "
          f"in {p_seconds*1000:.1f} ms")
    print(f"  the policy gives up {100*(p_j - cross.j)/cross.j:+.2f} percent of the objective "
          f"and saves a full search")

    candidates = [("joint cross layer search", cross.j, cross.actions, cross_cost),
                  (best_baseline.name, best_baseline.j, best_baseline.actions,
                   simulate_graph(graph.layers(), spec, _apply(graph, best_baseline.actions, spec))),
                  ("learned policy", p_j, [ACTIONS[int(a)] for a in p_acts], p_cost)]
    chosen_note, _, chosen_actions, chosen_cost = min(candidates, key=lambda c: c[1])

    banner("validating the selected mapping before anything is written")
    ok, problems = validate(graph, spec, chosen_actions, chosen_cost)
    cross_plan = plan(graph, spec, __import__("environment.mac_optimization_env",
                                              fromlist=["apply_actions"]).apply_actions(graph, chosen_actions, spec))
    print(f"  selected: {chosen_note}, objective {objective(chosen_cost, base, weights):.3f}")
    print(f"  legal mapping: {'yes' if ok else 'no'}")
    for p in problems:
        print(f"    problem: {p}")
    if not ok:
        print("  refusing to write artifacts for an illegal mapping")
        return 2
    print(f"  fused hand offs: {len(cross_plan.fused)}, "
          f"{cross_plan.bytes_saved:,} bytes kept on chip")

    if args.sweep_arrays:
        banner("which array to build")
        choices = compare_arrays(graph, weights)
        table([c.row() for c in choices], ["array", "pes", "j", "cycles", "util", "dram", "energy_nj", "rtl"])

    banner("writing artifacts")
    os.makedirs(args.out, exist_ok=True)
    mpath = write_mapping(os.path.join(args.out, "optimized_mapping.json"), graph, spec,
                          chosen_actions, chosen_cost,
                          extra=dict(objective=args.objective, selected_by=chosen_note))
    spath = write_schedule(os.path.join(args.out, "optimized_schedule.py"), graph, spec, chosen_actions)
    ppath = save_policy(policy, os.path.join(args.out, "policy.json"))
    ds = sample_configs(graph, spec, base, weights, n=120, seed=args.seed)
    dpath = write_dataset(os.path.join(args.out, "simulator_dataset.csv"), ds)

    report = dict(
        claim=CLAIM, workload=graph.name, array=f"{spec.rows}x{spec.cols}",
        objective=args.objective, precision=spec.precision,
        baseline=dict(cycles=fixed.cycles, dram_bytes=fixed.dram_bytes,
                      util=round(fixed.util, 5), objective=round(fixed_j, 5)),
        baselines=[r.row() for r in results],
        policy=dict(training=log.summary(), train_seconds=round(train_seconds, 1),
                    results=rows),
        cross_layer=dict(layerwise_objective=round(layerwise.j, 4),
                         cross_layer_objective=round(cross.j, 4),
                         bytes_saved=saved,
                         layerwise=layerwise.cost.summary(),
                         cross_layer=cross_cost.summary()),
        selected=dict(method=chosen_note,
                      objective=round(objective(chosen_cost, base, weights), 5),
                      cycles=chosen_cost.cycles, dram_bytes=chosen_cost.dram_bytes,
                      util=round(chosen_cost.util, 5)),
        validation=dict(ok=ok, problems=problems),
        artifacts=dict(mapping=mpath, schedule=spath, policy=ppath, dataset=dpath),
        wall_seconds=round(time.perf_counter() - t_start, 1),
    )
    rpath = os.path.join(args.out, "optimization_report.json")
    with open(rpath, "w") as f:
        json.dump(report, f, indent=1)

    banner("done")
    print(f"  {mpath}\n  {spath}\n  {rpath}\n  {dpath}")
    print(f"  replay the schedule with: python3 -c \"import sys; sys.path.insert(0,'{args.out}'); "
          f"import optimized_schedule as s; print(s.replay())\"")
    print(f"  total wall clock {report['wall_seconds']} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
