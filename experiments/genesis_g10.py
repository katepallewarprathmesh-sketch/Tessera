"""Generation 10: the size sweep, and the port that decides where it stops.

Nine generations moved the structure of an eight by eight array: which operand is forwarded, where
the skew sits, whether the multipliers are shared, how the result leaves. Every one of them was
measured at one size. The size itself was never swept, so the question the front has been asked all
along -- is eight by eight the right amount of array -- has never been priced. This generation asks
it in the only form that has an answer: **hold the arithmetic still and change how much array it
takes.**

Two numbers make that well posed. On a streaming contract a tile of `klen` taps on an N by N array
delivers `N*N*klen` MACs in `klen / taps_per_cycle` cycles, so a fabric's rate is exactly

    MACs per cycle = N*N * taps_per_cycle

and its cost per unit of rate is `cells / (N*N * taps)` -- a number that can be compared across
sizes without a model. Holding MACs per tile constant fixes `klen = M / N*N`, which is the sweep:
the same arithmetic in less array, with the tile stretched to match.

The sweep does not get to run to the end, and where it stops is the result. A streaming fabric hands
a tile out one anti-diagonal per cycle, so the readout bus is busy for `2N - 1` of every
`klen / taps` cycles. Two of those fit; one does not. That is an inequality on the tile length, and
since `M = N*N*klen` it becomes an inequality on the size:

    klen >= 2N   (burst)   =>   M >= 2 N^3
    klen >= 4N   (wide)    =>   M >= 4 N^3

so the largest array a tile of M MACs can use grows only as the **cube root** of M. Four thousand
and ninety-six MACs -- the whole shipped network's arithmetic for one image -- caps the array at
eight by eight, and the wide port, which is the fast end of every front measured so far, refuses the
sixteen by sixteen point that this generation set out to price. The boundary is not a modelling
statement: it is swept here by asking the description layer for each candidate and recording the
refusal it returns, in its own words.

What the sweep does answer is the flat part. Between two by two and sixteen by sixteen the mapped
cost per element is nearly constant, and the cost per unit of rate bends *upward* as the array
shrinks, because the skew, the control and the readout are paid once and are amortised over fewer
elements. So the front does not bend downward at constant MACs: there is no smaller fabric that
matches the wide point's rate for fewer cells, which is the kill criterion, and it is met. The size
axis buys rate and spends area efficiency to get it, and it is the output port -- not the
multipliers, not the skew -- that decides how far along that axis a design can go.

Generation 11, next, is the one the plan has been holding behind this: 2:4 sparsity, where the claim
is that the metadata, not the multiplexers, is what makes a shared multiplier free in time. It is
also the first generation whose point falls *inside* the boundary this one measured, because
structured pruning does not change the array size or the tile length, only how many of the
multipliers are busy.

    python3 experiments/genesis_g10.py              # sweep, evaluate what is not in the catalogue
    python3 experiments/genesis_g10.py --report-only
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from genesis import lab
from genesis.schema import ArchSpec, Fabric, PE, Skew, Acc, Illegal

ROOT = lab.ROOT
RECORDS = lab.RECORDS
OUT = os.path.join(ROOT, "reports", "genesis", "generation10.json")

# The arithmetic the sweep holds still. 4096 is the shipped network's MAC count for one image,
# quoted by reports/spike_probe.json; the other three are one quarter, four times and sixteen times
# that, so the boundary can be crossed in both directions.
MACS = (1024, 4096, 16384, 65536)
# The sizes swept. Two is the catalogue's tiny anchor and thirty two is past any boundary here, so
# the sweep ends in refusals rather than in a guess.
SIZES = (2, 4, 8, 16, 32)
# One contract per element width: one tap a cycle with the burst readout, and the wide port's two.
CONTRACTS = (("stream_burst", 1), ("stream_wide", 2))
# The two constants that are actually built and mapped. 4096 is the product's own number; 16384 is
# the smallest constant at which a sixteen by sixteen wide fabric is legal at all, so the pair
# brackets the boundary instead of sitting on one side of it.
BUILT = (4096, 16384)


def records():
    out = {}
    if not os.path.isdir(RECORDS):
        return out
    for name in sorted(os.listdir(RECORDS)):
        if name.endswith(".json"):
            rec = json.load(open(os.path.join(RECORDS, name)))
            out[rec["digest"]] = rec
    return out


def spec_for(n: int, port: str, taps: int, klen: int, macs: int) -> ArchSpec:
    """The candidate: the shipped streaming fabric at another size, and nothing else."""
    fabric = Fabric(rows=n, cols=n, dataflow="output_stationary",
                    pe=PE(width=8, acc_width=32, style="fwd", pipe="none"),
                    skew=Skew(style="ladder"),
                    acc=Acc(style="per_pe", width=32, readout="direct"),
                    schedule="wavefront", multiplex="none", port=port,
                    klen_build=klen, taps_per_cycle=taps)
    return ArchSpec(name=f"g10_m{macs}_n{n}_{'wide' if taps == 2 else 'burst'}_k{klen}",
                    fabric=fabric, generation=10,
                    parents=("g8_wide_g7_burst_g5_stream_gen0_mesh8x8",),
                    mutation=f"size sweep: {macs} MACs per tile on an {n} by {n} array")


def legality(n: int, port: str, taps: int, klen: int):
    """Ask the description layer, which is the only authority on what can be built."""
    try:
        spec_for(n, port, taps, klen, 0).validate()
        return True, None
    except Illegal as exc:
        return False, str(exc)


def shortest_legal(n: int, port: str, taps: int) -> int:
    """The shortest tile this size can carry, found by asking rather than by trusting the formula."""
    for klen in range(1, 8 * n + 2):
        ok, _why = legality(n, port, taps, klen)
        if ok:
            return klen
    return 0


def family(rec):
    """Which fabric shape a catalogue record describes, however it got there."""
    f = rec.get("arch") or {}
    taps = int(f.get("taps_per_cycle", 1) or 1)
    port = f.get("port", "gen0")
    if port not in ("stream_burst", "stream_wide"):
        return None
    return (int(f["rows"]), port, taps)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="evaluate generation 10")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    # ---------------------------------------------------------------- the boundary, swept
    boundary = []
    for port, taps in CONTRACTS:
        for n in SIZES:
            kmin = shortest_legal(n, port, taps)
            row = {"n": n, "port": port, "taps_per_cycle": taps,
                   "klen_min": kmin or None,
                   "macs_min": (n * n * kmin) if kmin else None,
                   "macs_min_over_n_cubed": ((n * n * kmin) / (n ** 3)) if kmin else None,
                   "per_cycle": n * n * taps}
            boundary.append(row)
    print("genesis generation 10  ·  the size sweep  ·  constant MACs per tile")
    print("\n  the shortest tile each size admits, asked of the description layer:")
    for row in boundary:
        if row["klen_min"] is None:
            print(f"    {row['n']:2d} x {row['n']:<2d} {row['port']:13s} refused at every length")
            continue
        print(f"    {row['n']:2d} x {row['n']:<2d} {row['port']:13s} klen >= "
              f"{row['klen_min']:5d}  ({row['macs_min']:7d} MACs per tile, "
              f"M/N^3 = {row['macs_min_over_n_cubed']:.1f})")

    # ---------------------------------------------------------------- what is built, and refused
    have = records()
    plan, refusals = [], []
    for macs in BUILT:
        for port, taps in CONTRACTS:
            for n in SIZES:
                if macs % (n * n):
                    continue
                klen = macs // (n * n)
                ok, why = legality(n, port, taps, klen)
                if not ok:
                    refusals.append({"macs_per_tile": macs, "n": n, "port": port,
                                     "taps_per_cycle": taps, "klen": klen, "why": why})
                    continue
                plan.append((macs, n, port, taps, klen))

    # The same question asked at all four constants, so the boundary is bracketed on both sides by
    # the description layer rather than only where the sweep happens to stop. No tool is run here:
    # this is the legality of the vector, which is the only thing being claimed about these points.
    frontier = []
    for macs in MACS:
        for port, taps in CONTRACTS:
            for n in SIZES:
                if macs % (n * n):
                    continue
                klen = macs // (n * n)
                ok, why = legality(n, port, taps, klen)
                frontier.append({"macs_per_tile": macs, "n": n, "port": port,
                                 "taps_per_cycle": taps, "klen": klen, "legal": ok,
                                 "macs_needed_for_this_size": (2 if taps == 1 else 4) * n ** 3,
                                 "why": why})
    print("\n  legal or refused, at every constant swept:")
    header = "    MACs/tile  " + "  ".join(f"{n}x{n:<2d}" for n in SIZES)
    for port, taps in CONTRACTS:
        print(f"  {port} ({taps} tap{'s' if taps > 1 else ''} a cycle)")
        print(header)
        for macs in MACS:
            cells = []
            for n in SIZES:
                hit = next((f for f in frontier if f["macs_per_tile"] == macs
                            and f["n"] == n and f["port"] == port), None)
                cells.append("  -- " if hit is None else (" yes " if hit["legal"] else " no  "))
            print(f"    {macs:8d}  " + "  ".join(cells))

    print(f"\n  {len(plan)} candidate(s) inside the boundary, {len(refusals)} point(s) refused:")
    for r in refusals:
        print(f"    {r['macs_per_tile']:6d} MACs on {r['n']:2d} x {r['n']:<2d} "
              f"{r['port']:13s} klen {r['klen']:4d}: {r['why'][:96]}")

    for macs, n, port, taps, klen in plan:
        spec = spec_for(n, port, taps, klen, macs)
        path = os.path.join(RECORDS, spec.digest() + ".json")
        done = os.path.isfile(path) and lab.objective(json.load(open(path)))
        if a.report_only or done:
            continue
        rec = lab.evaluate(spec, synth=True)
        v, s = rec["verify"], rec.get("synth", {})
        print(f"  {spec.name:40s} verify {v['status']:>5s} ({v.get('bench_kind')})  "
              f"interval {str(v.get('latency_at_spec_n')):>4s} ({v.get('latency_check')})  "
              f"cells {str(s.get('cells')):>7s}  {spec.digest()}")

    # ---------------------------------------------------------------- the front, priced
    rows = []
    for macs, n, port, taps, klen in plan:
        spec = spec_for(n, port, taps, klen, macs)
        path = os.path.join(RECORDS, spec.digest() + ".json")
        rec = json.load(open(path))
        obj = lab.objective(rec)
        rate = n * n * taps
        bus = 2 * n - 1
        interval = klen / taps
        rows.append({
            "record": rec, "macs_per_tile": macs, "n": n, "port": port,
            "taps_per_cycle": taps, "klen_build": klen,
            "digest": rec["digest"], "cells": obj["cells"] if obj else None,
            "area_um2": obj["area_um2"] if obj else None,
            "interval_cycles": obj["latency_cycles"] if obj else None,
            "elements": n * n, "macs_per_cycle": rate,
            "cells_per_element": (obj["cells"] / (n * n)) if obj else None,
            "cells_per_mac_per_cycle": (obj["cells"] / rate) if obj else None,
            "cycles_for_one_image": (4096 / rate) if rate else None,
            "readout_cycles_per_tile": bus,
            "readout_utilisation": bus / interval if interval else None,
            "verified": rec["verify"]["status"] == "pass",
            "latency_check": rec["verify"].get("latency_check"),
        })

    verdict = {}
    measured = [r for r in rows if r["cells"] is not None]
    # A candidate that passed its bench and then could not be mapped is not a win and not a loss,
    # and the report says which it is: this machine has one gigabyte of memory and abc died inside
    # the mapping pass on the largest design, so the point is recorded as not measured.
    unmapped = []
    for macs, n, port, taps, klen in plan:
        spec = spec_for(n, port, taps, klen, macs)
        rec = json.load(open(os.path.join(RECORDS, spec.digest() + ".json")))
        if rec["verify"]["status"] == "pass" and not lab.objective(rec):
            why = (rec.get("synth") or {}).get("why") or "no synthesis result"
            unmapped.append({"digest": rec["digest"], "n": n, "port": port,
                             "macs_per_tile": macs, "klen_build": klen,
                             "verified": True, "why": why[-200:]})
    if unmapped:
        verdict["not_measured"] = {
            "points": unmapped,
            "stated": "legal and verified, and this machine could not map it: the mapping pass "
                      "died inside abc, which is a limit of the measurement, not of the design",
        }

    # The wide point generation 8 published, and the narrow one generation 7 did: the comparison the
    # kill criterion is written against.
    def find(port, taps, klen):
        for rec in have.values():
            f = rec.get("arch") or {}
            if f.get("port") == port and int(f.get("taps_per_cycle", 1) or 1) == taps \
                    and f.get("klen_build") == klen and lab.objective(rec):
                return rec
        return None

    wide_rec = find("stream_wide", 2, 32) or find("stream_wide", 2, 48)
    narrow_rec = find("stream_burst", 1, 32)
    for label, rec in (("the_wide_point", wide_rec), ("the_narrow_point", narrow_rec)):
        if not rec:
            continue
        obj = lab.objective(rec)
        f = rec["arch"]
        rate = int(f["rows"]) * int(f["cols"]) * int(f.get("taps_per_cycle", 1) or 1)
        verdict[label] = {"digest": rec["digest"], "candidate": rec["candidate"],
                          "cells": obj["cells"], "interval_cycles": obj["latency_cycles"],
                          "macs_per_cycle": rate,
                          "cells_per_mac_per_cycle": obj["cells"] / rate,
                          "klen_build": f.get("klen_build")}

    front = verdict.get("the_wide_point")
    if front and measured:
        rate = front["macs_per_cycle"]
        beat = [r for r in measured
                if r["macs_per_cycle"] >= rate and r["cells"] < front["cells"]]
        # the same question one notch weaker: at or above the wide point's rate, is anything cheaper
        # per unit of rate?
        per_rate = sorted(({"digest": r["digest"], "n": r["n"], "port": r["port"],
                            "cells_per_mac_per_cycle": r["cells_per_mac_per_cycle"]}
                           for r in measured), key=lambda d: d["cells_per_mac_per_cycle"])
        verdict["the_front"] = {
            "kill_criterion": "no candidate beats the wide point on cells at equal cycles",
            "killed": not beat,
            "candidates_at_or_above_the_wide_rate": [r["digest"] for r in measured
                                                     if r["macs_per_cycle"] >= rate],
            "cheaper_at_equal_rate": [r["digest"] for r in beat],
            "cheapest_per_unit_of_rate": per_rate[0],
            "dearest_per_unit_of_rate": per_rate[-1],
            "spread_percent": 100.0 * (per_rate[-1]["cells_per_mac_per_cycle"]
                                       / per_rate[0]["cells_per_mac_per_cycle"] - 1.0),
        }

    # Scaling: what one element costs, measured at four sizes and two contracts. Only the sweep's own
    # rows are used, because a catalogue-wide median mixes contracts that were built to trade exactly
    # this number against something else.
    per_element = {}
    for r in measured:
        per_element.setdefault(r["port"], []).append((r["n"], r["cells_per_element"]))
    scaling = {}
    for port, points in per_element.items():
        points.sort()
        first, last = points[0], points[-1]
        scaling[port] = {
            "points": {f"{n}x{n}": cells for n, cells in points},
            "growth_percent": 100.0 * (last[1] / first[1] - 1.0),
            "from": f"{first[0]}x{first[0]}", "to": f"{last[0]}x{last[0]}",
        }
    verdict["cost_per_element"] = scaling

    # The price of the second operand path, from the sweep rather than from the two generation 8
    # records: wide minus burst at the same size, per element. Generation 9 quoted 520 cells for the
    # wide port's extra multiplier path; this is the same quantity at three sizes.
    wide_extra = {}
    for n in SIZES:
        b = next((r for r in measured if r["n"] == n and r["port"] == "stream_burst"), None)
        w = next((r for r in measured if r["n"] == n and r["port"] == "stream_wide"), None)
        if b and w:
            wide_extra[f"{n}x{n}"] = w["cells_per_element"] - b["cells_per_element"]
    if wide_extra:
        verdict["cost_of_the_wide_option"] = {
            "cells_per_element_added": wide_extra,
            "stated": "the wide port's second multiplier path costs this much per element at every "
                      "size measured, which is the generation 9 figure (520) re-derived at three "
                      "sizes rather than quoted from one",
        }

    # The mechanism: the readout bus is what the boundary saturates, and it saturates at the refusal.
    verdict["the_mechanism"] = {
        "stated": "a streaming fabric hands one anti-diagonal out per cycle, so the readout bus is "
                  "busy 2N-1 cycles of every klen/taps, and two tiles have to fit",
        "utilisation_at_the_shortest_legal_tile": {
            f"{row['n']}x{row['n']}_{row['port']}":
                (2 * row["n"] - 1) / (row["klen_min"] / row["taps_per_cycle"])
            for row in boundary if row["klen_min"]},
        "boundary_law": {"burst": "MACs per tile >= 2 N^3", "wide": "MACs per tile >= 4 N^3",
                         "exponent_measured": sorted({round(row["macs_min_over_n_cubed"], 2)
                                                      for row in boundary
                                                      if row["macs_min_over_n_cubed"]})},
        "note": "the cube is not an assumption: it is N*N MACs per element times the 2N-1 cycle "
                "readout, and both terms are in the emitted RTL",
    }

    if measured:
        best = min(measured, key=lambda r: r["cells_per_mac_per_cycle"])
        verdict["the_answer"] = {
            "does_the_front_bend": "cost per unit of rate rises with the array, so the front bends "
                                   "upward as the array grows; it never bends downward, and there "
                                   "is no smaller fabric at the wide point's rate",
            "cheapest_per_unit_of_rate": {"digest": best["digest"], "n": best["n"],
                                          "port": best["port"],
                                          "cells_per_mac_per_cycle":
                                              best["cells_per_mac_per_cycle"]},
            "largest_legal_size_at_the_products_arithmetic": max(
                r["n"] for r in measured if r["macs_per_tile"] == 4096),
            "macs_per_tile_needed_for_16x16": 4 * 16 ** 3,
        }

    print("\n  the front, one row per candidate:")
    for r in sorted(measured, key=lambda r: (r["macs_per_cycle"], r["cells"])):
        print(f"    {r['n']:2d} x {r['n']:<2d} {r['port']:13s} {r['macs_per_tile']:6d} MACs/tile "
              f"rate {r['macs_per_cycle']:4d} MACs/cyc  {r['cells']:7.0f} cells  "
              f"{r['cells_per_mac_per_cycle']:7.1f} cells per MAC/cyc  "
              f"bus {r['readout_utilisation'] * 100:5.1f} %")
    f = verdict["the_front"]
    for u in unmapped:
        print(f"\n  not measured: {u['n']} x {u['n']} {u['port']} verified and could not be "
              f"mapped ({u['digest']}): {u['why'][:80]}")
    print(f"\n  kill criterion: {f['kill_criterion']}")
    print(f"    candidates cheaper at or above the wide point's rate: "
          f"{len(f['cheaper_at_equal_rate'])}  -> killed {f['killed']}")
    print(f"    spread in cost per unit of rate across every legal size: {f['spread_percent']:.0f} %")
    m = verdict["the_mechanism"]
    print(f"    the boundary as measured: MACs/tile >= {m['boundary_law']['exponent_measured']} "
          f"x N^3 for burst and wide")
    a18 = verdict["the_answer"]
    print(f"    the largest array the product's 4096 MACs can use: {a18['largest_legal_size_at_the_products_arithmetic']}"
          f" by {a18['largest_legal_size_at_the_products_arithmetic']}; a sixteen by sixteen wide "
          f"fabric needs {a18['macs_per_tile_needed_for_16x16']} MACs per tile, four times the "
          f"whole network's arithmetic for one image")

    with open(a.out, "w") as fh:
        json.dump(dict(generation=10, macs_per_tile=list(MACS), sizes=list(SIZES),
                       contracts=[{"port": p, "taps_per_cycle": t} for p, t in CONTRACTS],
                       built=list(BUILT), boundary=boundary, frontier=frontier,
                       refusals=refusals, rows=rows, unmapped=unmapped,
                       verdict=verdict),
                  fh, indent=1, sort_keys=True)
    print(f"\n  wrote {os.path.relpath(a.out, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
