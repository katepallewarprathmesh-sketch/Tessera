"""Corner STA on the routed geometry: the same DEF, timed at tt, ss and ff.

`reports/phase16_pnr.json` times each block once, at tt, with global-route parasitics. One corner
is not a signoff, and `reports/corner_sta.json` measures the ss/tt ratio pre-layout, on a mapped
netlist with an ideal clock and no wires. This stage closes the gap between the two: it reads the
routed DEF that the place and route stage already wrote, extracts wire RC from the *actual routed
wires* with OpenRCX, and times that one geometry at each corner. Nothing is re-mapped, re-placed or
re-routed, so the only difference between the rows of a block is the process corner.

What the numbers are: post-route slack with extracted parasitics, a propagated clock from the real
clock tree, and the input/output delays the route stage specified. The target clock for each block
is the one it was routed at, so the numbers are comparable with the tt figure in the PnR report;
for a block whose tt slack is positive, the achievable period is `period - slack`.

What they are not: signoff. There is no crosstalk, no derate, no clock uncertainty margin beyond
the liberty's own setup/hold, and one RC corner (nom for tt, max for ss, min for FF) rather than a
corner for every combination. It is a measurement of this design, at three corners, on the geometry
it will be fabricated from.

    python3 experiments/routed_sta.py                  every routed block
    python3 experiments/routed_sta.py --only probe_n2
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.expanduser("~/.cache/pnr")
OUT = os.path.join(ROOT, "reports", "routed_sta.json")
TCL = os.path.join(ROOT, "physical", "sta_corner.tcl")

# corner name -> (liberty, OpenRCX rules). The RC corner is chosen to match the process corner
# the way a signoff deck would: slow silicon with the maximum RC, fast silicon with the minimum.
CORNERS = {
    "tt": ("sky130_fd_sc_hd__tt_025C_1v80.lib", "rules.openrcx.sky130A.nom.spef_extractor"),
    "ss": ("sky130_fd_sc_hd__ss_n40C_1v60.lib", "rules.openrcx.sky130A.max.spef_extractor"),
    "ff": ("sky130_fd_sc_hd__ff_n40C_1v95.lib", "rules.openrcx.sky130A.min.spef_extractor"),
}


def find_tools() -> dict:
    pdk = os.environ.get("TESSERA_PDK",
                         os.path.expanduser("~/.cache/mamba/envs/pnr/share/pdk/sky130A"))
    or_bin = os.environ.get("TESSERA_OPENROAD",
                            os.path.expanduser("~/.cache/mamba/envs/pnr/bin/openroad"))
    libdir = os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lib")
    rcxdir = os.path.join(pdk, "libs.tech/openlane")
    libs = {k: os.path.join(libdir, v[0]) for k, v in CORNERS.items()}
    rcx = {k: os.path.join(rcxdir, v[1]) for k, v in CORNERS.items()}
    missing = [p for p in [or_bin, *libs.values(), *rcx.values()] if not os.path.exists(p)]
    return {
        "openroad": or_bin,
        "pdk": pdk,
        "lef_tech": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef"),
        "lef_cells": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef"),
        "libs": libs, "rcx": rcx, "missing": missing, "ok": not missing,
    }


def parse(log: str) -> dict:
    """Worst clocked slack and the parasitics model the run actually used.

    The worst group of all is usually the asynchronous reset's recovery group, which the route
    stage false-paths; it is parsed and kept separately rather than folded into the clock number.
    """
    groups = {}
    for block in log.split("Startpoint:")[1:]:
        gm = re.search(r"Path Group:\s*(\S+)", block)
        sm = re.search(r"(-?\d+\.\d+)\s+slack \((?:MET|VIOLATED)\)", block)
        if gm and sm:
            g, v = gm.group(1), float(sm.group(1))
            groups[g] = min(v, groups.get(g, v))
    clocked = {k: v for k, v in groups.items() if k != "async_default"}
    out = {"slack_by_group_ns": {k: round(v, 4) for k, v in groups.items()},
           "worst_slack_ns": round(min(clocked.values()), 4) if clocked else None,
           "async_group_slack_ns": groups.get("async_default")}
    m = re.search(r"PARASITICS (extracted from the routed geometry|fell back[^\n]*)", log)
    out["parasitics"] = m.group(1) if m else "not reported"
    return out


def one(design: str, period: float, t: dict) -> dict:
    work = os.path.join(BUILD, design)
    def_path = os.path.join(work, f"{design}.routed.def")
    rec = {"name": design, "period_ns": period, "routed_def": def_path,
           "def_bytes": os.path.getsize(def_path) if os.path.exists(def_path) else 0,
           "corners": {}}
    if not rec["def_bytes"]:
        rec["status"] = "no routed DEF on disk: run experiments/phase16_pnr.py --only " + design
        return rec
    for corner in CORNERS:
        env = dict(os.environ)
        env.update({
            "DESIGN": design, "OUT": work, "PERIOD_NS": str(period),
            "LEF_TECH": t["lef_tech"], "LEF_CELLS": t["lef_cells"],
            "LIB": t["libs"][corner], "RCX": t["rcx"][corner],
            "EXT_NAME": {"tt": "nom", "ss": "max", "ff": "min"}[corner],
        })
        log_path = os.path.join(work, f"sta_{corner}.log")
        t0 = time.time()
        with open(log_path, "w", encoding="utf-8") as fh:
            try:
                rc = subprocess.run([t["openroad"], "-no_init", "-exit", TCL],
                                    env=env, stdout=fh, stderr=subprocess.STDOUT,
                                    timeout=1800).returncode
            except subprocess.TimeoutExpired:
                rc = -9
        with open(log_path, encoding="utf-8") as fh:
            log = fh.read()
        row = parse(log)
        row["rc"] = rc
        row["seconds"] = round(time.time() - t0, 1)
        for bad in ("ERROR", "Error:"):
            if bad in log and row["worst_slack_ns"] is None:
                row["error"] = next(l for l in log.splitlines() if bad in l)[:160]
        if row["worst_slack_ns"] is not None:
            path_ns = period - row["worst_slack_ns"]
            row["critical_path_ns"] = round(path_ns, 4)
            row["closes_at_mhz"] = round(1000.0 / path_ns, 1) if path_ns > 0 else None
        rec["corners"][corner] = row
    tt = rec["corners"].get("tt", {}).get("critical_path_ns")
    for corner in ("ss", "ff"):
        c = rec["corners"].get(corner, {})
        if tt and c.get("critical_path_ns"):
            c["path_ratio_vs_tt"] = round(c["critical_path_ns"] / tt, 3)
    rec["status"] = "timed" if tt else "not timed"
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="time the routed DEF at tt, ss and ff")
    ap.add_argument("--only", help="one block name, or a comma separated list")
    ap.add_argument("--list", action="store_true", help="what can be timed")
    a = ap.parse_args(argv)

    t = find_tools()
    if not t["ok"]:
        print("missing: " + ", ".join(t["missing"]), file=sys.stderr)
        return 1

    with open(os.path.join(ROOT, "reports", "phase16_pnr.json"), encoding="utf-8") as fh:
        pnr = json.load(fh)
    routed = [b for b in pnr["blocks"] if b.get("status") == "routed"]
    if a.list:
        for b in routed:
            print(f"  {b['name']:16s} routed at {b['period_ns']} ns, "
                  f"tt slack {b.get('worst_slack_ns')} ns")
        return 0

    only = set(a.only.split(",")) if a.only else None
    rows = []
    for b in routed:
        if only and b["name"] not in only:
            continue
        print(f"  {b['name']}: tt, ss, ff on the routed DEF", flush=True)
        rec = one(b["name"], float(b["period_ns"]), t)
        rows.append(rec)
        if rec["status"] == "timed":
            c = rec["corners"]
            print(f"    {c['tt']['closes_at_mhz']:>7.1f} MHz tt  "
                  f"{c['ss']['closes_at_mhz']:>7.1f} ss  {c['ff']['closes_at_mhz']:>7.1f} ff  "
                  f"(ss/tt {c['ss'].get('path_ratio_vs_tt')})  {rec['corners']['tt']['seconds']} s")
        else:
            print(f"    {rec['status']}")

    # `--only` must not drop the blocks it did not re-time: the same mistake the PnR driver made
    # once, where a one block run replaced the whole report.
    if only and os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as fh:
                previous = json.load(fh)
            keep = [b for b in previous.get("blocks", []) if b.get("name") not in only]
            merged = {b["name"]: b for b in keep + rows}
            order = [b["name"] for b in routed]
            rows = [merged[n] for n in order if n in merged] + \
                   [b for n, b in merged.items() if n not in order]
        except (OSError, ValueError, KeyError):
            pass

    ratios = [r["corners"]["ss"]["path_ratio_vs_tt"] for r in rows
              if r["corners"].get("ss", {}).get("path_ratio_vs_tt")]
    ratios_sorted = sorted(ratios)
    report = {
        "what": "corner STA on the routed DEF: wire RC extracted from the routed geometry with "
                "OpenRCX, one propagated clock tree, the three process corners",
        "tier": "sta",
        "tool": {"openroad": t["openroad"], "pdk": t["pdk"]},
        "method": {
            "geometry": "the DEF written by experiments/phase16_pnr.py, unmodified",
            "parasitics": "OpenRCX pattern rules: nom for tt, max for ss, min for ff",
            "clock": "propagated from the routed clock tree; no clock uncertainty added",
            "target": "each block's routed period, so the rows are comparable with the PnR report",
            "fmax": "1000 / (period - worst clocked slack), an ideal-period extrapolation",
        },
        "caveats": {
            "not_signoff": "no crosstalk, no OCV derate, no on-chip variation margin, one RC "
                           "corner per process corner",
            "power": "not re-measured here; activity-annotated power is a separate open gap",
            "pdn": "the DEF has no power grid or tap cells, so these are signal-path numbers",
        },
        "blocks": rows,
        "reported_slack": "worst clocked slack per corner; the async reset recovery group is kept "
                          "separately and false pathed by both the route stage and this one",
        "summary": {
            "blocks_timed": sum(1 for r in rows if r["status"] == "timed"),
            "ss_over_tt_path_ratio": {
                "min": ratios_sorted[0] if ratios_sorted else None,
                "median": ratios_sorted[len(ratios_sorted) // 2] if ratios_sorted else None,
                "max": ratios_sorted[-1] if ratios_sorted else None,
                "n": len(ratios_sorted),
            },
        },
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"  {report['summary']['blocks_timed']} of {len(rows)} blocks timed, wrote "
          f"{os.path.relpath(OUT, ROOT)}")
    return 0 if report["summary"]["blocks_timed"] == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
