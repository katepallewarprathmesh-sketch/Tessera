#!/usr/bin/env python3
"""Detect which EDA tools are actually present, and say so without optimism.

This exists because the project must never print a number it cannot attribute to
a tool that ran. Every report in this repository is tagged with a claim tier, and
the tiers this script enables are the tiers those reports may use.

    python3 tools/check_toolchain.py            # human readable
    python3 tools/check_toolchain.py --json     # machine readable

Search order for each tool: an explicit TESSERA_EDA_BIN, then PATH, then the
well known local install directories. A tool is reported present only when it
executes and prints a version, not when a file with that name exists.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Dict, List, Optional

SEARCH_DIRS = [
    os.environ.get("TESSERA_EDA_BIN", ""),
    # the OSS CAD Suite, which is where yosys, iverilog, verilator and sta come from
    "/home/user/.cache/eda/oss-cad-suite/bin",
    # the place and route environment: OpenROAD plus the sky130A PDK, installed with
    # micromamba from the litex-hub channel, outside the repository and not in PATH
    os.path.expanduser("~/.cache/mamba/envs/pnr/bin"),
    "/opt/oss-cad-suite/bin",
    "/usr/local/bin",
]

# tool -> (binary, version args, what its presence unlocks)
TOOLS = {
    "iverilog": ("iverilog", ["-V"], "RTL simulation: cycle counts and bit exact outputs"),
    "vvp": ("vvp", ["-V"], "RTL simulation: runs the compiled testbench"),
    "verilator": ("verilator", ["--version"], "RTL simulation, lint, and C++ model export"),
    "yosys": ("yosys", ["-V"], "synthesis: technology independent cell counts and area with a liberty"),
    "sta": ("sta", ["-version"], "static timing: nanoseconds, which cycles alone cannot give"),
    "openroad": ("openroad", ["-version"],
                 "placement, routing and post route timing, with a sky130A PDK beside it"),
}

TIERS = {
    "analytical": "produced by hardware/cycle_simulator.py, a wavefront closed form",
    "rtl": "produced by an Icarus Verilog simulation of the RTL in chip/rtl",
    "synthesized": "produced by Yosys synthesis, technology independent counts",
    "physical": "produced with a standard cell liberty, an area estimate and not a layout",
    "timing": "produced by a static timing tool, only if sta or openroad is present",
    "placed and routed": "produced by OpenROAD: a DEF that exists, DRC from TritonRoute, "
                         "and timing after the wires, with estimated RC",
}


def _which(binary: str) -> Optional[str]:
    for d in SEARCH_DIRS:
        if d and os.path.isdir(d):
            p = os.path.join(d, binary)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return shutil.which(binary)


def probe(binary: str, args: List[str]) -> Dict:
    path = _which(binary)
    if not path:
        return dict(present=False, path=None, version=None, error=None)
    try:
        out = subprocess.run([path, *args], capture_output=True, text=True, timeout=30)
        text = (out.stdout or "") + (out.stderr or "")
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        return dict(present=True, path=path, version=first[:120], error=None)
    except Exception as e:                      # a binary that will not run is absent
        return dict(present=False, path=path, version=None, error=str(e)[:120])


def detect() -> Dict:
    found = {name: probe(binary, args) for name, (binary, args, _) in TOOLS.items()}
    have_rtl = found["iverilog"]["present"] and found["vvp"]["present"]
    have_synth = found["yosys"]["present"]
    have_timing = found["sta"]["present"] or found["openroad"]["present"]
    have_pnr = found["openroad"]["present"]
    tiers = {
        "analytical": True,
        "rtl": have_rtl,
        "synthesized": have_synth,
        "physical": have_synth,      # needs a liberty as well, checked at synthesis time
        "timing": have_timing,
        "placed and routed": have_pnr,
    }
    return dict(tools=found, tiers=tiers,
                capabilities={k: TOOLS[k][2] for k in TOOLS},
                tiers_meaning=TIERS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None, help="write the JSON report here as well")
    args = ap.parse_args(argv)

    rep = detect()
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w") as f:
            json.dump(rep, f, indent=1)

    if args.json:
        print(json.dumps(rep, indent=1))
        return 0 if rep["tiers"]["rtl"] else 1

    print("EDA toolchain")
    print(f"  {'tool':10s} {'present':8s} version / path")
    for name, info in rep["tools"].items():
        if info["present"]:
            print(f"  {name:10s} {'yes':8s} {info['version']}")
            print(f"  {'':10s} {'':8s} {info['path']}")
        else:
            print(f"  {name:10s} {'no':8s} {info['error'] or 'not in PATH or the local install dirs'}")

    print("\nclaim tiers this machine can produce")
    for tier, ok in rep["tiers"].items():
        mark = "available" if ok else "UNAVAILABLE"
        print(f"  {tier:12s} {mark:12s} {TIERS[tier]}")
    if not rep["tiers"]["rtl"]:
        print("\n  no RTL simulation is possible here, so no result may be called RTL validated")
    if not rep["tiers"]["timing"]:
        print("  no static timing is possible here, so no nanosecond number may be quoted")
    print("\n  to install the open toolchain without root, put the OSS CAD Suite in one of "
          "these directories:\n    " + "\n    ".join(d for d in SEARCH_DIRS if d))
    return 0 if rep["tiers"]["rtl"] else 1


if __name__ == "__main__":
    sys.exit(main())
