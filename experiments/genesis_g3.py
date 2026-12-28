"""Generation 3: one multiplier per pair of columns.

This is the rewrite the plan said would decide gate 1, and it is the only one in the set
that can move the cell count by thousands rather than tens, because the multiplier is the
largest structure in the array.

It is also the one that cannot be done by moving a register. Halving the multipliers means
the fabric works at half rate, and a half rate fabric cannot drink the port contract: the
bench presents one tap per cycle and this array consumes one every two. So the candidate
carries three structures it would not otherwise need, all of them in the emitted RTL and
therefore all of them in the mapped cost:

    the elastic input buffer   N slots per lane, with an empty flag, and one step of
                               latency because a tap has to be written before it is read
    the per-element window     each element accumulates only during the steps its own tile
                               element streams; a single global window adds the drain tail
                               a second time, which is what the bench reported first
    the phase mux              one multiplier, two elements, the operand mux deciding which
                               element owns the cycle

The report is built from the records, so it can be rebuilt without measuring (`--report-only`)
and cannot drift from the catalogue.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.schema import ArchSpec, Illegal, gen0
from genesis.mutations import MUTATIONS, apply as apply_mutation

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "genesis", "generation3.json")

PARENTS = ("gen0_mesh8x8", "g2_bcasta_gen0_mesh8x8", "g2_bcasta_g1_bcastb_gen0_mesh8x8",
           "g1_outreg_gen0_mesh8x8")
REWRITES = ("mult_share2", "out_register")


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
    ap = argparse.ArgumentParser(description="evaluate generation 3")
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
        for rewrite in REWRITES:
            try:
                child = apply_mutation(rewrite, parent)[0]
            except Illegal:
                continue
            if child.digest() in blocked:
                continue
            blocked.add(child.digest())
            population.append((parent, rewrite, child))
    # the sharing rewrite, then the readout rewrite on top of it: two structures that are
    # independent in the representation, so the composition has to be measured, not assumed
    for parent, rewrite, child in list(population):
        if rewrite != "mult_share2":
            continue
        try:
            composed = apply_mutation("out_register", child)[0]
        except Illegal:
            continue
        if composed.digest() not in blocked:
            blocked.add(composed.digest())
            population.append((child, "out_register", composed))

    print(f"genesis generation 3  ·  {len(PARENTS)} parents, multiplier sharing  ·  "
          f"{len(population)} candidate(s)")

    measured = 0
    for parent, rewrite, child in population:
        path = os.path.join(RECORDS, child.digest() + ".json")
        if not a.report_only and not os.path.isfile(path):
            rec = lab.evaluate(child, synth=True)
            v, s = rec["verify"], rec.get("synth", {})
            measured += 1
            print(f"  {child.name:38s} verify {v['status']:>5s}"
                  f"  latency {str(v.get('latency_at_spec_n')):>3s}"
                  f" ({v.get('latency_check')})  cells {str(s.get('cells')):>7s}"
                  f"  {child.digest()}")

    rows = []
    for parent, rewrite, child in population:
        path = os.path.join(RECORDS, child.digest() + ".json")
        rec = json.load(open(path))
        rows.append(dict(record=rec, objective=lab.objective(rec),
                         parent=parent.name, mutation=rewrite))
        by_name.setdefault(rec["candidate"], rec)

    base = next((r for r in have.values()
                 if r["candidate"] == "gen0_mesh8x8" and lab.objective(r)), None)
    baseline = lab.objective(base) if base else None
    eight = sorted([r for r in rows if r["objective"]
                    and (r["record"]["arch"]["rows"], r["record"]["arch"]["cols"]) == (8, 8)],
                   key=lambda r: r["objective"]["cells"])
    verdict = {}
    if baseline:
        verdict = {
            "baseline": {"candidate": "gen0_mesh8x8", "digest": base["digest"], **baseline},
            "smaller_and_faster": [r["record"]["candidate"] for r in eight
                                   if r["objective"]["cells"] < baseline["cells"]
                                   and r["objective"]["latency_cycles"]
                                   < baseline["latency_cycles"]],
            "smaller": [r["record"]["candidate"] for r in eight
                        if r["objective"]["cells"] < baseline["cells"]],
            "slower": [r["record"]["candidate"] for r in eight
                       if r["objective"]["latency_cycles"] > baseline["latency_cycles"]],
        }
        print(f"\n  8x8 baseline {baseline['cells']:.0f} cells, "
              f"{baseline['latency_cycles']:.0f} cycles, {baseline['area_um2']:.0f} um2")
        for r in eight:
            o = r["objective"]
            print(f"  {r['record']['candidate']:38s} {o['cells']:8.0f} cells "
                  f"({(o['cells'] - baseline['cells']) / baseline['cells'] * 100:+6.1f} %)"
                  f"  {o['latency_cycles']:5.0f} cycles"
                  f" ({o['latency_cycles'] / baseline['latency_cycles']:4.2f} x)"
                  f"  {o['area_um2']:9.0f} um2 "
                  f"({(o['area_um2'] - baseline['area_um2']) / baseline['area_um2'] * 100:+5.1f} %)")
        print(f"  smaller and faster: {verdict['smaller_and_faster'] or 'none'}")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=3, parents=list(PARENTS), rows=rows, verdict=verdict),
                  fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}  ({measured} newly measured)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
