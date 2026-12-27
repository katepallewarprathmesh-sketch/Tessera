"""Generation 1: the first automatic generation, from description to measurement.

What this run is, exactly:

  Gen 0 is the hand written mesh, transcribed into the representation. It is emitted
  from the same code path as everything else and passes the same bench, which is the
  only thing that makes the baseline comparable.

  Gen 1 candidates are structural rewrites of that description, each verified by the
  unmodified Generation 0 self-checking bench and then mapped onto the standard cell
  library. No model sits between a candidate and its numbers: latency comes from a
  simulation, cells and area come from mapping, and a candidate that fails the bench
  is never given a cost.

  The negative result is kept. One mutation (circular-buffer delay lines) fails the
  bench, and it appears in the report with its mismatch count and no synthesis
  result, because a generation that only reports its winners is not evidence.

Selection is Pareto on (latency, cells). Generation 1 is not expected to win on
latency -- every rewrite offered here is behaviour preserving, so the taps still
stream one per cycle. What it tests is whether structure can buy cells at fixed
cycles, and whether the pipeline around the search is honest enough to be trusted
with the harder mutations later.
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from genesis import lab
from genesis.mutations import MUTATIONS, DEFERRED, apply as apply_mutation
from genesis.mutations import bcast_b, out_register
from genesis.schema import gen0, describe, Illegal


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 1")
    ap.add_argument("--no-synth", action="store_true", help="simulate only (fast)")
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "genesis", "generation1.json"))
    a = ap.parse_args(argv)

    tools = lab.toolchain()
    print(f"genesis generation 1  ·  simulator {tools['simulator']}  ·  "
          f"synthesis {tools['synthesis']}  ·  library {os.path.basename(lab.liberty() or 'none')}")

    base = gen0()
    candidates = [base]
    for name in sorted(MUTATIONS):
        try:
            candidates.extend(apply_mutation(name, base))
        except Illegal as e:
            print(f"  {name}: not applicable to gen 0 ({e})")
    # one composed candidate: the two rewrites together, as a crossover of the two children
    try:
        composed = bcast_b(out_register(base))
        composed = composed.replace("g1_bcastb_outreg_" + base.name,
                                    "crossover of the output register and the B broadcast",
                                    )
        candidates.append(composed)
    except Illegal as e:
        print(f"  crossover not applicable ({e})")

    seen, rows = set(), []
    for spec in candidates:
        if spec.digest() in seen:
            continue
        seen.add(spec.digest())
        rec = lab.evaluate(spec, synth=not a.no_synth)
        obj = lab.objective(rec)
        rows.append(dict(record=rec, objective=obj))
        v = rec["verify"]
        s = rec.get("synth", {})
        print(f"  {spec.name:28s} gen{spec.generation}  verify {v['status']:>10s}"
              f"  cells {str(s.get('cells')):>7s}  latency "
              f"{str(v.get('latency_at_spec_n')):>3s}  {spec.digest()}")

    # the mutation that fails, recorded so the failure is part of the generation
    from genesis.mutations import skew_to_fifo
    try:
        bad = skew_to_fifo(base)
        rec = lab.evaluate(bad, synth=True)
        rows.append(dict(record=rec, objective=None))
        print(f"  {bad.name:28s} gen{bad.generation}  verify {rec['verify']['status']:>10s}"
              f"  mismatches {rec['verify'].get('mismatches')}  {bad.digest()}")
    except Illegal as e:
        print(f"  skew_to_fifo not applicable ({e})")

    # Control: the hand written RTL put through exactly the same mapper. Without this the
    # generated baseline could differ from the original by a mapping accident and the whole
    # comparison would be against the wrong number.
    control = lab.synthesise_control() if not a.no_synth else {"status": "skipped"}
    print(f"  {'hand written RTL (control)':28s}      "
          f"cells {str(control.get('cells')):>7s}  {control.get('status')}")

    front = lab.pareto([r["record"] for r in rows])
    keys = ("candidate", "gen", "mutation", "digest", "verify", "cells", "area_um2",
            "latency_cycles")
    table = []
    for r in rows:
        rec = r["record"]
        table.append({
            "candidate": rec["candidate"],
            "gen": rec["generation"],
            "mutation": rec["mutation"],
            "digest": rec["digest"],
            "arch": rec["arch"],
            "verify": rec["verify"],
            "synth": rec.get("synth", {}),
            "objective": r["objective"],
            "pareto": rec["candidate"] in front,
        })

    blob = {
        "generation": 1,
        "baseline": base.name,
        "toolchain": lab.toolchain(),
        "library": lab.liberty(),
        "period_ps": 5000,
        "caveat": "latency is simulated on a 4 by 4 array (the Generation 0 bench); cells "
                  "and area are measured on the size the candidate claims, 8 by 8",
        "mutations_offered": sorted(MUTATIONS),
        "mutations_deferred": DEFERRED,
        "control_hand_written": control,
        "pareto_front": front,
        "candidates": table,
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as fh:
        json.dump(blob, fh, indent=1, sort_keys=True)

    print(f"\n  pareto front on (latency, cells): {', '.join(front) if front else 'empty'}")
    ok = [r for r in table if r["objective"]]
    if ok and len(ok) > 1:
        best = min(ok, key=lambda r: (r["objective"]["cells"], r["objective"]["latency_cycles"]))
        b0 = next(r for r in ok if r["candidate"] == base.name)
        d = 100.0 * (best["objective"]["cells"] - b0["objective"]["cells"]) / b0["objective"]["cells"]
        print(f"  smallest design: {best['candidate']} "
              f"{best['objective']['cells']:.0f} cells vs {b0['objective']['cells']:.0f} "
              f"for the baseline ({d:+.1f} %), at "
              f"{best['objective']['latency_cycles']:.0f} cycles either way")
    print(f"  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
