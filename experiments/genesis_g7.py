"""Generation 7: the readout that stops paying for the capture array.

Generation 6 bought its throughput with registers. Every element held two wide ones: the
accumulator, and a capture register that receives the finished sum on the step the window
closes. That is what let the array stop draining: the sum could be read at leisure while the
next window was already accumulating, so a tile cost the tap period instead of the full
latency.

The capture register is not free and it is not necessary. Which element is finished on a
given step is a property of the schedule, not of the data: element (i, j) closes its window
on step i + j of the period, because that is where its skew puts the last product of its
window. So the bus does not need a bank of result registers to read; it needs a comparator
per element and a way to walk the array one anti-diagonal per step, which is 2N-1 steps and
fits inside the period the contract already requires.

This generation deletes the register and keeps the promise. Same contract, same tile
interval, and the fast end of the frontier gets cheaper: on the 8x8 mesh at klen 16 that is
2,048 flip flops, and the measurement says what they were worth in cells.

The honest part of the report is the part that does not move. Throughput does not improve,
because it was already at one cycle per tap and the port is the floor. This generation is
about the other axis of the same point: the fastest candidate in the catalogue is no longer
the most expensive one, and the gap to the baseline is now small enough that the next
question is the port itself.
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
OUT = os.path.join(ROOT, "reports", "genesis", "generation7.json")

# The parents this generation can be made from: generation 6's streaming fabric on the full
# rate mesh, at three tile lengths. The sweep is the point of the ladder -- the readout is
# 2N-1 steps wide and the period has to hold it, so the cheapest legal period and the two
# above it are measured rather than assumed.
PARENTS = (("g5_stream_gen0_mesh8x8", (16, 24, 32)),)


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
    """How many taps one tile costs: a streaming fabric's tile length is build time."""
    f = spec.fabric
    return int(f.klen_build) if getattr(f, "port", "gen0") in ("stream_out", "stream_burst") \
        else max(f.rows, f.cols)


