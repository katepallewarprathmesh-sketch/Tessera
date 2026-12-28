"""Generation 5: the output contract -- stop paying for the drain.

Every generation so far has rearranged a schedule whose shape nobody questioned: the port
fills the array, the array accumulates, the array drains, and only the last step of that
schedule carries a result. A tile's cost is therefore the *whole* latency -- 46 cycles on an
8 by 8 half rate fabric at klen 8 -- of which only 8 steps do the work.

The output contract deletes the drain instead of rearranging it. One start pulse, then taps
that never stop; every element accumulates on every step with its own window, and at its own
boundary it moves the finished sum into a result register and seeds the next window with the
product that just arrived. Nothing is ever cleared between tiles, so a tile costs the tap
period and the array's throughput is finally set by the port rather than by its own latency.

The output contract has a cost that is on this report and not in a footnote: the tile length
is fixed when the fabric is built (`klen_build`), because the tile counter wraps and a wrap
against a runtime divisor is a divider in every element's control path. A fabric built for
klen 16 streams 16-tap tiles and nothing else. And the period cannot be shorter than 2N,
because the elements finish one tile's sum spread over 2N-2 steps of skew and one output
pulse per period needs that spread plus one step of slack before it can carry a consistent
tile; below that, the schema refuses the candidate.

Two numbers are compared, and only the second one is a fair fight:

  latency_cycles   the number on every earlier report -- for a streaming candidate that is
                   the tile *interval*, because a streaming array is never asked how long
                   one tile takes, only how often tiles come out
  cycles_per_tap   interval / taps per tile -- the same number for a windowed candidate is
                   latency / klen. This is throughput, and it is the axis on which removing
                   a phase is visible at all.

Read the report that way and the generation's claim is exact: a streaming tile costs exactly
the tap period, so the array runs at the port's full bandwidth, where a windowed one spends
4N-2 cycles on fill and drain for every tile it produces.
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
OUT = os.path.join(ROOT, "reports", "genesis", "generation5.json")

# The parents a streaming fabric can be made from. The first two are generation 4's own
# half rate fabrics, so the only change is the output side; the third is the generation 3
# buffered fabric, included because streaming makes its input buffer pointless too and the
# report should say so rather than quietly dropping it from the population.
PARENTS = (("g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8", (16, 24, 32)),
           ("g4_halfrate_g3_share2_gen0_mesh8x8", (16,)),
           ("g3_share2_gen0_mesh8x8", (16,)))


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
    """How many taps one tile costs, for the throughput number.

    A streaming fabric has exactly one tile length, written into it when it was built. A
    windowed fabric was decided by a bench that swept klen, and the record's latency is the
    latency at klen = N -- the same klen the reference bench hard-codes.
    """
    f = spec.fabric
    return int(f.klen_build) if getattr(f, "port", "gen0") == "stream_out" \
        else max(f.rows, f.cols)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 5")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    have = records()
    by_name = {}
    for rec in have.values():
        by_name.setdefault(rec["candidate"], rec)

    population, seen = [], {}
    for parent_name, klens in PARENTS:
        rec = by_name.get(parent_name)
        if rec is None:
            print(f"  {parent_name}: not in the catalogue")
            continue
        parent = spec_of(rec)
        for kle in klens:
            try:
                child = apply_mutation("stream_output", parent, klen=kle)[0]
            except Illegal as exc:
                print(f"  {parent_name} at klen {kle}: {exc}")
                continue
            # Two parents can reach the same hardware -- the half rate fabric and the
            # buffered one emit the same streaming array, because streaming makes the input
            # buffer pointless -- and the id is the hardware, so it is one candidate with
            # two lineages, not two measurements of the same file.
            if child.digest() in seen:
                seen[child.digest()][3].append(parent_name)
                continue
            entry = [parent, child, kle, [parent_name]]
            seen[child.digest()] = entry
            population.append(entry)

    print(f"genesis generation 5  ·  {len(PARENTS)} parents, the output contract  ·  "
          f"{len(population)} candidate(s)")

    for parent, child, kle, _from in population:
        path = os.path.join(RECORDS, child.digest() + ".json")
        if not a.report_only and not os.path.isfile(path):
            rec = lab.evaluate(child, synth=True)
            v, s = rec["verify"], rec.get("synth", {})
            print(f"  {child.name:64s} verify {v['status']:>5s} ({v.get('bench_kind')})"
                  f"  interval {str(v.get('latency_at_spec_n')):>3s}"
                  f" ({v.get('latency_check')})  cells {str(s.get('cells')):>7s}"
                  f"  {child.digest()}")

    rows = []
    for parent, child, kle, reached in population:
        rec = json.load(open(os.path.join(RECORDS, child.digest() + ".json")))
        spec = spec_of(rec)
        o = lab.objective(rec)
        taps = taps_per_tile(spec, rec)
        rows.append(dict(record=rec, objective=o,
                         parent=parent.name, parent_digest=parent.digest(),
                         mutation="stream_output", klen_build=kle, taps_per_tile=taps,
                         reached_from=reached,
                         cycles_per_tap=(o["latency_cycles"] / taps) if o and taps else None))

    verdict = {}
    g4 = by_name.get("g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8")
    base = next((r for r in have.values()
                 if r["candidate"] == "gen0_mesh8x8" and lab.objective(r)), None)
    if g4 and rows:
        g4_spec = spec_of(g4)
        g4_taps = max(g4_spec.fabric.rows, g4_spec.fabric.cols)
        g4_obj = lab.objective(g4)
        g4_cpt = g4_obj["latency_cycles"] / g4_taps
        best = min((r for r in rows if r["objective"]),
                   key=lambda r: r["cycles_per_tap"])
        verdict["versus_generation4"] = {
            "candidate": "g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8",
            "digest": g4["digest"], "latency_cycles": g4_obj["latency_cycles"],
            "taps_per_tile": g4_taps, "cycles_per_tap": g4_cpt,
            "compared": best["record"]["candidate"],
            "compared_klen": best["klen_build"],
            "compared_latency_cycles": best["objective"]["latency_cycles"],
            "compared_cycles_per_tap": best["cycles_per_tap"],
            "throughput_gain": g4_cpt / best["cycles_per_tap"],
            "cells_delta": best["objective"]["cells"] - g4_obj["cells"],
            "area_delta_um2": best["objective"]["area_um2"] - g4_obj["area_um2"],
        }
    if base:
        b = lab.objective(base)
        verdict["baseline"] = {"candidate": "gen0_mesh8x8", "digest": base["digest"], **b}
        eight = [r for r in rows if r["objective"]
                 and (r["record"]["arch"]["rows"], r["record"]["arch"]["cols"]) == (8, 8)]
        verdict["faster_than_baseline_cells"] = [
            r["record"]["candidate"] for r in eight
            if r["objective"]["cells"] < b["cells"]]
        verdict["throughput_of_every_candidate"] = {
            r["record"]["candidate"]: r["cycles_per_tap"] for r in eight}
        # The baseline runs at the full rate: one tap per cycle, 2N + klen - 2 cycles for an
        # N by N tile. That is the number a streaming tile has to beat, and it can, because
        # the baseline's tile is a window too -- the drain is what generation 5 deletes.
        base_spec = spec_of(base)
        base_taps = max(base_spec.fabric.rows, base_spec.fabric.cols)
        base_cpt = b["latency_cycles"] / base_taps
        best_all = min((r for r in eight), key=lambda r: r["cycles_per_tap"])
        verdict["versus_baseline"] = {
            "candidate": "gen0_mesh8x8", "digest": base["digest"],
            "latency_cycles": b["latency_cycles"], "taps_per_tile": base_taps,
            "cycles_per_tap": base_cpt,
            "compared": best_all["record"]["candidate"],
            "compared_cycles_per_tap": best_all["cycles_per_tap"],
            "throughput_gain": base_cpt / best_all["cycles_per_tap"],
            "cells_delta": best_all["objective"]["cells"] - b["cells"],
            "area_delta_um2": best_all["objective"]["area_um2"] - b["area_um2"],
            "smaller": best_all["objective"]["cells"] < b["cells"],
            "faster": best_all["cycles_per_tap"] < base_cpt,
        }

    if verdict.get("versus_generation4"):
        v = verdict["versus_generation4"]
        print(f"\n  {v['candidate']}: {v['latency_cycles']:.0f} cycles per {v['taps_per_tile']} "
              f"taps = {v['cycles_per_tap']:.2f} cycles/tap")
        print(f"  best streaming candidate {v['compared']} at klen {v['compared_klen']}: "
              f"{v['compared_latency_cycles']:.0f} cycles per {v['compared_klen']} taps = "
              f"{v['compared_cycles_per_tap']:.2f} cycles/tap")
        print(f"  throughput gain {v['throughput_gain']:.2f}x, cells {v['cells_delta']:+.0f}, "
              f"area {v['area_delta_um2']:+.1f} um2")
    if verdict.get("versus_baseline"):
        v = verdict["versus_baseline"]
        print(f"\n  baseline {v['candidate']}: {v['latency_cycles']:.0f} cycles per "
              f"{v['taps_per_tile']} taps = {v['cycles_per_tap']:.2f} cycles/tap")
        print(f"  {v['compared']}: {v['compared_cycles_per_tap']:.2f} cycles/tap  "
              f"({v['throughput_gain']:.2f}x throughput), cells {v['cells_delta']:+.0f}, "
              f"area {v['area_delta_um2']:+.1f} um2  "
              f"smaller {v['smaller']}  faster {v['faster']}")
    for r in rows:
        if not r["objective"]:
            continue
        print(f"  {r['record']['candidate']:64s} klen {r['klen_build']:3d} "
              f"interval {r['objective']['latency_cycles']:5.0f} cyc "
              f"({r['cycles_per_tap']:.2f} cyc/tap)  {r['objective']['cells']:7.0f} cells  "
              f"{r['objective']['area_um2']:9.0f} um2")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=5, parents=[p for p, _k in PARENTS], rows=rows,
                       verdict=verdict), fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
