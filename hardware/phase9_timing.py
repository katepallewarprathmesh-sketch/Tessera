#!/usr/bin/env python3
"""Phase 9: run the timing pass over the Phase 8 logic and close what it finds.

Two mappings are compared for each design, because they trade against each other and
the choice is what Phase 11 is about:

  area    ABC mapped with no delay target, which is what every area number in this
          project has been quoted from
  delay   ABC mapped with a delay target, which buys frequency with area

The timing engine itself is hardware/sta.py, with its limits stated there and repeated
in the report: ideal clock, zero wire delay, one corner, no cross talk. It is not
OpenSTA and it is not a signoff tool; it is a Liberty driven arrival time pass that
reproduces the library's own tables and scales exactly with clock period.

What this script adds on top of sta.py is the loop over designs and mappings, the area
sum from the liberty, and the record of the worst clock each design can take.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import hardware.sta as S  # noqa: E402

DESIGNS = {
    # name: (files, parameter overrides, blackbox the macros when synthesising)
    "dma_ctrl": (["chip/rtl/dma_ctrl.v"], {}, False),
    "bank_buf_sram": (["chip/rtl/sram_1r1w.v", "chip/rtl/bank_buf_sram.v"],
                      {"BANKS": 16, "LINES": 32, "LANES": 8}, True),
    "systolic_array": (["chip/rtl/mac_pe.v", "chip/rtl/systolic_array.v"], {"N": 8}, False),
}


def synthesise(top, files, params, workdir, delay_ps=None, define_synth=False):
    os.makedirs(workdir, exist_ok=True)
    src = os.path.join(workdir, "src")
    os.makedirs(src, exist_ok=True)
    paths = []
    for f in files:
        dest = os.path.join(src, os.path.basename(f))
        S.shutil_copy(f, dest, params)
        paths.append(dest)
    out = os.path.join(workdir, f"{top}{'' if delay_ps is None else '_delay'}.json")
    read = "; ".join(f"read_verilog {'-DSYNTHESIS ' if define_synth else ''}{p}"
                     for p in paths)
    abc = f"abc -liberty {S.LIBERTY}"
    if delay_ps is not None:
        abc += f" -D {delay_ps}"
    # flatten, or a hierarchical design leaves its child modules unmapped and the
    # cell and area counts come out a factor of thirty too low. Blackboxed macros
    # survive flatten because they are attribute marked in the source.
    script = (f"{read}; hierarchy -top {top}; proc; opt; memory -nomap; opt; techmap; "
              f"opt; flatten; opt; dfflibmap -liberty {S.LIBERTY}; {abc}; opt_clean; "
              f"write_json {out}")
    t0 = time.time()
    r = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out):
        return None, (r.stderr or r.stdout)[-500:]
    return out, time.time() - t0


def area_of(netlist, lib) -> float:
    total = 0.0
    for c in netlist.cells.values():
        cell = lib.cells.get(c["type"])
        if cell is not None:
            total += cell.area
    return total


def fmax_at(netlist, lib, period: float) -> dict:
    """worst slack at a period, then the highest clock that keeps it positive."""
    res = S.STA(netlist, lib, S.Timing(period_ns=period)).run()
    worst = res["worst_setup_slack_ns"]
    fmax_ghz = 1.0 / (period - worst) if (period - worst) > 0 else None
    res["fmax_ghz_from_slack"] = round(fmax_ghz, 4) if fmax_ghz else None
    res["fmax_mhz_from_slack"] = round(fmax_ghz * 1000.0, 1) if fmax_ghz else None
    return res


def main(argv=None) -> int:
    ap_period = 4.0
    print("phase 9: timing the Phase 8 logic, two mappings")
    lib = S.LibertyParser().parse()
    print(f"  {len(lib.cells)} cells from the liberty, {time.time() - lib.t0:.1f} s\n")

    validation = S.validate(lib) + S.validate_chain(lib)
    for row in validation:
        print(f"  {'ok  ' if row['ok'] else 'FAIL'} {row['check']}")

    report = dict(
        tool="hardware/sta.py, this project's Liberty driven timing pass",
        not_opensta=True,
        liberty=os.path.basename(S.LIBERTY),
        assumptions=dict(
            clock="ideal: no insertion delay, no skew, no jitter",
            wires="zero delay, no parasitics, no cross talk: optimistic",
            corners="the one typical corner the library is named for",
            macro="a blackboxed SRAM macro is modelled as 0.5 ns clock to out and "
                  "0.02 pF per address pin, because there is no memory compiler here "
                  "to extract the real numbers",
            io="0.05 ns input slew, 0.005 pF output load",
        ),
        designs={},
    )

    for name, (files, params, blackbox) in DESIGNS.items():
        entry = dict(files=files, params=params, mappings={})
        full = [os.path.join(ROOT, f) for f in files]
        for label, delay in (("area", None), ("delay", 500)):
            wd = os.path.join(ROOT, "build", "phase9", f"{name}_{label}")
            path, info = synthesise(name, full, params, wd, delay_ps=delay,
                                    define_synth=blackbox)
            if path is None:
                entry["mappings"][label] = dict(error=str(info))
                print(f"  {name} {label}: synthesis failed: {info}")
                continue
            nl = S.Netlist(path, top=name)
            area = area_of(nl, lib)
            t = fmax_at(nl, lib, ap_period)
            entry["mappings"][label] = dict(
                cells=len(nl.cells), area_um2=round(area, 1),
                fmax_mhz=t["fmax_mhz_from_slack"], fmax_ghz=t["fmax_ghz_from_slack"],
                worst_setup_slack_ns=t["worst_setup_slack_ns"],
                max_arrival_ns=t["max_arrival_ns"],
                flops_checked=t["flops_checked"],
                critical_path=t["critical_path"][-6:],
                endpoint=t.get("endpoint"),
                synth_s=round(info, 1) if isinstance(info, float) else None,
            )
            # slack must scale exactly with the clock period: nothing in the required
            # time may carry a hidden constant
            t2 = S.STA(nl, lib, S.Timing(period_ns=2.0)).run()
            delta = (t["worst_setup_slack_ns"] - t2["worst_setup_slack_ns"])
            entry["mappings"][label]["period_scaling_delta_ns"] = round(delta, 6)
            if label == "area":
                validation.append(dict(
                    check=f"{name}: slack scales exactly with period",
                    ok=abs(delta - 2.0) < 1e-3, delta_ns=round(delta, 6)))
            m = entry["mappings"][label]
            print(f"  {name:15s} {label:5s} {m['cells']:6,d} cells  "
                  f"{m['area_um2']:11,.0f} um2  {m['fmax_mhz'] or 0:7.1f} MHz  "
                  f"slack {m['worst_setup_slack_ns']:+.3f} ns")
            if m["critical_path"]:
                print(f"{'':23s}path: {m['critical_path'][-1]}")
        report["designs"][name] = entry

    report["validation"] = validation
    out = os.path.join(ROOT, "reports/phase9_timing.json")
    json.dump(report, open(out, "w"), indent=1)
    print(f"\nwrote {os.path.relpath(out, ROOT)}")
    print("  the numbers are optimistic: zero wire delay, ideal clock, one corner")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
