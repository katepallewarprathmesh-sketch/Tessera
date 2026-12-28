"""Generation 2: structural moves the representation did not have before.

Generation 1 offered two rewrites, both of which move a register from one side of a
wire to the other. Generation 2 adds three that change the shape of the machine:

    bcast_a      hoist the activation hop out of the element, the mirror of the weight
                 hop Generation 1 already hoisted
    pipe_pe      register the product inside the element, which shortens the path that
                 decides the clock and costs a cycle
    skew_ladder  cut each lane's delay chain to the depth that lane is read at

Every one of them is applied to every parent that can take it, so a rewrite that helps
alone but hurts on top of another is visible as such. All of them keep the port contract,
so the unmodified Generation 0 bench decides them, and each carries its own latency
contract, checked by counting cycles in a second simulation.

The report this writes is a measurement, not a prediction: nothing here is estimated,
and a candidate that fails is written down with the number of mismatches.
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
OUT = os.path.join(ROOT, "reports", "genesis", "generation2.json")

# The rewrites this generation offered. It is pinned rather than read from MUTATIONS: the
# report is a record of a run, and a later generation that adds a rewrite must not silently
# enlarge it (the population would grow rows nobody measured and the report would stop
# rebuilding). Generation 3's rewrite is measured by experiments/genesis_g3.py.
MUTATIONS_G2 = ("bcast_a", "bcast_b", "out_register", "pipe_pe", "skew_ladder")


def spec_of(rec):
    return ArchSpec.from_dict(dict(
        name=rec["candidate"], generation=rec["generation"],
        parents=tuple(rec.get("parents", [])), mutation=rec["mutation"], fabric=rec["arch"]))


def known(synth=True):
    """What has already been measured, and what is already fully measured.

    A candidate whose record is simulation-only is not "seen" for a run that maps designs:
    otherwise a quick pass over the population would stop the expensive one from ever
    filling in the cell counts.
    """
    if not os.path.isdir(RECORDS):
        return {}, set()
    out, seen = {}, set()
    for name in sorted(os.listdir(RECORDS)):
        if not name.endswith(".json"):
            continue
        rec = json.load(open(os.path.join(RECORDS, name)))
        complete = (rec.get("synth") or {}).get("status") == "ok"
        if complete or not synth:
            seen.add(rec["digest"])
        try:
            out[rec["digest"]] = spec_of(rec)
        except Illegal:
            continue
    return out, seen


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 2")
    ap.add_argument("--no-synth", action="store_true", help="simulate only (fast)")
    ap.add_argument("--max-gen", type=int, default=1,
                    help="only mutate candidates at or below this generation")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--report-only", action="store_true",
                    help="rebuild the report from the catalogue without measuring")
    a = ap.parse_args(argv)

    have, seen = known(synth=not a.no_synth)
    # only a candidate that passes the bench is worth mutating: mutating a broken design
    # produces more broken designs, which is a fact about the mutation, not the parent
    def passes(dig):
        rec = json.load(open(os.path.join(RECORDS, dig + ".json")))
        return (rec.get("verify") or {}).get("status") == "pass"

    # A rewrite labels its child with the generation that introduced the rewrite, not with
    # parent.generation + 1, so a generation 3 parent can produce a child that calls itself
    # generation 2. The population is therefore filtered by lineage as well as by number.
    later = tuple(f"g{g}_" for g in range(a.max_gen + 2, 10))
    parents = [s for s in have.values() if s.generation <= a.max_gen
               and not s.name.startswith(later) and passes(s.digest())]
    parents.sort(key=lambda s: (s.generation, s.name))

    children, blocked = [], set()
    for parent in parents:
        for name in MUTATIONS_G2:
            try:
                child = apply_mutation(name, parent)[0]
            except Illegal:
                continue
            if child.digest() not in blocked:
                blocked.add(child.digest())
                children.append((parent, name, child))
    print(f"genesis generation 2  ·  {len(parents)} parent(s), {len(MUTATIONS_G2)} structural "
          f"mutations  ·  {len(children)} child(ren) in the population")

    for parent, name, child in children:
        rec = None
        path = os.path.join(RECORDS, child.digest() + ".json")
        if not a.report_only and child.digest() not in seen:
            rec = lab.evaluate(child, synth=not a.no_synth)
            v, s = rec["verify"], rec.get("synth", {})
            print(f"  {child.name:34s} gen{child.generation}  verify {v['status']:>10s}"
                  f"  latency {str(v.get('latency_at_spec_n')):>3s} ({v.get('latency_check')})"
                  f"  cells {str(s.get('cells')):>7s}  {child.digest()}")

    def row_of(child, parent_name, name):
        path = os.path.join(RECORDS, child.digest() + ".json")
        rec = json.load(open(path))
        return dict(record=rec, objective=lab.objective(rec),
                    parent=parent_name, mutation=name)

    rows = [row_of(c, p.name, n) for p, n, c in children]

    # the baseline, and every child of the same fabric size, because a 2x2 array finishing
    # a 2x2 problem is not a better machine than an 8x8 array finishing an 8x8 problem
    baseline = None
    for dig, spec in have.items():
        if spec.name == "gen0_mesh8x8" and spec.generation == 0:
            baseline = lab.objective(json.load(open(os.path.join(RECORDS, dig + ".json"))))
            baseline_digest = dig
    groups: dict = {}
    for r in rows:
        arch = r["record"]["arch"]
        groups.setdefault((arch["rows"], arch["cols"]), []).append(r)
    verdict = {}
    for (nr, nc), members in sorted(groups.items()):
        measured = [r for r in members if r["objective"]]
        if (nr, nc) != (8, 8) or not baseline:
            verdict[f"{nr}x{nc}"] = {"note": "no baseline at this size in the report",
                                     "measured": [r["record"]["candidate"] for r in measured]}
            continue
        verdict[f"{nr}x{nc}"] = {
            "baseline": {"candidate": "gen0_mesh8x8", "digest": baseline_digest, **baseline},
            "smaller_and_faster": [r["record"]["candidate"] for r in measured
                                   if r["objective"]["cells"] < baseline["cells"]
                                   and r["objective"]["latency_cycles"]
                                   < baseline["latency_cycles"]],
            "smaller": [r["record"]["candidate"] for r in measured
                        if r["objective"]["cells"] < baseline["cells"]],
            "faster": [r["record"]["candidate"] for r in measured
                       if r["objective"]["latency_cycles"] < baseline["latency_cycles"]],
            "dominated": [r["record"]["candidate"] for r in members
                          if r["objective"] is None
                          or (r["objective"]["cells"] >= baseline["cells"]
                              and r["objective"]["latency_cycles"]
                              >= baseline["latency_cycles"])],
        }
    eight = verdict.get("8x8", {})
    if eight.get("baseline"):
        b = eight["baseline"]
        print(f"\n  8x8 baseline {b['cells']:.0f} cells, {b['latency_cycles']:.0f} cycles")
        print(f"  smaller and faster: {eight['smaller_and_faster'] or 'none'}")
        print(f"  smaller: {eight['smaller'] or 'none'}   "
              f"faster: {eight['faster'] or 'none'}")
        best = min((r for r in rows if r["objective"]
                    and (r["record"]["arch"]["rows"], r["record"]["arch"]["cols"]) == (8, 8)),
                   key=lambda r: r["objective"]["cells"], default=None)
        if best:
            o = best["objective"]
            print(f"  smallest: {best['record']['candidate']} {o['cells']:.0f} cells at "
                  f"{o['latency_cycles']:.0f} cycles "
                  f"({(o['cells'] - b['cells']) / b['cells'] * 100:+.2f} % cells)")

    report = dict(generation=2, parents=[p.name for p in parents],
                  rows=rows, verdict=verdict)
    with open(a.out, "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}  ({len(rows)} candidate(s) in the report)")
    return 0


def mutation_note(rec):
    return rec["mutation"][:96]


if __name__ == "__main__":
    sys.exit(main())
