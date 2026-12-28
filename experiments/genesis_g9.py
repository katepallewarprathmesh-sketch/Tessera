"""Generation 9: the storage that was not there to reclaim.

Generation 8 left one hope on the table and published it: the wide port buys throughput with
arithmetic and leaves the buffers alone, so if generation 2's cut skew chains composed with the
streaming contracts, the fast end would get cheaper without getting slower. It was a good
guess. The streaming array made it plausible: nothing is gated by a countdown any more, so the
chains advance every cycle the array does, and the stages a lane never reads looked like
storage nobody had claimed.

The composition is built here, on both streaming fabrics and at two tile lengths each, and the
answer is that the storage is already gone. A lane reads one stage of its chain; the other N-1
stages have no reader, so the mapper deleted them before the cut ladder was ever written. The
cut version costs what its own generates cost and saves nothing: the difference is tens of
cells, not thousands, and on the wide fabric it is a small loss.

That is worth more than a win would have been, because it closes a branch. The fast end's
remainder is arithmetic, and this report prices it from two measurements rather than a model:
the difference between the two fronts divided by the elements that were added is what one more
multiplier path costs on this fabric, and that is the number any further widening has to beat.

The generation also says what it did not do. The cut ladder is on the report with its cells
next to its parent's, so a reader can check the claim that it saved nothing, and the earlier
generation 2 measurement on the plain fabric, where the same rewrite also cost cells rather
than saving them, is quoted beside it as the reason to have expected this.

Generation 10, next: size. Throughput and storage are both measured now, and the remaining
axis is how much array it takes to deliver a tap per half cycle. A smaller fabric with more
taps a cycle holds the same MACs in fewer elements, which changes the skew, the control and the
number of multiplier paths at once, and the measurement decides whether the front bends.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.schema import ArchSpec, Illegal
from genesis.mutations import apply as apply_mutation

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "genesis", "generation9.json")

# The parents the cut chains are composed with: generation 7 at two tile lengths and
# generation 8 at two. Two fabrics and two periods each, because the composition could have
# been worth something on one of them and not the other, and a single rung would not say.
PARENTS = (("g7_burst_g5_stream_gen0_mesh8x8", "stream_burst", (16, 24)),
           ("g8_wide_g7_burst_g5_stream_gen0_mesh8x8", "stream_wide", (32, 48)))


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


def taps_per_tile(spec, rec):
    f = spec.fabric
    return int(f.klen_build) if getattr(f, "port", "gen0") in ("stream_out", "stream_burst",
                                                              "stream_wide") \
        else max(f.rows, f.cols)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 9")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    have = records()

    def parent_at(name, port, kle):
        for rec in have.values():
            f = rec["arch"]
            if rec["candidate"] == name and f.get("port") == port \
                    and f.get("klen_build") == kle:
                return rec
        return None

    population, seen = [], {}
    for parent_name, port, klens in PARENTS:
        for kle in klens:
            rec = parent_at(parent_name, port, kle)
            if rec is None:
                print(f"  {parent_name} at klen {kle}: not in the catalogue")
                continue
            parent = spec_of(rec)
            try:
                child = apply_mutation("ladder_stream", parent)[0]
            except Illegal as exc:
                print(f"  {parent_name} at klen {kle}: {exc}")
                continue
            if child.digest() in seen:
                seen[child.digest()][3].append(f"{parent_name} at klen {kle}")
                continue
            entry = [parent, child, kle, [f"{parent_name} at klen {kle}"]]
            seen[child.digest()] = entry
            population.append(entry)

    n_parents = sum(1 for p, port, klens in PARENTS for kle in klens
                    if parent_at(p, port, kle) is not None)
    print(f"genesis generation 9  ·  {n_parents} parents, the cut skew chains  ·  "
          f"{len(population)} candidate(s)")

    for parent, child, kle, _from in population:
        path = os.path.join(RECORDS, child.digest() + ".json")
        if not a.report_only and not os.path.isfile(path):
            rec = lab.evaluate(child, synth=True)
            v, s = rec["verify"], rec.get("synth", {})
            print(f"  {child.name:56s} verify {v['status']:>5s} ({v.get('bench_kind')})"
                  f"  interval {str(v.get('latency_at_spec_n')):>3s}"
                  f" ({v.get('latency_check')})  cells {str(s.get('cells')):>7s}"
                  f"  {child.digest()}")

    rows, per_parent = [], {}
    for parent, child, kle, reached in population:
        rec = json.load(open(os.path.join(RECORDS, child.digest() + ".json")))
        spec = spec_of(rec)
        o = lab.objective(rec)
        p_obj = lab.objective(json.load(open(os.path.join(RECORDS, parent.digest() + ".json"))))
        taps = taps_per_tile(spec, rec)
        delta = (o["cells"] - p_obj["cells"]) if o and p_obj else None
        row = dict(record=rec, objective=o,
                   parent=parent.name, parent_digest=parent.digest(),
                   mutation="ladder_stream", klen_build=kint(spec), taps_per_tile=taps,
                   reached_from=reached,
                   parent_cells=p_obj["cells"] if p_obj else None,
                   parent_area_um2=p_obj["area_um2"] if p_obj else None,
                   cells_delta=delta,
                   saves_cells=(delta is not None and delta < 0),
                   area_delta_um2=(o["area_um2"] - p_obj["area_um2"]) if o and p_obj else None,
                   cycles_per_tap=(o["latency_cycles"] / taps) if o and taps else None)
        rows.append(row)
        per_parent[parent.digest()] = row

    verdict = {}
    measured = [r for r in rows if r["objective"] and r["parent_cells"] is not None]
    if measured:
        best = min(measured, key=lambda r: r["cells_delta"])
        worst = max(measured, key=lambda r: r["cells_delta"])
        verdict["versus_its_parents"] = {
            "candidates": len(measured),
            "best": {"digest": best["record"]["digest"], "cells_delta": best["cells_delta"],
                     "area_delta_um2": best["area_delta_um2"],
                     "klen_build": best["klen_build"]},
            "worst": {"digest": worst["record"]["digest"], "cells_delta": worst["cells_delta"],
                      "area_delta_um2": worst["area_delta_um2"],
                      "klen_build": worst["klen_build"]},
            "any_saving": any(r["saves_cells"] for r in measured),
            "cells_delta_range": [best["cells_delta"], worst["cells_delta"]],
            "interval_unchanged": all(r["objective"]["latency_cycles"]
                                      == json.load(open(os.path.join(
                                          RECORDS, r["parent_digest"] + ".json"))
                                      )["verify"]["latency_at_spec_n"] for r in measured),
        }

    # The same rewrite, measured on the plain fabric four generations earlier. It cost cells
    # there too, which is the reason to have expected this answer rather than a surprise.
    g2 = next((r for r in have.values() if r["candidate"] == "g2_ladder_gen0_mesh8x8"), None)
    base = next((r for r in have.values() if r["candidate"] == "gen0_mesh8x8"), None)
    if g2 and base and lab.objective(g2) and lab.objective(base):
        verdict["the_same_rewrite_in_generation2"] = {
            "digest": g2["digest"], "cells": lab.objective(g2)["cells"],
            "baseline_digest": base["digest"], "baseline_cells": lab.objective(base)["cells"],
            "cells_delta": lab.objective(g2)["cells"] - lab.objective(base)["cells"],
        }

    # Where the fast end's cells actually are, from two measurements rather than a model: the
    # difference between the wide front and the narrow one, divided by the elements added.
    g7n = next((r for r in have.values()
                if r["candidate"] == "g7_burst_g5_stream_gen0_mesh8x8"
                and r["arch"].get("klen_build") == 32 and lab.objective(r)), None)
    g8n = next((r for r in have.values()
                if r["candidate"] == "g8_wide_g7_burst_g5_stream_gen0_mesh8x8"
                and r["arch"].get("klen_build") == 32 and lab.objective(r)), None)
    if g7n and g8n:
        n = max(g7n["arch"]["rows"], g7n["arch"]["cols"])
        delta = lab.objective(g8n)["cells"] - lab.objective(g7n)["cells"]
        verdict["where_the_cells_are"] = {
            "narrow": g7n["digest"], "wide": g8n["digest"],
            "cells_delta": delta, "elements_added": n * n,
            "cells_per_element_added": delta / (n * n),
            "note": "the wide port adds one multiplier, one adder and one operand path per "
                    "element; everything else in the array is paid for once and is why the "
                    "port's cost per unit of throughput is under one",
        }

    for key in ("versus_its_parents",):
        v = verdict.get(key)
        if not v:
            continue
        print(f"\n  the cut ladder against its own parents: {v['candidates']} candidates")
        print(f"    cells {v['cells_delta_range'][0]:+.0f} to {v['cells_delta_range'][1]:+.0f}, "
              f"any saving {v['any_saving']}, interval unchanged {v['interval_unchanged']}")
    v = verdict.get("the_same_rewrite_in_generation2")
    if v:
        print(f"    the same rewrite on the plain fabric: {v['cells_delta']:+.0f} cells against "
              f"the baseline, so the answer has been the same since generation 2")
    v = verdict.get("where_the_cells_are")
    if v:
        print(f"    where the cells are: {v['cells_delta']:+.0f} cells for "
              f"{v['elements_added']} more multiplier paths = "
              f"{v['cells_per_element_added']:.0f} cells each")
    for r in rows:
        if not r["objective"]:
            continue
        print(f"  {r['record']['candidate']:56s} klen {r['klen_build']:3d} "
              f"interval {r['objective']['latency_cycles']:5.0f} cyc  "
              f"{r['objective']['cells']:7.0f} cells  ({r['cells_delta']:+.0f} vs parent)  "
              f"{r['objective']['area_um2']:9.0f} um2")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=9, parents=[p for p, _port, _k in PARENTS], rows=rows,
                       verdict=verdict), fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


def kint(spec):
    return int(spec.fabric.klen_build)


if __name__ == "__main__":
    sys.exit(main())
