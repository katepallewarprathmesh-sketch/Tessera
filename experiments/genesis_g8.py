"""Generation 8: the port, widened.

Generation 7 landed exactly on a floor and said so. The burst readout costs one cycle per
tap, and one cycle per tap is the rate the reference port hands taps over, so nothing in the
schedule, nothing in the readout and nothing in the tile can go faster than the wire feeding
it. That leaves one lever on the fast end, and it is not a clever one: hand over more than one
tap at a time.

This generation builds it. Every element takes two activations and two weights, forms both
products and adds the pair into the accumulator its window already had. The window is still
klen taps, so the tile is still klen taps: it is klen/2 cycles long now, and the burst readout
hands the same 2N-1 cycle tile out of the same period. The control, the readout, the
accumulator and every refusal carry over untouched, which is the whole point of the
measurement: what the second port costs is arithmetic, and what it does not cost is machinery.

The number that decides the generation is not the throughput, which is 2.00x by construction.
It is the ratio: how many cells the second multiplier and the second operand path cost per
cell of throughput gained. Two of generation 7 side by side would cost exactly 2.00x and buy
exactly 2.00x, which would move the front nowhere. Anything under 2.00x is the front moving,
and the report states the ratio rather than the marketable half of it.

The published next step is the storage, not the arithmetic: generations 1 and 2 cut the skew
chains down to the depth each lane uses, and that rewrite has never been composed with the
streaming contracts. If it composes, the fast end gets cheaper without getting slower, which
is the axis this generation cannot help with.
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
OUT = os.path.join(ROOT, "reports", "genesis", "generation8.json")

# Generation 7's three candidates, each widened. The tile length doubles with the port, so the
# period in cycles is unchanged and every rung of the ladder stays a like for like comparison
# with the rung below it.
PARENTS = (("g7_burst_g5_stream_gen0_mesh8x8", (16, 24, 32)),)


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

    A streaming fabric's tile is a tap count fixed when it was built, whichever port hands the
    taps over: klen on both of generation 8's candidates, because the wide port halves the
    cycles a tile takes rather than the taps in it.
    """
    f = spec.fabric
    return int(f.klen_build) if getattr(f, "port", "gen0") in ("stream_out", "stream_burst",
                                                              "stream_wide") \
        else max(f.rows, f.cols)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="evaluate generation 8")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    have = records()

    def parent_at(name, kle):
        for rec in have.values():
            f = rec["arch"]
            if rec["candidate"] == name and f.get("port") == "stream_burst" \
                    and f.get("klen_build") == kle:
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
                child = apply_mutation("wide_port", parent)[0]
            except Illegal as exc:
                print(f"  {parent_name} at klen {kle}: {exc}")
                continue
            if child.digest() in seen:
                seen[child.digest()][3].append(f"{parent_name} at klen {kle}")
                continue
            entry = [parent, child, kle, [f"{parent_name} at klen {kle}"]]
            seen[child.digest()] = entry
            population.append(entry)

    print(f"genesis generation 8  ·  {len(PARENTS[0][1])} parents, the wide port  ·  "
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

    rows = []
    for parent, child, kle, reached in population:
        rec = json.load(open(os.path.join(RECORDS, child.digest() + ".json")))
        spec = spec_of(rec)
        o = lab.objective(rec)
        taps = taps_per_tile(spec, rec)
        rows.append(dict(record=rec, objective=o,
                         parent=parent.name, parent_digest=parent.digest(),
                         mutation="wide_port", klen_build=kint(spec),
                         taps_per_tile=taps, reached_from=reached,
                         taps_per_cycle=int(spec.fabric.taps_per_cycle),
                         cycles_per_tap=(o["latency_cycles"] / taps) if o and taps else None))

    verdict = {}
    base = next((r for r in have.values()
                 if r["candidate"] == "gen0_mesh8x8" and lab.objective(r)), None)

    # The candidate to beat is generation 7 at the same interval in cycles: the same tile
    # period, twice the taps in it. That is where the throughput comes from.
    g7 = parent_at("g7_burst_g5_stream_gen0_mesh8x8", 16)
    if g7 and rows:
        g7_spec = spec_of(g7)
        g7_obj = lab.objective(g7)
        g7_taps = taps_per_tile(g7_spec, g7)
        g7_cpt = g7_obj["latency_cycles"] / g7_taps
        # the wide candidate whose period in cycles is the same one
        same_period = [r for r in rows if r["objective"]
                       and r["objective"]["latency_cycles"] == g7_obj["latency_cycles"]]
        best = max(same_period or [r for r in rows if r["objective"]],
                   key=lambda r: r["taps_per_tile"])
        gain = g7_cpt / best["cycles_per_tap"]
        cell_ratio = best["objective"]["cells"] / g7_obj["cells"]
        verdict["versus_generation7_same_period"] = {
            "candidate": g7["candidate"], "digest": g7["digest"],
            "latency_cycles": g7_obj["latency_cycles"], "taps_per_tile": g7_taps,
            "cycles_per_tap": g7_cpt, "cells": g7_obj["cells"],
            "area_um2": g7_obj["area_um2"],
            "compared": best["record"]["candidate"],
            "compared_digest": best["record"]["digest"],
            "compared_klen": best["klen_build"],
            "compared_latency_cycles": best["objective"]["latency_cycles"],
            "compared_cycles_per_tap": best["cycles_per_tap"],
            "compared_cells": best["objective"]["cells"],
            "compared_area_um2": best["objective"]["area_um2"],
            "throughput_gain": gain,
            "cells_delta": best["objective"]["cells"] - g7_obj["cells"],
            "area_delta_um2": best["objective"]["area_um2"] - g7_obj["area_um2"],
            "cell_ratio": cell_ratio,
            # The number the generation turns on: a second port at exactly the same
            # throughput gain would be 2.00, which would be the same point on the front.
            "cells_per_throughput": cell_ratio / gain,
            "sublinear": cell_ratio < gain,
        }

    # and against generation 7 at the same tap count, which is where the second port shows up
    # as interval alone
    g7_32 = parent_at("g7_burst_g5_stream_gen0_mesh8x8", 32)
    if g7_32 and rows:
        obj = lab.objective(g7_32)
        wide32 = next((r for r in rows if r["klen_build"] == 32 and r["objective"]), None)
        if wide32:
            verdict["versus_generation7_same_taps"] = {
                "candidate": g7_32["candidate"], "digest": g7_32["digest"],
                "taps_per_tile": 32, "latency_cycles": obj["latency_cycles"],
                "compared": wide32["record"]["candidate"],
                "compared_digest": wide32["record"]["digest"],
                "compared_latency_cycles": wide32["objective"]["latency_cycles"],
                "interval_halved": wide32["objective"]["latency_cycles"] * 2
                                   == obj["latency_cycles"],
                "cells_delta": wide32["objective"]["cells"] - obj["cells"],
                "area_delta_um2": wide32["objective"]["area_um2"] - obj["area_um2"],
            }

    if base:
        b = lab.objective(base)
        base_spec = spec_of(base)
        base_taps = max(base_spec.fabric.rows, base_spec.fabric.cols)
        base_cpt = b["latency_cycles"] / base_taps
        verdict["baseline"] = {"candidate": "gen0_mesh8x8", "digest": base["digest"], **b}
        eight = [r for r in rows if r["objective"]]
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
                "cell_ratio": best_all["objective"]["cells"] / b["cells"],
            }

    # the ladder, as a report of what held rather than of the best rung
    verdict["ladder"] = {
        str(r["klen_build"]): {
            "digest": r["record"]["digest"],
            "verify": r["record"]["verify"]["status"],
            "interval": r["record"]["verify"].get("latency_at_spec_n"),
            "measured_interval": r["record"]["verify"].get("bench_declared_latency"),
            "latency_check": r["record"]["verify"].get("latency_check"),
            "taps_per_tile": r["taps_per_tile"],
            "held": r["record"]["verify"]["status"] == "pass"
                    and r["record"]["verify"].get("latency_check") == "agrees"
                    and r["record"]["verify"].get("mismatches") == 0
                    and r["record"]["verify"]["bench_declared_latency"] == r["klen_build"] // 2,
            "cells": r["objective"]["cells"] if r["objective"] else None,
        } for r in rows}

    for key, label in (("versus_generation7_same_period", "generation 7 at the same tile period"),
                       ("versus_generation7_same_taps", "generation 7 at the same tap count"),
                       ("versus_baseline", "the baseline")):
        v = verdict.get(key)
        if not v:
            continue
        print(f"\n  {label}: {v['candidate']} {v['digest']}")
        if "cycles_per_tap" in v:
            print(f"    {v['latency_cycles']:.0f} cycles per {v['taps_per_tile']} taps = "
                  f"{v['cycles_per_tap']:.2f} cycles/tap")
        else:
            print(f"    {v['latency_cycles']:.0f} cycles per {v['taps_per_tile']} taps")
        if "throughput_gain" in v:
            print(f"    {v['compared']}: throughput {v['throughput_gain']:.2f}x, "
                  f"cells {v['cells_delta']:+.0f}, area {v['area_delta_um2']:+.1f} um2")
        else:
            print(f"    {v['compared']}: cells {v['cells_delta']:+.0f}, "
                  f"area {v['area_delta_um2']:+.1f} um2")
    v = verdict.get("versus_generation7_same_period")
    if v:
        print(f"    cells per unit of throughput {v['cells_per_throughput']:.2f} "
              f"(2.00 would be two of generation 7 side by side), sublinear {v['sublinear']}")
    v = verdict.get("versus_generation7_same_taps")
    if v:
        print(f"    32 taps in {v['compared_latency_cycles']:.0f} cycles against "
              f"{v['latency_cycles']:.0f}: interval halved {v['interval_halved']}")
    for r in rows:
        if not r["objective"]:
            continue
        print(f"  {r['record']['candidate']:56s} klen {r['klen_build']:3d} "
              f"interval {r['objective']['latency_cycles']:5.0f} cyc "
              f"({r['cycles_per_tap']:.2f} cyc/tap)  {r['objective']['cells']:7.0f} cells  "
              f"{r['objective']['area_um2']:9.0f} um2")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=8, parents=[p for p, _k in PARENTS], rows=rows,
                       verdict=verdict), fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


def kint(spec):
    """The tile length as built, for the report row."""
    return int(spec.fabric.klen_build)


if __name__ == "__main__":
    sys.exit(main())
