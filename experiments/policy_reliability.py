"""Phase 5: why the held out transformer result fell over, and what fixes it.

The summary that went into the last round of documents was "transformer_block is
infeasible on four seeds out of five". This experiment finds out what that
actually means, because there are two very different failures hiding behind one
label and they need different fixes:

  the baseline is unbuildable   today's fixed mapping cannot hold a reduction of
                                3,072 on a 32 KB scratchpad, so there is nothing
                                to compare against. No amount of policy work fixes
                                this; the reference has to change.

  the policy picks an illegal   the action space contains schedules the hardware
  schedule                      cannot run, and the policy has no idea which ones
                                they are. This is what masking, validation and a
                                fallback are for.

The experiment separates them, then measures three runtimes on the same policies:

  policy_only       the shipped behaviour: sample from the policy, run whatever
                    comes out
  masked            illegal actions removed from the distribution before sampling
  masked_validator  masked, plus a re-check of the finished mapping against the
                    compiler validator and a coordinate descent fallback

Five seeds, four scratchpad sizes, all four workloads, held out included. Sizes
run down to 2 KB on purpose: at 32 KB almost every action is legal, so masking has
nothing to do and the experiment would prove nothing. The constraint only bites
when the buffer is tight, which is exactly the regime a real design is in.

Everything here is analytical. No RTL was harmed in the making of these numbers.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Dict, List, Sequence

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from benchmarks import ORDER, UNSEEN, load                       # noqa: E402
from hardware.cycle_simulator import ArraySpec, fixed_cost, simulate_graph  # noqa: E402
from models.policy_network import ACTIONS                        # noqa: E402
from optimizer.safe_policy import (MODES, SafePolicy, legal_mask,  # noqa: E402
                                   legal_coordinate_descent, summarise, unbuildable)
from training.reward_function import Weights, baseline_for, objective  # noqa: E402
from training.train_agent import reference_j, train               # noqa: E402
from environment.mac_optimization_env import apply_actions        # noqa: E402

SEEDS = (1, 2, 3, 4, 5)
SIZES_KB = (32, 8, 4, 2)
EPISODES = 40
TRAIN = [n for n in ORDER if n not in UNSEEN]
INFEASIBLE = 1e5


def buildable(graphs: Dict[str, object], spec: ArraySpec) -> List[str]:
    """Workloads every layer of which can be mapped at this scratchpad size."""
    return [n for n in ORDER if not unbuildable(graphs[n], spec)]


def one_seed(seed: int, spec: ArraySpec, weights: Weights,
             graphs: Dict[str, object]) -> List[Dict[str, object]]:
    ok = buildable(graphs, spec)
    train_graphs = [graphs[n] for n in TRAIN if n in ok]
    policy, _log = train(train_graphs, spec, weights, episodes=EPISODES, seed=seed)
    rows = []
    for name in ok:
        g = graphs[name]
        base = baseline_for(g, spec)
        fixed = fixed_cost(g.layers(), spec)
        ref = reference_j(g, spec, weights)
        for mode in MODES:
            guard = SafePolicy(policy, spec, weights, mode=mode)
            acts, cost, j, info = guard.act(g, np.random.default_rng(seed), greedy=True)
            rows.append(dict(
                seed=seed, workload=name, mode=mode,
                held_out=name in UNSEEN,
                feasible=bool(cost.feasible),
                j=round(float(j), 4),
                cycles=int(cost.cycles),
                util=round(float(cost.util), 4),
                baselines_feasible=bool(fixed.feasible),
                reference_kind=ref["kind"],
                reference_j=round(float(ref["value"]), 4),
                # only meaningful when the reference is a real, buildable mapping
                gain_vs_reference=round(100 * (1 - float(j) / max(ref["value"], 1e-9)), 2)
                if cost.feasible and ref["value"] < INFEASIBLE else None,
                fallback=bool(info.get("fallback")),
                legal_actions=int(sum(info.get("legal_actions_per_node", []))),
                total_actions=int(np.prod(legal_mask(g, spec).shape)),
            ))
    return rows


def main() -> int:
    weights = Weights.for_objective("latency")
    graphs = {n: load(n) for n in ORDER}

    print("phase 5: feasibility, masking and safe fallback")
    print(f"  {len(SEEDS)} seeds, {len(SIZES_KB)} scratchpad sizes, "
          f"{len(ORDER)} workloads ({len(UNSEEN)} held out)\n")

    # ---------------------------------------------------------------- baselines
    print("  is today's fixed mapping even buildable?")
    for kb in SIZES_KB:
        spec = ArraySpec(8, 8, local_bytes=kb * 1024)
        bad = [n for n in ORDER if not fixed_cost(graphs[n].layers(), spec).feasible]
        print(f"    {kb:2d} KB: {len(bad)} of {len(ORDER)} workloads have no legal "
              f"fixed mapping" + (f" ({', '.join(bad)})" if bad else ""))

    all_rows: List[Dict[str, object]] = []
    excluded: Dict[str, List[str]] = {}
    for kb in SIZES_KB:
        spec = ArraySpec(8, 8, local_bytes=kb * 1024)
        ok = buildable(graphs, spec)
        gone = [n for n in ORDER if n not in ok]
        if gone:
            excluded[str(kb)] = gone
            detail = {n: unbuildable(graphs[n], spec) for n in gone}
            print(f"  {kb:2d} KB: {len(gone)} workload(s) cannot be built at all "
                  f"and are excluded: {detail}")
        for seed in SEEDS:
            rows = one_seed(seed, spec, weights, graphs)
            for r in rows:
                r["size_kb"] = kb
            all_rows.extend(rows)
            feas = {m: sum(1 for r in rows if r["mode"] == m and r["feasible"])
                    for m in MODES}
            nw = len({r["workload"] for r in rows})
            print(f"  {kb:2d} KB seed {seed}: feasible {feas['policy_only']}/"
                  f"{feas['masked']}/{feas['masked_validator']} of {nw} "
                  f"(policy only / masked / masked+validator)")

    # ------------------------------------------------------------------ summary
    print("\n  feasibility rate by runtime, all seeds, all workloads")
    print("  size   policy only   masked   masked + validator")
    summary = {}
    for kb in SIZES_KB:
        line = {}
        for mode in MODES:
            rows = [r for r in all_rows if r["size_kb"] == kb and r["mode"] == mode]
            line[mode] = summarise(rows)
        summary[str(kb)] = line
        print(f"  {kb:2d} KB  {100*line['policy_only']['feasibility_rate']:10.1f}%  "
              f"{100*line['masked']['feasibility_rate']:7.1f}%  "
              f"{100*line['masked_validator']['feasibility_rate']:17.1f}%")

    # held out only, at the size where the constraint bites
    print("\n  held out workloads only, 2 KB scratchpad")
    print("  runtime              feasible  cycles   objective  gain vs tiling")
    for mode in MODES:
        rows = [r for r in all_rows
                if r["size_kb"] == 2 and r["mode"] == mode and r["held_out"]]
        s = summarise(rows)
        gains = [r["gain_vs_reference"] for r in rows if r["gain_vs_reference"] is not None]
        cyc = statistics.mean([r["cycles"] for r in rows]) if rows else 0
        gtxt = f"{statistics.mean(gains):+.2f}%" if gains else "n/a"
        print(f"  {mode:20s} {s['feasible']:3d}/{s['runs']:3d}  {cyc:7,.0f}  "
              f"{statistics.mean([r['j'] for r in rows]):9.3f}  {gtxt}")

    # ------------------------------------------------------------------ verdict
    po_32 = summary["32"]["policy_only"]["feasibility_rate"]
    po_2 = summary["2"]["policy_only"]["feasibility_rate"]
    mk_2 = summary["2"]["masked"]["feasibility_rate"]
    mv_2 = summary["2"]["masked_validator"]["feasibility_rate"]
    fallbacks = sum(1 for r in all_rows
                    if r["mode"] == "masked_validator" and r["fallback"])
    print(f"\n  unmasked policy feasibility: {100*po_32:.1f}% at 32 KB, "
          f"{100*po_2:.1f}% at 2 KB")
    print(f"  masked: {100*mk_2:.1f}%, masked plus validator: {100*mv_2:.1f}% at 2 KB")
    print(f"  validator fallbacks actually taken: {fallbacks} of "
          f"{sum(1 for r in all_rows if r['mode'] == 'masked_validator')} runs")

    blob = dict(
        claim="analytical",
        note=("action selection and feasibility only. No RTL, no synthesis, no "
              "timing. Objective is the latency weighted score the optimiser uses, "
              "relative to each workload's own baseline reference"),
        seeds=list(SEEDS), sizes_kb=list(SIZES_KB), episodes=EPISODES,
        summary=summary,
        modes={m: summarise([r for r in all_rows if r["mode"] == m]) for m in MODES},
        held_out_2kb={m: summarise([r for r in all_rows if r["size_kb"] == 2
                                    and r["mode"] == m and r["held_out"]])
                      for m in MODES},
        fallbacks_taken=fallbacks,
        excluded=excluded,
        rows=all_rows,
    )
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(blob, open(os.path.join(ROOT, "reports", "policy_reliability.json"), "w"),
              indent=1)
    print("  wrote reports/policy_reliability.json")
    ok = mv_2 >= mk_2 >= po_2 and mv_2 == 1.0
    print(f"  {'GUARDED RUNTIME IS FEASIBLE EVERYWHERE' if ok else 'GUARD DID NOT HOLD'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
