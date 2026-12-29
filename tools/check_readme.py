#!/usr/bin/env python3
"""Every number on the front page is recomputed from the report that produced it.

The front page went stale twice in one week: a phase list that stopped at 13 while phase 16
was routed, and an area figure captioned "no placement, no routing" while nine blocks had
DEFs. Review did not catch either, because a reader cannot check a number they did not
produce. So the numbers the page is allowed to quote are declared here, in one table, each
pointing at the report it comes from, and this tool reconstructs the exact string the page
must contain. If the report moves, the page fails a check instead of quietly lying.

This does not prove the prose around a number. It proves the number.

    python3 tools/check_readme.py           human readable
    python3 tools/check_readme.py --quiet   one line, for the test suite
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "README.md")


def report(name: str) -> dict:
    with open(os.path.join(ROOT, "reports", name), "r", encoding="utf-8") as fh:
        return json.load(fh)


def block(name: str) -> dict:
    """One routed block out of phase16_pnr.json."""
    for b in report("phase16_pnr.json")["blocks"]:
        if b["name"] == name:
            return b
    raise SystemExit(f"phase16_pnr.json has no block called {name}")


def row(name: str) -> dict:
    """One memory configuration out of phase11_ppa.json."""
    for r in report("phase11_ppa.json")["rows"]:
        if r["name"] == name:
            return r
    raise SystemExit(f"phase11_ppa.json has no row called {name}")


def corner(name: str, corner_name: str) -> float:
    for b in report("routed_sta.json")["blocks"]:
        if b["name"] == name:
            return b["corners"][corner_name]["closes_at_mhz"]
    raise SystemExit(f"routed_sta.json has no block called {name}")


def tiles(which: str) -> dict:
    """One tile plan out of bl_probe_tiles.json, keyed by the array it was sized for."""
    want = {"n2": 2, "n4": 4, "n8": 8}[which]
    for c in report("bl_probe_tiles.json")["configurations"]:
        if c["n"] == want:
            return c
    raise SystemExit(f"bl_probe_tiles.json has no plan for N={want}")


def drawings() -> list[str]:
    return sorted(glob.glob(os.path.join(ROOT, "docs", "plan_*.svg")))


# --------------------------------------------------------------------------- claims
# (label, what the page must say, where the number comes from)
CLAIMS = [
    ("cycles for a batch of eight",
     lambda: "{:,.0f} cycles".format(report("phase14_network.json")["cycles_mean"]),
     "phase14_network.json cycles_mean"),
    ("cycles per digit",
     lambda: "{:,.0f} cycles".format(round(report("phase14_network.json")["cycles_mean"] / 8)),
     "phase14_network.json cycles_mean / 8"),
    ("accuracy on the held out digits",
     lambda: "{:.2f} %".format(report("phase14_network.json")["accuracy"]),
     "phase14_network.json accuracy"),
    ("the held out digit count",
     lambda: "{:,.0f} held out digits".format(report("phase14_network.json")["images"]),
     "phase14_network.json images"),
    ("accuracy over the whole 1,797 digit set, integer reference",
     lambda: "{:.2f} %".format(report("integer_reference.json")["acc_fixed_all"]),
     "integer_reference.json acc_fixed_all"),
    ("mapped logic area of the shipped build",
     lambda: "{:.3f} mm²".format(row("banked_double_wres_sram")["area_um2"] / 1e6),
     "phase11_ppa.json rows[banked_double_wres_sram].area_um2"),
    ("mapped area of the store that cannot be built",
     lambda: "{:.3f} mm²".format(row("register_file")["area_um2"] / 1e6),
     "phase11_ppa.json rows[register_file].area_um2"),
    ("cycles for the store that cannot be built",
     lambda: "{:,.0f} cycles".format(row("register_file")["cycles"]),
     "phase11_ppa.json rows[register_file].cycles"),
    ("the bill for banking it",
     lambda: "{:,.0f} cycles".format(row("banked_double_wres_sram")["cycles"]
                                     - row("register_file")["cycles"]),
     "phase11_ppa.json shipped cycles minus register file cycles"),
    ("streaming buffer storage, shipped build",
     lambda: "{:,.0f} bits".format(row("banked_double_wres_sram")["buffer_storage_bits"]),
     "phase11_ppa.json rows[banked_double_wres_sram].buffer_storage_bits"),
    ("mesh clock after pipelining",
     lambda: "{:.1f} MHz".format(report("phase12_pipeline.json")["gain"]["fmax_after_mhz"]),
     "phase12_pipeline.json gain.fmax_after_mhz"),
    ("stall cycles the wider fill does not remove",
     lambda: "{:,.0f} stall cycles".format(report("phase13_wider_fill.json")["configs"][0]["starve_mean"]),
     "phase13_wider_fill.json configs[0].starve_mean"),
    ("fill cycles the wider fill removes",
     lambda: "{:,.0f} fill cycles".format(report("phase13_wider_fill.json")["configs"][0]["fill_cycles_mean"]
                                          - report("phase13_wider_fill.json")["configs"][1]["fill_cycles_mean"]),
     "phase13_wider_fill.json fill_cycles_mean, one line minus two"),
    ("net cycles the wider fill removes",
     lambda: "{:,.0f} net cycles".format(report("phase13_wider_fill.json")["finding"]["cycles_saved_per_batch"]),
     "phase13_wider_fill.json finding.cycles_saved_per_batch"),
    ("mapping policy feasibility without the mask",
     lambda: "{:,.0f} %".format(100 * report("policy_reliability.json")["summary"]["32"]["policy_only"]["feasibility_rate"]),
     "policy_reliability.json summary.32.policy_only.feasibility_rate"),
    ("mapping policy feasibility with the mask",
     lambda: "{:,.0f} %".format(100 * report("policy_reliability.json")["summary"]["32"]["masked"]["feasibility_rate"]),
     "policy_reliability.json summary.32.masked.feasibility_rate"),
    ("time to read one digit at the routed clock",
     lambda: "{:.2f} µs".format(
         round(report("phase14_network.json")["cycles_mean"] / 8) / (block("probe_n2")["closes_at_mhz"] * 1e6) * 1e6),
     "cycles per digit / probe_n2.closes_at_mhz"),
    ("blocks with a routed DEF, of the blocks asked for",
     lambda: "{} of {} blocks".format(report("phase16_pnr.json")["routed_count"],
                                     len(report("phase16_pnr.json")["blocks"])),
     "phase16_pnr.json routed_count / blocks"),
    ("standard cells in all routed blocks",
     lambda: "{:,.0f} cells".format(report("phase16_pnr.json")["totals"]["std_cells"]),
     "phase16_pnr.json totals.std_cells"),
    ("metal area of all routed blocks",
     lambda: "{:,.0f} µm²".format(report("phase16_pnr.json")["totals"]["area_um2"]),
     "phase16_pnr.json totals.area_um2"),
    ("routing design rule violations, all blocks",
     lambda: "{:,.0f} DRC violations".format(report("phase16_pnr.json")["totals"]["drc_violations"]),
     "phase16_pnr.json totals.drc_violations"),
    ("cells in the probe",
     lambda: "{:,.0f} cells".format(block("probe_n2")["std_cells"]),
     "phase16_pnr.json probe_n2.std_cells"),
    ("the probe's routed area",
     lambda: "{:,.0f} µm²".format(block("probe_n2")["area_um2"]),
     "phase16_pnr.json probe_n2.area_um2"),
    ("the probe's die side",
     lambda: "{:.2f} µm".format(block("probe_n2")["die_um"][0]),
     "phase16_pnr.json probe_n2.die_um"),
    ("the clock the router closed at",
     lambda: "{:.1f} MHz".format(block("probe_n2")["closes_at_mhz"]),
     "phase16_pnr.json probe_n2.closes_at_mhz"),
    ("the probe at slow corner",
     lambda: "{:.1f} MHz".format(corner("probe_n2", "ss")),
     "routed_sta.json probe_n2 ss"),
    ("the probe at fast corner",
     lambda: "{:.1f} MHz".format(corner("probe_n2", "ff")),
     "routed_sta.json probe_n2 ff"),
    ("the slow corner cost, median over the nine",
     lambda: "{:.2f}×".format(report("routed_sta.json")["summary"]["ss_over_tt_path_ratio"]["median"]),
     "routed_sta.json summary.ss_over_tt_path_ratio.median"),
    ("antenna violations left on the routed probe",
     lambda: "{} antenna violations".format(block("probe_n2")["antenna"]["violations_post_route"]),
     "phase16_pnr.json probe_n2.antenna.violations_post_route"),
    ("routed netlists that match their RTL",
     lambda: "{} of {} routed netlists".format(
         report("phase16_pnr.json")["gate_equiv_summary"]["blocks_checked"],
         report("phase16_pnr.json")["gate_equiv_summary"]["blocks_routed"]),
     "phase16_pnr.json gate_equiv_summary"),
    ("cycles of equivalence simulation",
     lambda: "{:,.0f} cycles".format(report("phase16_pnr.json")["gate_equiv_summary"]["cycles"]),
     "phase16_pnr.json gate_equiv_summary.cycles"),
    ("mismatches found by equivalence",
     lambda: "{} mismatches".format(report("phase16_pnr.json")["gate_equiv_summary"]["mismatches"]),
     "phase16_pnr.json gate_equiv_summary.mismatches"),
    ("probe interface configurations that passed",
     lambda: "{} of {} configurations".format(report("bl_probe_ctrl.json")["passed"],
                                             report("bl_probe_ctrl.json")["passed"]
                                             + report("bl_probe_ctrl.json")["failed"]),
     "bl_probe_ctrl.json passed / passed+failed"),
    ("power on the routed probe, measured activity",
     lambda: "{:.2f} mW".format(report("activity_power.json")["power"]["annotated"]["total_w"] * 1e3),
     "activity_power.json power.annotated.total_w"),
    ("tap cells in the power grid",
     lambda: "{:,.0f} tap cells".format(report("pdn_grid.json")["grid"]["tap_cells"]),
     "pdn_grid.json grid.tap_cells"),
    ("lines swept lane by lane in the store's bench",
     lambda: "{:,.0f} lines swept".format(report("phase14_act_sram.json")["equivalence"]["lines_swept"]),
     "phase14_act_sram.json equivalence.lines_swept"),
    ("nets the antenna check looked at",
     lambda: "{:,.0f} nets".format(block("probe_n2")["antenna"]["nets_checked"]),
     "phase16_pnr.json probe_n2.antenna.nets_checked"),
    ("antenna diodes the router inserted",
     lambda: "{} diodes".format(block("probe_n2")["antenna"]["diodes_inserted"]),
     "phase16_pnr.json probe_n2.antenna.diodes_inserted"),
    ("tiles the probe would need",
     lambda: "{} tiles".format(tiles("n2")["tiles"]),
     "bl_probe_tiles.json configurations[n2].tiles"),
    ("the cheapest tile plan",
     lambda: "€{}".format(tiles("n2")["tiles_cost_eur"][0]),
     "bl_probe_tiles.json configurations[n2].tiles_cost_eur"),
    ("routing plans on the page",
     lambda: "{} plans".format(len(drawings())),
     "docs/plan_*.svg"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    text = open(PAGE, "r", encoding="utf-8").read()
    bad = []
    for label, needle, source in CLAIMS:
        want = needle()
        ok = want in text
        if not ok:
            bad.append((label, want, source))
        if not args.quiet:
            print(f"  {'ok  ' if ok else 'STALE'} {label:52s} {want:>22s}  <- {source}")

    if args.quiet:
        print(f"readme: {len(CLAIMS) - len(bad)}/{len(CLAIMS)} numbers match their reports")
    else:
        print()
        if bad:
            print(f"  {len(bad)} of {len(CLAIMS)} numbers on the front page do not match their report:")
            for label, want, source in bad:
                print(f"    - {label}: the page should say {want!r} ({source})")
        else:
            print(f"  all {len(CLAIMS)} numbers on the front page match the reports that produced them")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
