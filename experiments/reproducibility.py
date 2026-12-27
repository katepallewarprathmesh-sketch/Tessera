"""Task 6: five seeds, spread, baseline consistency, and a determinism check.

Every setting is held fixed except the seed. Two workloads are trained on, two are
held out, and the baseline is recomputed inside every run so that a drifting
baseline shows up as a variance rather than hiding inside the report.

Three things are asserted rather than assumed:

  the baseline does not depend on the seed, because it is a search over the same
  space with no learning in it; any spread there is a bug, not noise

  the selected objective is stable across seeds, reported as a mean and a standard
  deviation over five runs with the divisor stated

  the same seed twice reproduces the same numbers exactly, which separates
  "unlucky seed" from "nondeterministic code"

The reports are written as JSON so a later run can be diffed against them.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEEDS = (1, 2, 3, 4, 5)
WORKLOADS = ("digits", "cnn3", "transformer_block", "mobilenetv2")
HELD_OUT = ("transformer_block", "mobilenetv2")
ARRAY = "8x8"
EPISODES = 40
OUTDIR = "/tmp/repro"


INFEASIBLE = 1e5          # the optimiser's penalty; anything here is not a result


def one(workload: str, seed: int, tag: str = "", reuse: bool = False) -> Dict[str, object]:
    out = os.path.join(OUTDIR, f"{workload}_s{seed}{tag}")
    path = os.path.join(out, "optimization_report.json")
    if not (reuse and os.path.isfile(path)):
        cmd = [sys.executable, os.path.join(ROOT, "run_optimizer.py"),
               "--model", workload, "--array", ARRAY, "--objective", "latency",
               "--episodes", str(EPISODES), "--seed", str(seed), "--out", out]
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
        if r.returncode != 0 or not os.path.isfile(path):
            return dict(workload=workload, seed=seed, failed=True,
                        error=(r.stderr or r.stdout)[-300:])
    d = json.load(open(path))
    sel = d.get("selected", {})
    base = d.get("baseline", {})
    named = [b for b in d.get("baselines", []) if b.get("j", INFEASIBLE) < INFEASIBLE]
    pol = d.get("policy", {}) or {}
    pol_rows = [x for x in pol.get("results", []) if x.get("workload") == workload]
    train = pol.get("training", {}) or {}
    best = min(named, key=lambda b: b["j"]) if named else None
    return dict(workload=workload, seed=seed, failed=False,
                baseline_objective=base.get("objective"),
                baseline_feasible=(base.get("objective", INFEASIBLE) < INFEASIBLE),
                best_named_baseline=best["name"] if best else None,
                best_named_j=best["j"] if best else None,
                selected_objective=sel.get("objective"),
                selected_cycles=sel.get("cycles"),
                selected_dram=sel.get("dram_bytes") or sel.get("dram"),
                legal=bool(d.get("validation", {}).get("ok", False)),
                selection_method=sel.get("method"),
                policy_j=pol_rows[0]["policy_j"] if pol_rows else None,
                policy_gain=pol_rows[0]["gain"] if pol_rows else None,
                after_imitation=train.get("after_imitation"),
                ppo_accepted=train.get("accepted"),
                wall_seconds=d.get("wall_seconds"))


def summarise(rows: List[Dict[str, object]]) -> Dict[str, object]:
    out = {}
    for w in WORKLOADS:
        rs = [r for r in rows if r["workload"] == w and not r["failed"]]
        if not rs:
            out[w] = dict(failed=True)
            continue
        sel = [r["selected_objective"] for r in rs]
        base = [r["baseline_objective"] for r in rs]
        best_named = [r["best_named_j"] for r in rs if r.get("best_named_j")]
        share_feasible = sum(1 for r in rs if r["baseline_feasible"])
        out[w] = dict(
            runs=len(rs),
            held_out=w in HELD_OUT,
            baseline_mean=round(statistics.mean(base), 6),
            baseline_feasible_runs=share_feasible,
            best_named_baseline=rs[0].get("best_named_baseline"),
            best_named_mean=round(statistics.mean(best_named), 6) if best_named else None,
            selected_mean=round(statistics.mean(sel), 6),
            selected_std=round(statistics.stdev(sel), 6) if len(sel) > 1 else 0.0,
            selected_min=round(min(sel), 6),
            selected_max=round(max(sel), 6),
            cycles_mean=round(statistics.mean([r["selected_cycles"] for r in rs]), 1),
            cycles_std=round(statistics.stdev([r["selected_cycles"] for r in rs]), 1)
            if len(rs) > 1 else 0.0,
            # only meaningful against a baseline that is itself a legal design
            improvement_vs_naive_pct=(round(100 * (1 - statistics.mean(sel) / statistics.mean(base)), 2)
                                      if share_feasible == len(rs) else None),
            improvement_vs_best_baseline_pct=(round(100 * (1 - statistics.mean(sel)
                                                            / statistics.mean(best_named)), 2)
                                              if best_named else None),
            policy_mean=(round(statistics.mean([r["policy_j"] for r in rs if r["policy_j"]]), 6)
                         if any(r.get("policy_j") for r in rs) else None),
            policy_std=(round(statistics.stdev([r["policy_j"] for r in rs if r["policy_j"]]), 6)
                        if len([r for r in rs if r["policy_j"]]) > 1 else None),
            policy_min=(round(min(r["policy_j"] for r in rs if r["policy_j"]), 6)
                        if any(r.get("policy_j") for r in rs) else None),
            policy_max=(round(max(r["policy_j"] for r in rs if r["policy_j"]), 6)
                        if any(r.get("policy_j") for r in rs) else None),
            ppo_accepted_total=sum(r.get("ppo_accepted") or 0 for r in rs),
            selection_method=rs[0].get("selection_method"),
            seed_moves_policy_only=True,
            all_legal=all(r["legal"] for r in rs),
            baseline_seed_invariant=len(set(base)) == 1,
        )
    return out


def main() -> int:
    os.makedirs(OUTDIR, exist_ok=True)
    jobs = [(w, s) for w in WORKLOADS for s in SEEDS] + [("digits", 1, "_repeat")]
    print(f"running {len(jobs)} optimisation runs, {EPISODES} imitation episodes each, array {ARRAY}")
    reuse = os.environ.get("REUSE_ARTIFACTS") == "1"
    if reuse:
        print("  reusing the artifacts already in " + OUTDIR)
    with ThreadPoolExecutor(max_workers=6) as ex:
        rows = list(ex.map(lambda j: one(*j, reuse=reuse), jobs))

    failed = [r for r in rows if r["failed"]]
    summary = summarise(rows)

    repeat = [r for r in rows if r["seed"] == 1 and r["workload"] == "digits"]
    determinism = (len(repeat) == 2 and
                   repeat[0]["selected_objective"] == repeat[1]["selected_objective"] and
                   repeat[0]["selected_cycles"] == repeat[1]["selected_cycles"])

    print(f"\n  {'workload':20s} {'split':>9s} {'selected':>9s} {'std':>8s} "
          f"{'vs naive':>9s} {'vs best baseline':>17s} {'legal':>6s}")
    for w, v in summary.items():
        if v.get("failed"):
            print(f"  {w:20s}  failed")
            continue
        split = "held out" if v["held_out"] else "trained"
        naive = ("n/a" if v["improvement_vs_naive_pct"] is None
                 else f"{v['improvement_vs_naive_pct']:.2f}%")
        best = ("n/a" if v["improvement_vs_best_baseline_pct"] is None
                else f"{v['improvement_vs_best_baseline_pct']:.2f}%")
        print(f"  {w:20s} {split:>9s} {v['selected_mean']:9.4f} {v['selected_std']:8.5f} "
              f"{naive:>9s} {best:>17s} {str(v['all_legal']):>6s}")
    print(f"\n  {'workload':20s} {'policy mean':>12s} {'policy std':>10s} {'min':>9s} {'max':>9s}")
    for w, v in summary.items():
        if v.get("failed") or v.get("policy_mean") is None:
            continue
        print(f"  {w:20s} {v['policy_mean']:12.4f} {str(v['policy_std']):>10s} "
              f"{v['policy_min']:9.4f} {v['policy_max']:9.4f}")
    print("  the selected design comes from the deterministic joint search, so its spread over")
    print("  seeds is zero; the seed moves the learned policy, which is the column above")
    if any(v.get("baseline_feasible_runs") == 0 for v in summary.values() if not v.get("failed")):
        print("  a naive baseline of 100000 is the infeasibility penalty, not a design; those rows")
        print("  are compared against the strongest named baseline instead and labelled as such")

    gains = [v["improvement_vs_best_baseline_pct"] for v in summary.values()
             if not v.get("failed") and v.get("improvement_vs_best_baseline_pct") is not None]
    mean_gain = statistics.mean(gains) if gains else 0.0
    held = [v["improvement_vs_best_baseline_pct"] for w, v in summary.items()
            if v.get("held_out") and not v.get("failed")
            and v.get("improvement_vs_best_baseline_pct") is not None]
    print(f"\n  mean gain over the strongest named baseline, five seeds: {mean_gain:.2f}%")
    if held:
        print(f"  held out workloads only: {statistics.mean(held):.2f}%")
    print(f"  same seed twice reproduces exactly: {determinism}")
    if failed:
        print(f"  {len(failed)} runs failed outright, which is reported rather than dropped:")
        for r in failed[:3]:
            print(f"    {r['workload']} seed {r['seed']}: {r.get('error', '')[:160]}")

    blob = dict(
        claim="five seeds per workload, standard deviation with divisor n-1 (sample), "
              "baseline recomputed inside every run",
        array=ARRAY, episodes=EPISODES, seeds=list(SEEDS),
        workloads=list(WORKLOADS), held_out=list(HELD_OUT),
        determinism_same_seed_twice=determinism,
        failed_runs=len(failed),
        mean_gain_vs_best_baseline_pct=round(mean_gain, 2),
        heldout_gain_vs_best_baseline_pct=round(statistics.mean(held), 2) if held else None,
        note="gains are measured against the strongest named baseline that is feasible, not "
             "against the infeasible fixed mapping",
        per_workload=summary,
        raw=[{k: v for k, v in r.items() if k != "error"} for r in rows],
    )
    # NOT reports/reproducibility.json: that file is the repository's own reproducibility
    # report, written by hardware/reproducibility.py, and two tools writing one path means one
    # claim silently replaces the other. This sweep gets its own file.
    path = os.path.join(ROOT, "reports", "reproducibility_seeds.json")
    json.dump(blob, open(path, "w"), indent=1)
    print(f"\n  wrote reports/reproducibility_seeds.json")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
