"""Generation 4: the port contract, not the silicon.

Generation 3 halved the multipliers and paid for it with an elastic input buffer per lane,
because the fabric consumes one tap per step while the reference contract delivers one per
cycle. This generation asks the other question: what if the *driver* keeps up with the
fabric instead? Then the buffer has nothing to do, and neither do the write pointer, the
read pointer, the mask, the empty flag, or the klen limit the buffer imposed.

That is an interface change, which is exactly what the reference bench cannot decide -- it
presents a tap every cycle and hard-codes its size. So these candidates are decided by the
bench generated for their own contract (`genesis/emit_bench.py`), their records say which
bench decided them and carry its hash, and the generated bench sweeps `klen` from below N to
above it, which the reference bench has never done.

The comparison that matters is at equal latency: a half rate fabric takes the same 46 cycles
at 8 by 8 whether its taps arrive one per cycle through a buffer or one per two cycles
through a register. Whatever separates them is the buffer.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.schema import ArchSpec, Illegal, gen0
from genesis.mutations import apply as apply_mutation

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "genesis", "generation4.json")

# The parents whose structures the half rate fabric can carry: Gen 0 itself, the cut delay
# chains, and the registered readout. (The element rewrites of generations 1 and 2 change
# the multiplier or the operand path, which share2 refuses by construction.)
PARENTS = ("gen0_mesh8x8", "g2_ladder_gen0_mesh8x8", "g1_outreg_gen0_mesh8x8")


def records():
    out = {}
    if not os.path.isdir(RECORDS):
        return out
    for name in sorted(os.listdir(RECORDS)):
        if name.endswith(".json"):
            rec = json.load(open(os.path.join(RECORDS, name)))
            out[rec["digest"]] = rec
    return out


def spec_of(rec):
    return ArchSpec.from_dict(dict(
        name=rec["candidate"], generation=rec["generation"],
        parents=tuple(rec.get("parents", [])), mutation=rec["mutation"], fabric=rec["arch"]))


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 4")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    have = records()
    by_name = {}
    for rec in have.values():
        by_name.setdefault(rec["candidate"], rec)

    population, blocked = [], set()
    for parent_name in PARENTS:
        rec = by_name.get(parent_name)
        if rec is None:
            print(f"  {parent_name}: not in the catalogue")
            continue
        parent = spec_of(rec)
        try:
            shared = apply_mutation("mult_share2", parent)[0] if \
                parent.fabric.multiplex != "share2" else parent
        except Illegal:
            continue
        try:
            child = apply_mutation("half_rate_port", shared)[0]
        except Illegal as exc:
            print(f"  {parent_name}: {exc}")
            continue
        if child.digest() in blocked:
            continue
        blocked.add(child.digest())
        population.append((shared, child))

    print(f"genesis generation 4  ·  {len(PARENTS)} parents, the port contract  ·  "
          f"{len(population)} candidate(s)")

    for shared, child in population:
        path = os.path.join(RECORDS, child.digest() + ".json")
        if not a.report_only and not os.path.isfile(path):
            rec = lab.evaluate(child, synth=True)
            v, s = rec["verify"], rec.get("synth", {})
            print(f"  {child.name:52s} verify {v['status']:>5s} ({v.get('bench_kind')})"
                  f"  latency {str(v.get('latency_at_spec_n')):>3s}"
                  f" ({v.get('latency_check')})  cells {str(s.get('cells')):>7s}"
                  f"  {child.digest()}")

    rows = []
    for shared, child in population:
        rec = json.load(open(os.path.join(RECORDS, child.digest() + ".json")))
        rows.append(dict(record=rec, objective=lab.objective(rec),
                         parent=child.parents[0] if child.parents else shared.name,
                         mutation="half_rate_port",
                         same_latency_as=shared.name, same_latency_digest=shared.digest()))

    base = next((r for r in have.values()
                 if r["candidate"] == "gen0_mesh8x8" and lab.objective(r)), None)
    verdict = {}
    if base:
        b = lab.objective(base)
        eight = [r for r in rows if r["objective"]
                 and (r["record"]["arch"]["rows"], r["record"]["arch"]["cols"]) == (8, 8)]
        g3 = by_name.get("g3_share2_gen0_mesh8x8")
        verdict = {
            "baseline": {"candidate": "gen0_mesh8x8", "digest": base["digest"], **b},
            "smaller_and_faster": [r["record"]["candidate"] for r in eight
                                   if r["objective"]["cells"] < b["cells"]
                                   and r["objective"]["latency_cycles"] < b["latency_cycles"]],
            "smaller": [r["record"]["candidate"] for r in eight
                        if r["objective"]["cells"] < b["cells"]],
            "smaller_area": [r["record"]["candidate"] for r in eight
                             if r["objective"]["area_um2"] < b["area_um2"]],
        }
        if g3:
            g = lab.objective(g3)
            best = min((r for r in eight), key=lambda r: r["objective"]["cells"])
            verdict["versus_generation3"] = {
                "candidate": "g3_share2_gen0_mesh8x8",
                "cells": g["cells"], "latency_cycles": g["latency_cycles"],
                "compared": best["record"]["candidate"],
                "cells_delta": best["objective"]["cells"] - g["cells"],
                "area_delta_um2": best["objective"]["area_um2"] - g["area_um2"],
                "same_latency": best["objective"]["latency_cycles"] == g["latency_cycles"],
            }
        print(f"\n  8x8 baseline {b['cells']:.0f} cells, {b['latency_cycles']:.0f} cycles, "
              f"{b['area_um2']:.0f} um2")
        for r in sorted(eight, key=lambda r: r["objective"]["cells"]):
            o = r["objective"]
            print(f"  {r['record']['candidate']:52s} {o['cells']:8.0f} cells "
                  f"({(o['cells'] - b['cells']) / b['cells'] * 100:+6.1f} %)"
                  f"  {o['latency_cycles']:4.0f} cyc"
                  f"  {o['area_um2']:9.0f} um2 "
                  f"({(o['area_um2'] - b['area_um2']) / b['area_um2'] * 100:+5.1f} %)"
                  f"  bench {r['record']['verify'].get('bench_kind')}")
        print(f"  smaller and faster: {verdict['smaller_and_faster'] or 'none'}")
        if "versus_generation3" in verdict:
            v = verdict["versus_generation3"]
            print(f"  {v['compared']} against g3_share2_gen0_mesh8x8 at "
                  f"{v['cells']:.0f} cells / {v['latency_cycles']:.0f} cycles: "
                  f"{v['cells_delta']:+.0f} cells, {v['area_delta_um2']:+.0f} um2")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=4, parents=list(PARENTS), rows=rows, verdict=verdict),
                  fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
