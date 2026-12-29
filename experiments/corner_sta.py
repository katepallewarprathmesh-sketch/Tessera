"""Corner STA: what the slow corner does to the number a die would be clocked at.

The physical reports are tt-only, which is one corner and not a signoff. This stage maps each
block to sky130 cells against the tt liberty -- the same mapping `physical/synth.tcl` uses,
because a corner sweep over a different netlist would be a different design -- and then times
that one netlist at tt, ss and ff.

What the number is, exactly: a **pre-layout** slack. Ideal clock, no wire RC, no input or
output delay. So the absolute frequency here is not a clock the chip will run at, and this file
does not report it as one. What the sweep measures is the *ratio* between corners: how much
slower the same logic is at the slow corner than at the typical one.

That ratio is the useful part. It is what decides whether a die's clock target may be set from
a tt number (it may not) and it is why reports/phase16_pnr.json being tt-only is a listed gap
rather than a small one. The routed slow-corner number stays UNMEASURED until the flow can
place and route at ss, which needs a bigger machine than the one this runs on.

    python3 experiments/corner_sta.py              every routable block
    python3 experiments/corner_sta.py --only mac_pe
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "corner_sta.json")

PERIOD_NS = 5.0
CORNERS = {
    "tt_025C_1v80": "sky130_fd_sc_hd__tt_025C_1v80.lib",
    "ss_n40C_1v60": "sky130_fd_sc_hd__ss_n40C_1v60.lib",
    "ff_n40C_1v95": "sky130_fd_sc_hd__ff_n40C_1v95.lib",
}


def toolchain() -> dict:
    """yosys, sta and the sky130A liberty files. The PDK and OpenROAD live outside the repo."""
    suite = os.path.expanduser("~/.cache/eda/oss-cad-suite/bin")
    env = os.path.expanduser("~/.cache/mamba/envs/pnr")
    pdk = os.path.join(env, "share/pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib")
    yosys = shutil.which("yosys") or (os.path.join(suite, "yosys") if os.path.isdir(suite) else None)
    sta = shutil.which("sta") or (os.path.join(env, "bin/sta") if os.path.isdir(os.path.join(env, "bin")) else None)
    libs = {k: os.path.join(pdk, v) for k, v in CORNERS.items()}
    missing = [k for k, v in libs.items() if not os.path.exists(v)]
    return {"yosys": yosys, "sta": sta, "libs": libs, "pdk": pdk,
            "ok": bool(yosys and sta and not missing), "missing_libs": missing}


def run(cmd: list, env: dict | None = None, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)


def one_block(name: str, sources: list, t: dict, work: str) -> dict:
    net = os.path.join(work, f"{name}.v")
    env = dict(os.environ)
    env.update({
        "PATH": os.path.dirname(t["yosys"]) + os.pathsep + env.get("PATH", ""),
        "TOP": name,
        "RTL_FILES": " ".join(os.path.join(ROOT, s) for s in sources),
        "LIB": t["libs"]["tt_025C_1v80"],
        "NETLIST": net,
        "PERIOD_PS": str(int(PERIOD_NS * 1000)),
        "CONSTR": os.path.join(ROOT, "physical/dont_use.txt"),
    })
    t0 = time.time()
    r = run([t["yosys"], "-q", "-c", os.path.join(ROOT, "physical/synth.tcl")], env)
    rec = {"name": name, "sources": sources, "synth_seconds": round(time.time() - t0, 1),
           "corners": {}}
    if not os.path.exists(net):
        rec["status"] = "synth failed"
        rec["why"] = (r.stdout or r.stderr or "")[-400:]
        return rec
    # the OpenROAD verilog reader rejects the signed keyword; the netlist is the same circuit
    with open(net, encoding="utf-8") as fh:
        txt = fh.read()
    with open(net, "w", encoding="utf-8") as fh:
        fh.write(txt.replace(" signed ", " "))

    for corner, lib in t["libs"].items():
        tcl = os.path.join(work, f"{name}_{corner}.tcl")
        with open(tcl, "w", encoding="utf-8") as fh:
            fh.write(f"read_liberty {lib}\nread_verilog {net}\nlink_design {name}\n"
                     f"create_clock -name clk -period {PERIOD_NS} [get_ports clk]\n"
                     "report_worst_slack -max\n")
        s = run([t["sta"], "-no_init", "-exit", tcl])
        blob = (s.stdout or "") + (s.stderr or "")
        m = re.search(r"worst slack\s+(-?[\d.]+)", blob)
        if not m:
            rec["corners"][corner] = {"status": "no slack", "why": blob[-300:]}
            continue
        slack = float(m.group(1))
        period = PERIOD_NS - slack
        rec["corners"][corner] = {
            "slack_ns": slack,
            "fmax_mhz_prelayout": round(1000.0 / period, 1) if period > 0 else None,
        }

    tt = rec["corners"].get("tt_025C_1v80", {}).get("fmax_mhz_prelayout")
    ss = rec["corners"].get("ss_n40C_1v60", {}).get("fmax_mhz_prelayout")
    ff = rec["corners"].get("ff_n40C_1v95", {}).get("fmax_mhz_prelayout")
    rec["ss_over_tt"] = round(ss / tt, 3) if tt and ss else None
    rec["ff_over_tt"] = round(ff / tt, 3) if tt and ff else None
    rec["routed"] = False
    rec["status"] = "timed at three corners" if ss and tt and ff else "incomplete"
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", action="append")
    args = ap.parse_args()

    t = toolchain()
    if not t["ok"]:
        print(f"missing: yosys={t['yosys']} sta={t['sta']} libs={t['missing_libs']}", file=sys.stderr)
        return 1

    pnr = json.load(open(os.path.join(ROOT, "reports", "phase16_pnr.json"), encoding="utf-8"))
    # every block with sources, routed or not: a block that failed to route still has a netlist
    # and a ratio, and the ratio is the measurement. Only the routed comparison is withheld.
    blocks = [b for b in pnr["blocks"] if b.get("sources")]
    if args.only:
        blocks = [b for b in blocks if b["name"] in args.only]
    # the array is deliberately last: mapping it is the largest job here and it did not route,
    # so it contributes a ratio and no routed comparison
    blocks.sort(key=lambda b: b["name"] != "systolic_array")

    rows = []
    with tempfile.TemporaryDirectory() as work:
        for b in blocks:
            rec = one_block(b["name"], b["sources"], t, work)
            rows.append(rec)
            c = rec.get("corners", {})
            print(f"  {rec['status']:24} {b['name']:16} "
                  f"tt {c.get('tt_025C_1v80', {}).get('fmax_mhz_prelayout')} "
                  f"ss {c.get('ss_n40C_1v60', {}).get('fmax_mhz_prelayout')} "
                  f"ff {c.get('ff_n40C_1v95', {}).get('fmax_mhz_prelayout')} "
                  f"ss/tt {rec.get('ss_over_tt')}")

    ratios = [r["ss_over_tt"] for r in rows if r.get("ss_over_tt")]
    report = {
        "what": "the slow corner's effect on mapped logic, three sky130A liberty corners",
        "tier": "sta",
        "caveat": ("pre-layout: ideal clock, no wire RC, no input or output delay. The absolute "
                   "frequencies here are not a clock this chip will run at and are not quoted as "
                   "one. The ratio between corners is the measurement; the routed slow-corner "
                   "number stays UNMEASURED until place and route can run at ss."),
        "rule": "one corner is not a signoff, and a tt number is not a clock target",
        "tool": {"yosys": t["yosys"], "sta": t["sta"], "pdk": t["pdk"]},
        "period_ns": PERIOD_NS,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "blocks": rows,
        "ratio_summary": {
            "blocks": len(ratios),
            "ss_over_tt_min": min(ratios) if ratios else None,
            "ss_over_tt_max": max(ratios) if ratios else None,
            "ss_over_tt_median": sorted(ratios)[len(ratios) // 2] if ratios else None,
        },
        "not_measured": [
            "routed slow corner: needs place and route at ss, which needs more memory than this box has",
            "wire RC at any corner: this OpenROAD build has no RCX",
            "hold: report_worst_slack -max only, min is a separate pass",
        ],
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    s = report["ratio_summary"]
    print(f"\nss/tt over {s['blocks']} blocks: min {s['ss_over_tt_min']} median "
          f"{s['ss_over_tt_median']} max {s['ss_over_tt_max']} -> {os.path.relpath(OUT, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
