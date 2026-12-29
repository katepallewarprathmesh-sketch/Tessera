"""Phase 16 / M8: real place and route, for every block that can be routed here.

This is the milestone that was previously answered with a list. A prebuilt OpenROAD and a
sky130A PDK are installed outside the repository (they are gigabytes; see docs/VERIFY.md),
and this driver runs the flow end to end for each block:

    yosys synth (sky130_fd_sc_hd, tt corner, timing driven against the target period)
    OpenROAD place: floorplan, global and detailed placement, clock tree, write DEF
    OpenROAD route: global route, detailed route, fillers, post-route timing and power

A number produced here is a routed number: a DEF with cells placed on legal sites, a clock
tree, real wires on met1..met5, and the timing after those wires exist. Two things it is
still not, and both are stated in the report rather than rounded away:

  parasitics   set_wire_rc against the routed topology, not an RCX field solve, because
               this OpenROAD build has no OpenRCX
  memories     the SRAM macros are blackboxes with no compiled geometry, so npu_top cannot
               be routed at all; the blocks here are the ones that are logic only

    python3 experiments/phase16_pnr.py                 every block
    python3 experiments/phase16_pnr.py --only dma_ctrl
    python3 experiments/phase16_pnr.py --list
    python3 experiments/phase16_pnr.py --stockholm     pretend everything worked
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
sys.path.insert(0, os.path.join(ROOT, "physical"))
import defview  # noqa: E402
import gate_equiv  # noqa: E402
import filter_liberty  # noqa: E402

BUILD = os.path.expanduser("~/.cache/pnr")

# block, rtl sources, clock period in ns, core utilisation target
BLOCKS = [
    ("zero_gate",     ["zero_gate.v"],                              5.0, 0.45),
    ("mac_pe",        ["mac_pe.v"],                                 5.0, 0.45),
    ("deep_acc",      ["deep_acc.v"],                               5.0, 0.45),
    ("skew_fifo",     ["skew_fifo.v"],                              5.0, 0.45),
    ("conv_window",   ["conv_window.v"],                            5.0, 0.45),
    ("requant_unit",  ["requant_unit.v"],                           5.0, 0.45),
    ("systolic_array", ["skew_fifo.v", "mac_pe.v", "systolic_array.v"], 8.0, 0.45),
    ("dma_ctrl",      ["dma_ctrl.v"],                               5.0, 0.45),
]

# blocks whose sources do not live in chip/rtl: the probe, which is the only thing here
# built to be fabricated rather than to be measured
PROBE_BLOCKS = [
    ("probe_n2", ["chip/probe/probe_n2.v", "chip/probe/bl_probe_ctrl.v",
                  "chip/probe/bl_probe.v", "chip/rtl/systolic_array.v",
                  "chip/rtl/mac_pe.v"], 20.0, 0.45),
]

# per block flow options: the probe is the one built to be fabricated, so it is the one that gets
# rails and tap cells even though the flow can do without them
# PDN=1 gives taps and a supply grid. It is not the shipped configuration: with this OpenROAD
# build the grid is built and check_power_grid passes, but the router cannot then access the cell
# pins (see docs/TAPEOUT.md), so the routed DEF stays signal-only and the grid artifact is produced
# separately. Flip this to {"probe_n2": {"PDN": "1"}} to reproduce the rails.
OPTIONS = {}

# the product block at a size this machine can route: same file, same law, N = 4
SMALL_BLOCKS = [
    ("systolic_n4", ["systolic_n4.v", "skew_fifo.v", "mac_pe.v", "systolic_array.v"], 8.0, 0.45),
]

NOT_HERE = [
    ("npu_top", "the SRAM macros have no LEF or LIB: no memory compiler, so the "
                "full chip has no geometry to place"),
    ("bank_buf_sram", "same: macro based memory"),
    ("act_mem_sram", "same: macro based memory"),
]


def find_tools() -> dict:
    pdk = os.environ.get("TESSERA_PDK",
                         os.path.expanduser("~/.cache/mamba/envs/pnr/share/pdk/sky130A"))
    or_bin = os.environ.get("TESSERA_OPENROAD",
                            os.path.expanduser("~/.cache/mamba/envs/pnr/bin/openroad"))
    yosys = os.environ.get("TESSERA_YOSYS", shutil.which("yosys") or "")
    if not yosys:
        for d in ("~/.cache/eda/oss-cad-suite/bin",):
            p = os.path.join(os.path.expanduser(d), "yosys")
            if os.path.isfile(p):
                yosys = p
    # the same filtered liberty for synthesis and for timing: abc cannot map into the
    # lpflow cells, and the timing pass reads the library the netlist was built against
    try:
        lib = filter_liberty.ensure(pdk)
    except OSError:
        lib = os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib")
    return {
        "pdk": pdk,
        "openroad": or_bin,
        "yosys": yosys,
        "lef_tech": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef"),
        "lef_cells": os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef"),
        "lib": lib,
    }


def have(t: dict) -> list:
    missing = [k for k in ("openroad", "yosys", "lef_tech", "lef_cells", "lib")
               if not os.path.exists(t[k])]
    return missing


def run(cmd: list, env: dict, log_path: str, timeout: int) -> tuple:
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8") as fh:
        try:
            p = subprocess.run(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT,
                               timeout=timeout)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = -9
    return rc, round(time.time() - t0, 1)


def parse_log(text: str, def_path: str) -> dict:
    out = {}
    m = re.search(r"Design area (\S+) u\^2 (\d+)% utilization", text)
    if m:
        out["area_um2"] = float(m.group(1))
        out["utilization_pct"] = int(m.group(2))
    # report_checks prints a block per path group; the reset recovery group is false
    # pathed, so the slack that counts is the one in the clocked group
    groups = {}
    for block in text.split("Startpoint:")[1:]:
        gm = re.search(r"Path Group:\s*(\S+)", block)
        sm = re.search(r"(-?\d+\.\d+)\s+slack \((?:MET|VIOLATED)\)", block)
        if gm and sm:
            g = gm.group(1)
            v = float(sm.group(1))
            groups[g] = min(v, groups.get(g, v))
    if groups:
        out["slack_by_group_ns"] = {k: round(v, 4) for k, v in groups.items()}
        clocked = {k: v for k, v in groups.items() if k != "async_default"}
        if clocked:
            out["worst_slack_ns"] = round(min(clocked.values()), 4)
        out["async_group_slack_ns"] = groups.get("async_default")
    # power grid evidence: the flow prints what it built, and a stage that is absent is absent
    m = re.search(r"STAGE taps (\d+) tap cells placed", text)
    if m:
        out["tap_cells"] = int(m.group(1))
    m = re.search(r"STAGE rails (\d+) (\d+) supply nets after PDN", text)
    if m:
        out["supply_nets"] = {"VPWR": int(m.group(1)), "VGND": int(m.group(2))}
    # antenna rule evidence. `check_antennas` runs twice: before detailed routing (which is where a
    # violation count is meaningless, because there is no wire yet) and after (which is the count
    # that matters). The global router keeps its own antenna count, and it is reported separately
    # because the two checkers disagreeing is information, not noise.
    ant = [int(v) for v in re.findall(r"Found (\d+) pin violations", text)]
    antn = re.findall(r"Found (\d+) net violations in (\d+) nets", text)
    grt = [int(v) for v in re.findall(r"Antenna violations: (\d+)", text)]
    if antn:
        out["antenna"] = {
            "nets_checked": int(antn[-1][1]),
            "violations_post_route": int(antn[-1][0]),
            "violations_pre_route": int(antn[0][0]) if len(antn) > 1 else None,
            "pins_post_route": ant[-1] if ant else None,
            "global_router_counts": grt or None,
            "diodes_inserted": len(re.findall(r"^\s+- ANTENNA_\d+", text, re.M)) or None,
            "note": "the pre-route count is zero because nothing is routed yet; the post-route "
                    "count is the one that matters and it is reported even when it is not zero",
        }
    m = re.search(r"STAGE cell_area \S+ um2, die (\S+) um", text)
    if m:
        out["die_side_um"] = round(float(m.group(1)), 2)
    # power table: the last "Total" row of the first table
    m = re.findall(r"^Total\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+100\.0%", text, re.M)
    if m:
        internal, switching, leakage, total = (float(v) for v in m[0])
        out["power_w"] = {"internal": internal, "switching": switching,
                          "leakage": leakage, "total": total}
    stages = {}
    for k, ok, bad in re.findall(r"STAGE (\w+) (?:done (\d+)ms|FAILED (.*))", text):
        stages[k] = {"done_ms": int(ok) if ok else None, "error": bad or None}
    out["stages"] = stages
    out["routed"] = "STAGE route done" in text
    out["timed"] = "STAGE timing done" in text
    if os.path.exists(def_path):
        st = defview.parse(def_path)
        out["hpwl_um"] = st["hpwl_um"]
        out["placed_cells"] = st["cells"]
        out["nets"] = st["nets"]
        out["die_um"] = st["die_um"]
    return out


def _src(path: str) -> str:
    """A source path as written in the block table, resolved against the repo root.

    Block table entries are relative to chip/rtl; the probe's are relative to the root, and
    a path that already contains a slash is taken as the latter.
    """
    return path if "/" in path else os.path.join("chip/rtl", path)


def one(name: str, sources: list, period: float, util: float, t: dict, cfg: dict) -> dict:
    work = os.path.join(BUILD, name)
    os.makedirs(work, exist_ok=True)
    netlist = os.path.join(work, "netlist.v")
    env = dict(os.environ)
    env.update({
        "PATH": os.path.dirname(t["yosys"]) + os.pathsep + env.get("PATH", ""),
        "DESIGN": name, "OUT": work,
        "LEF_TECH": t["lef_tech"], "LEF_CELLS": t["lef_cells"], "LIB": t["lib"],
        "NETLIST": netlist, "PERIOD_NS": str(period), "UTIL": str(util),
    })

    env.update(OPTIONS.get(name, {}))
    rec = {"name": name, "period_ns": period, "util_target": util,
           "sources": [_src(s) for s in sources], "options": OPTIONS.get(name, {})}

    # ---- synthesis, and strip the signed keyword the OpenROAD verilog reader rejects
    senv = dict(env)
    senv.update({
        "TOP": name, "RTL_FILES": " ".join(os.path.join(ROOT, _src(s)) for s in sources),
        "NETLIST": netlist, "PERIOD_PS": str(int(period * 1000)),
        "CONSTR": os.path.join(ROOT, "physical/dont_use.txt"),
    })
    rc, secs = run([t["yosys"], "-c", os.path.join(ROOT, "physical/synth.tcl")],
                   senv, os.path.join(work, "synth.log"), 900)
    rec["synth"] = {"rc": rc, "seconds": secs}
    with open(os.path.join(work, "synth.log"), encoding="utf-8") as fh:
        slog = fh.read()
    m = re.search(r"Chip area for module '\\\\?\w+':\s+(\S+)", slog)
    if not m:
        m = re.search(r"Chip area for module.*:\s+(\S+)", slog)
    rec["cell_area_um2"] = float(m.group(1)) if m else None
    # yosys stat -liberty does not print a total, so count the instances in the netlist
    try:
        with open(netlist, encoding="utf-8") as fh:
            rec["std_cells"] = len(re.findall(r"^\s+sky130_fd_sc_hd__\w+\s+\\?\w+", fh.read(), re.M))
    except OSError:
        rec["std_cells"] = None
    if rc != 0 or not rec["cell_area_um2"]:
        rec["status"] = "synth failed"
        return rec
    if os.path.exists(netlist):
        with open(netlist, encoding="utf-8") as fh:
            txt = fh.read()
        with open(netlist, "w", encoding="utf-8") as fh:
            fh.write(txt.replace(" signed ", " "))

    env["CELL_AREA"] = str(rec["cell_area_um2"])
    pnr = os.path.join(ROOT, "physical/pnr.tcl")

    # ---- place and clock tree, then route in a second process: this machine has about
    # 650 MB of headroom and the router is OOM killed if it inherits the placement state
    env["MODE"] = "place"
    rc_p, secs_p = run([t["openroad"], "-no_init", "-exit", pnr], env,
                       os.path.join(work, "place.log"), 1200)
    rec["place"] = {"rc": rc_p, "seconds": secs_p}
    if rc_p != 0 or not os.path.exists(os.path.join(work, f"{name}.placed.def")):
        rec["status"] = "place failed"
        return rec

    env["MODE"] = "route"
    rc_r, secs_r = run([t["openroad"], "-no_init", "-exit", pnr], env,
                       os.path.join(work, "route.log"), 1800)
    rec["route"] = {"rc": rc_r, "seconds": secs_r}
    with open(os.path.join(work, "route.log"), encoding="utf-8") as fh:
        rlog = fh.read()
    rec.update(parse_log(rlog, os.path.join(work, f"{name}.routed.def")))
    drc = os.path.join(work, "drc.rpt")
    rec["drc_violations"] = 0 if (os.path.exists(drc) and os.path.getsize(drc) == 0) else None
    if rec.get("worst_slack_ns") is not None:
        rec["fmax_mhz_estimate"] = round(1000.0 / (period - min(0.0, rec["worst_slack_ns"])), 1)
    rec["status"] = "routed" if rec.get("routed") else "route failed"
    rec["seconds_total"] = round(secs + secs_p + secs_r, 1)
    return rec


def derive(records: list) -> None:
    """Turn a measured slack into the two statements a reader actually wants.

    The routed netlist does not change when the clock period does, so the path that
    limits a block is (period - slack) and the frequency it closes at is the reciprocal.
    Saying "closes at" is therefore a claim about the routed critical path and not a
    second simulation.
    """
    for r in records:
        if r.get("worst_slack_ns") is None or not r.get("period_ns"):
            continue
        path = r["period_ns"] - r["worst_slack_ns"]
        r["critical_path_ns"] = round(path, 3)
        r["closes_at_mhz"] = round(1000.0 / path, 1) if path > 0 else None
        r["closes_at_target"] = r["worst_slack_ns"] >= 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="comma separated block names")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--equiv", action="store_true",
                    help="re-run the gate level equivalence on the routed netlists")
    ap.add_argument("--render", action="store_true",
                    help="draw the routed DEFs as SVG plans into docs/")
    args = ap.parse_args(argv)

    if args.list:
        for n, s, p, u in list(BLOCKS) + list(PROBE_BLOCKS):
            print(f"  {n:15s} {p} ns  {', '.join(s)}")
        for n, why in NOT_HERE:
            print(f"  {n:15s} not routable: {why}")
        return 0

    t = find_tools()
    missing = have(t)
    if missing:
        print("  the flow needs an OpenROAD and a sky130 PDK; missing:")
        for m in missing:
            print(f"    {m} = {t.get(m, '?')}")
        print("  see docs/VERIFY.md for the two installs (they live outside the repo)")
        return 2

    if args.equiv:
        path = os.path.join(ROOT, "reports", "phase16_pnr.json")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        for b in doc["blocks"]:
            if b.get("status") != "routed":
                continue
            b["gate_equiv"] = gate_equiv.run(b["name"], 1000)
            g = b["gate_equiv"]
            if g.get("ok"):
                print(f"  {b['name']:14s} {g['cycles']:5d} cycles {g['errors']} mismatches")
            else:
                print(f"  {b['name']:14s} not checked: {g.get('reason')}")
        ok = [b for b in doc["blocks"] if b.get("gate_equiv", {}).get("ok")]
        doc["gate_equiv_summary"] = {
            "blocks_checked": len(ok),
            "blocks_routed": doc["routed_count"],
            "cycles": sum(b["gate_equiv"]["cycles"] for b in ok),
            "mismatches": sum(b["gate_equiv"]["errors"] for b in ok),
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
        print(f"  {len(ok)} of {doc['routed_count']} routed netlists match their RTL")
        return 0

    if args.render:
        made = []
        for name, _srcs, _p, _u in list(BLOCKS) + list(PROBE_BLOCKS) + list(SMALL_BLOCKS):
            d = os.path.join(BUILD, name, f"{name}.routed.def")
            if not os.path.exists(d):
                continue
            out_svg = os.path.join(ROOT, "docs", f"plan_{name}.svg")
            with open(out_svg, "w", encoding="utf-8") as fh:
                fh.write(defview.render(d))
            made.append((name, os.path.getsize(out_svg)))
        for n, sz in made:
            print(f"  docs/plan_{n}.svg  {sz // 1024} KB")
        print(f"  {len(made)} plans drawn")
        return 0

    only = set(args.only.split(",")) if args.only else None
    records = []
    for name, sources, period, util in list(BLOCKS) + list(PROBE_BLOCKS) + list(SMALL_BLOCKS):
        if only and name not in only:
            continue
        print(f"  {name}: synth, place, route", flush=True)
        rec = one(name, sources, period, util, t, {})
        records.append(rec)
        if rec.get("status") == "routed":
            print(f"    routed  {rec['std_cells']} cells  {rec['area_um2']} um2  "
                  f"slack {rec.get('worst_slack_ns')} ns  {rec['seconds_total']} s")
        else:
            print(f"    {rec['status']}  {rec.get('place', {}).get('rc')}/"
                  f"{rec.get('route', {}).get('rc')}")

    derive(records)

    # `--only` must not destroy the blocks it did not re-run: the first time this report
    # was regenerated for one block, the other eight disappeared from it and the totals went
    # with them. Merge by name, keeping the order of the block table.
    out_path = os.path.join(ROOT, "reports", "phase16_pnr.json")
    if only and os.path.exists(out_path):
        try:
            with open(out_path, encoding="utf-8") as fh:
                previous = json.load(fh)
        except (OSError, ValueError):
            previous = {}
        keep = [b for b in previous.get("blocks", []) if b.get("name") not in only]
        order = [n for n, _s, _p, _u in list(BLOCKS) + list(PROBE_BLOCKS) + list(SMALL_BLOCKS)]
        merged = {(b.get("name")): b for b in keep + records}
        records = [merged[n] for n in order if n in merged] + \
                  [b for n, b in merged.items() if n not in order]

    routed = [r for r in records if r.get("status") == "routed"]
    report = {
        "phase": 16,
        "milestone": "M8",
        "what": "real place and route: DEF with legal placement, clock tree, routed wires",
        "tool": {"openroad": t["openroad"], "pdk": t["pdk"]},
        "flow": "yosys synth -> openroad place+cts -> openroad route, two processes because "
                "the router is OOM killed when it inherits placement memory",
        "blocks": records,
        "not_routable": [{"block": n, "why": w} for n, w in NOT_HERE],
        "routed_count": len(routed),
        "totals": {
            "std_cells": sum(r.get("std_cells") or 0 for r in routed),
            "area_um2": round(sum(r.get("area_um2") or 0 for r in routed), 1),
            "drc_violations": sum(r.get("drc_violations") or 0 for r in routed),
        },
        "caveats": {
            "parasitics": "the timing here is post route but the RCs come from "
                          "estimate_parasitics -global_routing, not a field solve. This "
                          "OpenROAD build does have OpenRCX: experiments/routed_sta.py "
                          "re-times the same DEF at tt, ss and ff with wire RC extracted "
                          "from the routed geometry, and that report is the one to quote",
            "power": "OpenSTA vectorless with the default activity assumption; the clock "
                     "network is real, the switching activity is not annotated from a VCD",
            "memories": "no macro LEF/LIB, so the memory blocks and npu_top are not here",
            "pdn": "no power distribution network and no tap cells: rails would need a "
                   "PDN grid and this flow does not place one, so the DEF is a signal "
                   "routing result and not a tapeout candidate",
        },
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    out = os.path.join(ROOT, "reports", "phase16_pnr.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"  {len(routed)} of {len(records)} blocks routed, wrote {out}")
    return 0 if len(routed) == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
