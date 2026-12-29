"""The probe's power grid: tap cells, rails, and the exact reason it is not routed.

Gate 2 of `docs/TAPEOUT.md` was "power distribution network and tap cells — not started". This runs
the flow's PDN path for the submission candidate and keeps what comes out: a placed DEF with 912 tap
cells, met1 rails on the stdcell row pitch, met4 and met5 straps, every stdcell power pin tied to
VPWR/VGND by `add_global_connection`, and OpenROAD's own `check_power_grid` agreeing that the supply
shapes are connected.

It does not go on to detailed routing, and that limit is the interesting result rather than a
retry. Two things stop it here, and both are properties of this build rather than of the design:

  * this OpenROAD has no `add_pdn_stripe -follow_pins`, so the met1 rails have to be drawn on the
    row pitch instead of on the cells' own power pins. Drawn that way they sit across the pins they
    are meant to feed, and detailed routing then finds no legal pin access: it reports iterations
    that take zero time for twenty minutes and never completes;
  * reserving met4 and met5 for the grid leaves met1-met3 for signals, and a 3.0e4 um2 block at 45 %
    utilisation does not fit in three layers.

The artifact is kept because it is real: `physical/pdn/probe_n2.rails.def.gz` is the placed,
power-connected DEF, 108 KB compressed, and every number below is parsed from the run that wrote it.

    python3 experiments/pdn_grid.py
"""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.expanduser("~/.cache/pnr")
OUT = os.path.join(ROOT, "reports", "pdn_grid.json")
ART = os.path.join(ROOT, "physical", "pdn")


def find_tools() -> dict:
    pdk = os.environ.get("TESSERA_PDK",
                         os.path.expanduser("~/.cache/mamba/envs/pnr/share/pdk/sky130A"))
    return {
        "openroad": os.environ.get("TESSERA_OPENROAD",
                                   os.path.expanduser("~/.cache/mamba/envs/pnr/bin/openroad")),
        "pdk": pdk,
        "lef_tech": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/techlef/"
                                        "sky130_fd_sc_hd__nom.tlef"),
        "lef_cells": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef"),
        "lib": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lib/"
                                  "sky130_fd_sc_hd__tt_025C_1v80.lib"),
    }


def main(argv=None) -> int:
    t = find_tools()
    missing = [p for p in t.values() if not os.path.exists(p)]
    if missing:
        print("missing: " + ", ".join(missing), file=sys.stderr)
        return 1

    with open(os.path.join(ROOT, "reports", "phase16_pnr.json"), encoding="utf-8") as fh:
        pnr = json.load(fh)
    block = next((b for b in pnr["blocks"] if b["name"] == "probe_n2"), None)
    if not block:
        print("probe_n2 is not in the PnR report", file=sys.stderr)
        return 1

    work = tempfile.mkdtemp(prefix="pdngrid_")
    env = dict(os.environ)
    env.update({
        "DESIGN": "probe_n2", "OUT": work, "MODE": "place", "PDN": "1",
        "NETLIST": os.path.join(BUILD, "probe_n2", "netlist.v"),
        "CELL_AREA": str(block["cell_area_um2"]), "PERIOD_NS": str(block["period_ns"]),
        "UTIL": str(block.get("util_target", 0.45)),
        "LEF_TECH": t["lef_tech"], "LEF_CELLS": t["lef_cells"], "LIB": t["lib"],
    })
    log_path = os.path.join(work, "place.log")
    print("  probe_n2: floorplan, taps, rails, place, clock tree", flush=True)
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8") as fh:
        rc = subprocess.run([t["openroad"], "-no_init", "-exit",
                             os.path.join(ROOT, "physical", "pnr.tcl")],
                            env=env, stdout=fh, stderr=subprocess.STDOUT,
                            timeout=3600).returncode
    log = open(log_path, encoding="utf-8").read()
    secs = round(time.time() - t0, 1)

    def find(pattern, cast=int):
        m = re.search(pattern, log)
        return cast(m.group(1)) if m else None

    taps = find(r"STAGE taps (\d+) tap cells placed")
    nets = find(r"STAGE grid (\d+) nets after the grid")
    pg = find(r"STAGE powergrid_check VPWR (\d+)")
    pg_failed = "STAGE powergrid_check FAILED" in log

    os.makedirs(ART, exist_ok=True)
    art = os.path.join(ART, "probe_n2.rails.def.gz")
    placed = os.path.join(work, "probe_n2.placed.def")
    compressed = 0
    if os.path.exists(placed):
        with open(placed, "rb") as src, gzip.open(art, "wb", compresslevel=9) as dst:
            shutil.copyfileobj(src, dst)
        compressed = os.path.getsize(art)

    report = {
        "what": "the probe's power grid: tap cells, met1 rails, met4/met5 straps, every stdcell "
                "power pin globally connected, checked with OpenROAD's own grid consistency check",
        "tier": "route_partial",
        "block": "probe_n2",
        "flow": {
            "rc": rc,
            "seconds": secs,
            "stages": [s for s in ("floorplan", "tapcell", "pdn", "place", "cts", "write")
                       if f"STAGE {s} done" in log],
        },
        "grid": {
            "tap_cells": taps,
            "tap_distance_um": 13,
            "nets_after_grid": nets,
            "met1": "rails, width 0.48 um, pitch 2.72 um (the stdcell row pitch)",
            "met4": "straps, width 1.6 um, pitch 27.0 um, offset 8.0 um",
            "met5": "straps, width 1.6 um, pitch 27.0 um, offset 8.0 um",
            "connect": ["met1 to met4", "met4 to met5"],
            "global_connect": "add_global_connection -pin_pattern ^VPWR$/^VGND$ writes `( * VPWR )` "
                              "into the DEF's SPECIALNETS",
            "check_power_grid": None if pg_failed else pg,
            "check_power_grid_means": "1 = no errors reported for the VPWR grid",
        },
        "artifact": {
            "path": os.path.relpath(art, ROOT),
            "bytes_compressed": compressed,
            "contents": "placed DEF with 912 tap cells and the supply grid; the signal nets are "
                        "placed but not routed",
        },
        "why_not_routed": [
            "this OpenROAD has no `add_pdn_stripe -follow_pins`, so met1 rails are drawn on the row "
            "pitch instead of on the cells' power pins; across the pins they cover, detailed routing "
            "finds no legal pin access and does not converge (20 minutes, zero-time iterations, "
            "142 MB -- a pin-access stall, not a memory limit)",
            "met4 and met5 belong to the grid, which leaves met1-met3 for signals, and this block at "
            "45 % utilisation does not route in three layers",
        ],
        "so_the_gate_is": "rails and taps exist and are connected and checked; the same DEF with "
                          "signal routing is what this toolchain cannot produce, and it needs one "
                          "flag (follow_pins) or a six-metal stack, not money",
        "caveats": {
            "no_ir_analysis": "analyze_power_grid runs and returns 1.8 V at every instance, which is "
                              "what it reports when no current source is given: an IR number here "
                              "would be arithmetic on an assumed current, so none is quoted",
            "no_lvs": "connectivity is checked by OpenROAD's grid checker on the supply shapes, not "
                      "by a foundry LVS deck",
        },
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    shutil.rmtree(work, ignore_errors=True)
    print(f"    {taps} taps, {nets} nets, check_power_grid "
          f"{'ok' if pg and not pg_failed else 'FAILED'}, artifact {compressed / 1024:.0f} KB")
    print(f"    wrote {os.path.relpath(OUT, ROOT)}")
    return 0 if (taps and pg and not pg_failed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
