"""Gate level against RTL: does the netlist that got routed still do the same thing?

Place and route is a physical transformation, but the netlist handed to it came from yosys,
and a bit exactness claim is only worth something if it survives that step. This runs the
sky130 behavioural models of the standard cells against the RTL they were mapped from, with
random stimulus, and compares every output on every clock edge.

    python3 physical/gate_equiv.py mac_pe --cycles 2000

The two modules are given different names in one testbench, so the comparison is a single
simulation of both rather than two runs compared by eye.
"""

from __future__ import annotations

import argparse
import os
import random
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PDK = os.environ.get("TESSERA_PDK",
                     os.path.expanduser("~/.cache/mamba/envs/pnr/share/pdk/sky130A"))
BUILD = os.path.expanduser("~/.cache/pnr")
IVERILOG = os.environ.get("TESSERA_IVERILOG", "iverilog")


def ports(path: str) -> tuple:
    """(inputs, outputs) as (name, width) from a yosys netlist."""
    text = open(path, encoding="utf-8").read()
    head = re.search(r"module\s+\w+\s*\((.*?)\);(.*?)(?=\n\s*(?:sky130|assign|endmodule))",
                     text, re.S)
    body = head.group(2)
    widths = {}
    for m in re.finditer(r"\b(input|output)\s*(?:\[(\d+):(\d+)\])?\s*(\w+)\s*;", body):
        kind, hi, lo, name = m.group(1), m.group(2), m.group(3), m.group(4)
        w = (int(hi) - int(lo) + 1) if hi is not None else 1
        widths[name] = (kind, w)
    ins = [(n, w) for n, (k, w) in widths.items() if k == "input"]
    outs = [(n, w) for n, (k, w) in widths.items() if k == "output"]
    return ins, outs


def run(block: str, cycles: int = 2000, seed: int = 7) -> dict:
    work = os.path.join(BUILD, block)
    netlist = os.path.join(work, "netlist.v")
    # chip/rtl holds the hand written blocks; chip/probe holds the one design built to be
    # fabricated, and leaving it out made its equivalence run fail to elaborate
    rtl_files = []
    for d in ("chip/rtl", "chip/probe"):
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            rtl_files += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith(".v")]
    if not os.path.exists(netlist):
        return {"ok": False, "reason": "no netlist; run make pnr first"}

    ins, outs = ports(netlist)
    # The shuttle convention names the clock clk_i and the reset rst_n_i; the rest of the
    # repository uses clk and rst_n. A block named with the shuttle convention is still a
    # block, and refusing to check it would have left the one design built for fabrication
    # without the check that matters most for fabrication.
    clock = next((n for n in ("clk", "clk_i") if any(n == x for x, _ in ins)), None)
    reset = next((n for n in ("rst_n", "rst_n_i") if any(n == x for x, _ in ins)), None)
    if clock is None:
        return {"ok": False, "reason": "no clock in this block"}

    gate = os.path.join(work, f"{block}_gate.v")
    text = open(netlist, encoding="utf-8").read()
    text = re.sub(r"\bmodule\s+" + re.escape(block) + r"\b", f"module {block}_gate", text, count=1)
    open(gate, "w", encoding="utf-8").write(text)

    rnd = random.Random(seed)
    lines = ["`timescale 1ns/1ps", "module tb_equiv;",
             "  reg clk = 0; reg rst_n = 0;",
             "  always #5 clk = ~clk;"]
    for name, w in ins:
        if name in (clock, reset):
            continue
        lines.append(f"  reg [{w-1}:0] {name} = 0;" if w > 1 else f"  reg {name} = 0;")
    for name, w in outs:
        lines.append(f"  wire [{w-1}:0] rtl_{name};" if w > 1 else f"  wire rtl_{name};")
        lines.append(f"  wire [{w-1}:0] gate_{name};" if w > 1 else f"  wire gate_{name};")
    conn = ", ".join([f".{clock}(clk)"] + ([f".{reset}(rst_n)"] if reset else []) +
                     [f".{n}({n})" for n, _ in ins if n not in (clock, reset)])
    lines.append(f"  {block} u_rtl({conn}, " +
                 ", ".join(f".{n}(rtl_{n})" for n, _ in outs) + ");")
    lines.append(f"  {block}_gate u_gate({conn}, " +
                 ", ".join(f".{n}(gate_{n})" for n, _ in outs) + ");")
    lines.append("  integer i, errors, checks;")
    lines.append("  initial begin")
    lines.append("    errors = 0; checks = 0;")
    lines.append("    #12 rst_n = 1;")
    lines.append(f"    for (i = 0; i < {cycles}; i = i + 1) begin")
    lines.append("      @(negedge clk);")
    for name, w in ins:
        if name in (clock, reset):
            continue
        lines.append(f"      {name} = $random;")
    lines.append("      @(posedge clk); #1; checks = checks + 1;")
    for name, w in outs:
        lines.append(f"      if (rtl_{name} !== gate_{name}) errors = errors + 1;")
    lines.append("    end")
    lines.append('    $display("EQUIV checks %0d errors %0d", checks, errors);')
    lines.append("    $finish; end")
    lines.append("endmodule")

    tb = os.path.join(work, "tb_equiv.v")
    open(tb, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    lib = os.path.join(PDK, "libs.ref/sky130_fd_sc_hd/verilog/primitives.v")
    cells = os.path.join(PDK, "libs.ref/sky130_fd_sc_hd/verilog/sky130_fd_sc_hd.v")
    vvp = os.path.join(work, "tb_equiv.vvp")
    cmd = [IVERILOG, "-g2012", "-o", vvp, tb, gate, cells, lib] + [f for f in rtl_files
                                                                   if f not in (gate, netlist)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        return {"ok": False, "reason": "compile failed", "log": p.stderr[-2000:]}
    r = subprocess.run(["vvp", vvp], capture_output=True, text=True)
    out = r.stdout
    m = re.search(r"EQUIV checks (\d+) errors (\d+)", out)
    if not m:
        return {"ok": False, "reason": "no result line", "log": out[-2000:]}
    checks, errors = int(m.group(1)), int(m.group(2))
    return {
        "ok": errors == 0,
        "block": block,
        "cycles": checks,
        "errors": errors,
        "inputs": [n for n, _ in ins],
        "outputs": [n for n, _ in outs],
        "note": "sky130 behavioural cell models, random stimulus, both modules in one "
                "simulation, every output compared on every edge",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("block")
    ap.add_argument("--cycles", type=int, default=2000)
    args = ap.parse_args(argv)
    res = run(args.block, args.cycles)
    if res.get("ok"):
        print(f"  {res['block']}: {res['cycles']} cycles, {res['errors']} mismatches")
        return 0
    print(f"  {res['block']}: {res.get('reason')}")
    if res.get("log"):
        print(res["log"])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
