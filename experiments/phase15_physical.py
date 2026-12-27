"""Phase 15 / M8: the physical question, answered with a list instead of a guess.

There is no signoff static timing tool, no place and route, no memory compiler and no
extractor on this machine. That is a fact about the environment, not a limitation to be
papered over with a scaled estimate, so the deliverable for the physical milestone is:

  what is measured, with its tier named   mapped logic area with a sky130 liberty, cell
                                          and flop counts, two mapper results for the
                                          clock, macro line and bit counts
  what is not measured, and what it would take   post-route timing, power, clock tree,
                                          IR drop, macro area and access time, DRC/LVS

Every entry in the second list names the tool that would produce it and says what the
number would replace. Anything that cannot be produced here is absent from the claims
rather than approximated into them.

    python3 experiments/phase15_physical.py
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))


def load(name: str) -> dict:
    with open(os.path.join(ROOT, "reports", name), encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    import check_toolchain as TC

    env = TC.detect()
    found = {k: bool(v.get("present")) for k, v in env["tools"].items()}

    p9 = load("phase9_timing.json")
    p11 = load("phase11_ppa.json")
    p8 = load("phase11_buffers.json")
    p14 = load("phase14_network.json")
    try:
        p16 = load("phase16_pnr.json")
    except OSError:
        p16 = None

    # the timing pass reports every design under two mappings of the same source; the
    # two numbers for the same block are kept apart instead of being averaged
    clocks = {}
    for design, d in p9.get("designs", {}).items():
        maps = d.get("mappings", {})
        vals = sorted({round(float(m["fmax_mhz"]), 1) for m in maps.values() if "fmax_mhz" in m})
        if vals:
            clocks[design] = vals
    ppa = next((r for r in p11.get("rows", [])
                if r["name"] == "banked_double_wres_sram"), None)

    measured = {
        "mapped_logic_area_um2": {
            "value": ppa["area_um2"] if ppa else None,
            "tier": "synth",
            "source": "phase11_ppa.json",
            "means": "standard cell area from Yosys mapping with the sky130 liberty; "
                     "logic and flops only, not a die, not a package",
        },
        "clock_estimates_mhz": {
            "value": clocks,
            "tier": "sta",
            "source": "phase9_timing.json",
            "means": "two independent mapper runs of the same source; the spread between "
                     "them is reported rather than collapsed to one number",
        },
        "macro_geometry": {
            "value": {"sram_bits": p8.get("sram_bits"),
                      "macros": p8.get("macros", p8.get("macro_count")),
                      "source_note": "line and bit counts of the macro instances"},
            "tier": "synth",
            "source": "phase11_buffers.json",
            "means": "SRAM bits held in macro instances; the macros are blackboxes under "
                     "synthesis, so this is a count and not a placed area",
        },
        "cycles_and_correctness": {
            "value": {"cycles_per_batch": p14["cycles_mean"], "accuracy": p14["accuracy"],
                      "bit_exact": p14["bit_exact"]},
            "tier": "rtl_sim",
            "source": "phase14_network.json",
            "means": "the one claim in this repository with no asterisk: a simulation of "
                     "the design on held out digits, compared to the integer reference",
        },
    }

    missing = [
        {"number": "post-route clock and critical path",
         "needs": "openroad (OpenROAD/OpenSTA) plus a floorplan and a routed design",
         "would_replace": "the mapped-logic clock estimates, which are not a frequency",
         "present": bool(found.get("openroad") or found.get("sta"))},
        {"number": "dynamic and static power",
         "needs": "a timing tool with a liberty and switching activity, or silicon",
         "would_replace": "the energy model, which is a model and is labelled one",
         "present": bool(found.get("openroad") or found.get("sta"))},
        {"number": "macro area, access time and power",
         "needs": "an SRAM memory compiler for the geometry the design asks for "
                  "(16 banks, 64 bits wide, 32 lines deep)",
         "would_replace": "the bit and macro counts, which are geometry and not silicon",
         "present": False},
        {"number": "DRC and LVS clean",
         "needs": "klayout or magic for DRC, netgen for LVS, on a layout that does not exist",
         "would_replace": "nothing: there is no layout to check",
         "present": False},
        {"number": "clock tree, IR drop, packaging, yield",
         "needs": "a full physical design flow",
         "would_replace": "nothing: none of it is modelled here and none is claimed",
         "present": False},
    ]

    # phase 16 puts real place and route behind four of these gaps. A gap is only
    # closed to the extent the routed run closes it, so each entry keeps its caveat.
    if p16 and p16.get("routed_count"):
        routed = [b for b in p16["blocks"] if b.get("status") == "routed"]
        covered = {
            "post-route clock and critical path": (
                f"{len(routed)} blocks placed, clock tree built and routed on met1..met5; "
                "timing after the wires exist, at " +
                ", ".join(f"{b['name']} {b.get('worst_slack_ns')} ns" for b in routed) +
                ". The RCs are set_wire_rc estimates, not RCX extraction, and no block "
                "reached GDS because this toolchain has no layout writer"),
            "dynamic and static power": (
                "OpenSTA vectorless power per block (default activity, real clock tree), "
                "which is an estimate with an assumption, not a measured current"),
            "DRC and LVS clean": (
                "TritonRoute reports its own DRC per block; LVS still needs netgen and a "
                "layout, so half of this gap stays open"),
        }
        for m in missing:
            if m["number"] in covered:
                m["present"] = True
                m["closed_by"] = "phase 16, partially"
                m["note"] = covered[m["number"]]

    report = {
        "phase": 15,
        "milestone": "M8",
        "what": "the physical milestone, answered honestly",
        "tools_present": found,
        "measured": measured,
        "not_measured": missing,
        "rule": "a number appears in the documents with its tier; where no tool exists the "
                "number is absent and the gap is listed here instead",
        "die_area_claim": None,
        "die_area_note": "no die area is claimed anywhere: mapped logic area is what exists, "
                         "and calling it chip area would be the exact error this file exists "
                         "to prevent",
    }
    out = os.path.join(ROOT, "reports", "phase15_physical.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")

    print("  measured here, with tiers")
    for k, v in measured.items():
        print(f"    {k:26s} {v['tier']:8s} {v['source']}")
    print("  not measured here, and what it would take")
    for m in missing:
        flag = "available" if m["present"] else "absent"
        print(f"    {m['number']:34s} {flag:9s} needs {m['needs']}")
    print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