def registers_saved(spec):
    """The capture array this generation deletes: one acc_width register per element."""
    f = spec.fabric
    n = max(f.rows, f.cols)
    return n * n * int(f.pe.acc_width)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 7")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    have = records()

    def parent_at(name, kle):
        """The generation 6 candidate with this lineage and this build time tile length.

        A name is not unique: generation 6 measured the same fabric at three tile lengths and
        three of those records carry the same candidate name. The tile length is part of the
        hardware, so the parent is looked up by both.
        """
        for rec in have.values():
            a = rec["arch"]
            if rec["candidate"] == name and a.get("port") == "stream_out" \
                    and a.get("klen_build") == kle and a.get("multiplex") != "share2":
                return rec
        return None

    population, seen = [], {}
    for parent_name, klens in PARENTS:
        for kle in klens:
            rec = parent_at(parent_name, kle)
            if rec is None:
                print(f"  {parent_name} at klen {kle}: not in the catalogue")
                continue
            parent = spec_of(rec)
            try:
                child = apply_mutation("burst_readout", parent)[0]
            except Illegal as exc:
                print(f"  {parent_name} at klen {kle}: {exc}")
                continue
            if child.digest() in seen:
                seen[child.digest()][3].append(f"{parent_name} at klen {kle}")
                continue
            entry = [parent, child, kle, [f"{parent_name} at klen {kle}"]]
            seen[child.digest()] = entry
            population.append(entry)

    n_parents = sum(1 for p, klens in PARENTS for kle in klens
                    if parent_at(p, kle) is not None)
    print(f"genesis generation 7  ·  {n_parents} parents, the burst readout  ·  "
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
                         mutation="burst_readout", klen_build=kle, taps_per_tile=taps,
                         registers_saved=registers_saved(spec),
                         reached_from=reached,
                         cycles_per_tap=(o["latency_cycles"] / taps) if o and taps else None))

    verdict = {}
    base = next((r for r in have.values()
                 if r["candidate"] == "gen0_mesh8x8" and lab.objective(r)), None)

    # The candidate to beat is generation 6 built for the same tile length: the same contract
    # and the same interval, so anything that differs between the two is the readout.
    g6 = parent_at("g5_stream_gen0_mesh8x8", 16)
    same_interval = stay = None
    if g6 and rows:
        g6_spec = spec_of(g6)
        g6_taps = taps_per_tile(g6_spec, g6)
        g6_obj = lab.objective(g6)
        g6_cpt = g6_obj["latency_cycles"] / g6_taps
        best = min((r for r in rows if r["objective"]), key=lambda r: r["cycles_per_tap"])
        verdict["versus_generation6"] = {
            "candidate": g6["candidate"], "digest": g6["digest"],
            "latency_cycles": g6_obj["latency_cycles"], "taps_per_tile": g6_taps,
            "cycles_per_tap": g6_cpt, "cells": g6_obj["cells"],
            "area_um2": g6_obj["area_um2"],
            "compared": best["record"]["candidate"],
            "compared_digest": best["record"]["digest"],
            "compared_klen": best["klen_build"],
            "compared_latency_cycles": best["objective"]["latency_cycles"],
            "compared_cycles_per_tap": best["cycles_per_tap"],
            "compared_cells": best["objective"]["cells"],
            "compared_area_um2": best["objective"]["area_um2"],
            "throughput_gain": g6_cpt / best["cycles_per_tap"],
            "cells_delta": best["objective"]["cells"] - g6_obj["cells"],
            "area_delta_um2": best["objective"]["area_um2"] - g6_obj["area_um2"],
            "registers_deleted": best["registers_saved"],
            "same_interval": best["objective"]["latency_cycles"] == g6_obj["latency_cycles"],
            "cheaper": best["objective"]["cells"] < g6_obj["cells"],
        }
        # the ladder: every legal tile length has to hold the readout and keep its promise
        verdict["ladder"] = {
            str(r["klen_build"]): {
                "digest": r["record"]["digest"],
                "verify": r["record"]["verify"]["status"],
                "interval": r["record"]["verify"].get("latency_at_spec_n"),
                "measured_interval": r["record"]["verify"].get("bench_declared_latency"),
                "latency_check": r["record"]["verify"].get("latency_check"),
                "held": r["record"]["verify"]["status"] == "pass"
                        and r["record"]["verify"].get("latency_check") == "agrees"
                        and r["record"]["verify"].get("mismatches") == 0,
                "cells": r["objective"]["cells"] if r["objective"] else None,
            } for r in rows}

    # Generation 5 is the same contract on the half rate port: this generation has to keep
    # that gain while being cheaper, or the readout bought nothing.
    g5 = next((r for r in have.values()
               if r["candidate"].startswith("g5_stream_") and lab.objective(r)
               and r["arch"].get("klen_build") == 16
               and r["arch"].get("multiplex") == "share2"), None)
    if g5 and rows:
        g5_obj = lab.objective(g5)
        g5_taps = int(g5["arch"]["klen_build"])
        g5_cpt = g5_obj["latency_cycles"] / g5_taps
        best = min((r for r in rows if r["objective"]), key=lambda r: r["cycles_per_tap"])
        verdict["versus_generation5"] = {
            "candidate": g5["candidate"], "digest": g5["digest"],
            "latency_cycles": g5_obj["latency_cycles"], "taps_per_tile": g5_taps,
            "cycles_per_tap": g5_cpt,
            "compared": best["record"]["candidate"], "compared_klen": best["klen_build"],
            "compared_cycles_per_tap": best["cycles_per_tap"],
            "throughput_gain": g5_cpt / best["cycles_per_tap"],
            "cells_delta": best["objective"]["cells"] - g5_obj["cells"],
            "area_delta_um2": best["objective"]["area_um2"] - g5_obj["area_um2"],
            "smaller": best["objective"]["cells"] < g5_obj["cells"],
        }

    if base:
        b = lab.objective(base)
        verdict["baseline"] = {"candidate": "gen0_mesh8x8", "digest": base["digest"], **b}
        eight = [r for r in rows if r["objective"]]
        base_spec = spec_of(base)
        base_taps = max(base_spec.fabric.rows, base_spec.fabric.cols)
        base_cpt = b["latency_cycles"] / base_taps
        if eight:
            best_all = min(eight, key=lambda r: r["cycles_per_tap"])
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

    for key, label in (("versus_generation6", "generation 6 at the same tile length"),
                       ("versus_generation5", "generation 5"),
                       ("versus_baseline", "the baseline")):
        v = verdict.get(key)
        if not v:
            continue
        print(f"\n  {label}: {v['candidate']} {v['digest']}")
        print(f"    {v['latency_cycles']:.0f} cycles per {v['taps_per_tile']} taps = "
              f"{v['cycles_per_tap']:.2f} cycles/tap")
        print(f"    {v['compared']}: {v['compared_cycles_per_tap']:.2f} cycles/tap, "
              f"throughput {v['throughput_gain']:.2f}x, cells {v['cells_delta']:+.0f}, "
              f"area {v['area_delta_um2']:+.1f} um2")
    v = verdict.get("versus_generation6")
    if v:
        print(f"    same interval {v['same_interval']}, cheaper {v['cheaper']}, "
              f"capture registers deleted {v['registers_deleted']}")
    for r in rows:
        if not r["objective"]:
            continue
        print(f"  {r['record']['candidate']:64s} klen {r['klen_build']:3d} "
              f"interval {r['objective']['latency_cycles']:5.0f} cyc "
              f"({r['cycles_per_tap']:.2f} cyc/tap)  {r['objective']['cells']:7.0f} cells  "
              f"{r['objective']['area_um2']:9.0f} um2")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=7, parents=[p for p, _k in PARENTS], rows=rows,
                       verdict=verdict), fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
