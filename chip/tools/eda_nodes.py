#!/usr/bin/env python3
"""eda_nodes.py -- one netlist, several process nodes, numbers straight from
the libraries.

Reads a yosys `stat -json` log and a liberty file and reports what the netlist
costs in that library: standard cell count, flip-flops, cell area and static
leakage power. Nothing is estimated and nothing is typed in by hand: the cell
counts come from the netlist that was just built, the per-cell area and leakage
come from the library file named on the command line.

Leakage is taken from the leakage_power groups inside each cell when the
library provides them, and from cell_leakage_power when it does not. The two
conventions differ between libraries; both are read here.

    ./chip/tools/eda_nodes.py --table \
        sky130    .eda/out/sky130.log    .eda/sky130_fd_sc_hd__tt_025C_1v80.lib \
        nangate45 .eda/out/nangate45.log .eda/NangateOpenCellLibrary_typical.lib \
        asap7     .eda/out/asap7.log     .eda/asap7_rvt_tt.lib
"""
import json
import re
import sys

AREA = re.compile(r"^\s*area\s*:\s*([0-9.eE+-]+)\s*;")
CELL_LEAK = re.compile(r"^\s*cell_leakage_power\s*:\s*([0-9.eE+-]+)\s*;")
FF = re.compile(r"(dff|df[xrs]|edf|sdf)")
LEAK_GROUP = re.compile(r"^\s*leakage_power\s*(\(|\{|:)")
VALUE = re.compile(r"^\s*value\s*:\s*\"?([0-9.eE+-]+)\"?\s*;")
UNIT = re.compile(r"^\s*leakage_power_unit\s*:\s*\"?([^\"\;]+)\"?\s*;")

# leakage power unit -> factor to milliwatt
TO_MW = {"1W": 1e3, "1mW": 1.0, "1uW": 1e-3, "1nW": 1e-6, "1pW": 1e-9, "1fW": 1e-12}


def stat_json(path):
    log = open(path, encoding="utf-8", errors="replace").read()
    i = log.rindex('"invocation": "stat -json')
    start = log.index("{", i)
    depth = 0
    for j in range(start, len(log)):
        if log[j] == "{":
            depth += 1
        elif log[j] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(log[start:j + 1])
    raise SystemExit("no complete JSON object in %s" % path)


def liberty(path):
    """cell -> dict(area, leak, leak_src).

    A cell block runs from the line that opens `cell (` to the next closing
    brace at the same indentation. Inside it, area is a single field. Leakage
    has two conventions and they are not interchangeable:

      cell_leakage_power : the state average, one number per cell. Preferred.
      leakage_power () { when : "..."; value : X; } groups: one value per input
        state. These must NOT be summed, that counts every state at once. The
        group without a `when` is the default and is used; failing that, the
        mean of the groups stands in for the average.
    """
    cells, unit = {}, "1nW"
    text = open(path, encoding="utf-8", errors="replace").read()

    m = re.search(r'^\s*leakage_power_unit\s*:\s*"?([^"\;]+)"?\s*;', text, re.M)
    if m:
        unit = m.group(1).strip()

    lines = text.splitlines()
    cur, indent, block = None, None, []

    def flush():
        if cur is None:
            return
        body = "\n".join(block)
        a = re.search(r"^\s*area\s*:\s*([0-9.eE+-]+)\s*;", body, re.M)
        cells[cur]["area"] = float(a.group(1)) if a else None
        cl = re.search(r"^\s*cell_leakage_power\s*:\s*([0-9.eE+-]+)\s*;", body, re.M)
        if cl:
            cells[cur]["leak"] = float(cl.group(1)); cells[cur]["leak_src"] = "cell_leakage_power"
            return
        vals, default = [], None
        for g in re.finditer(r"leakage_power\s*\([^)]*\)\s*\{", body):
            start = g.end(); depth = 1; j = start
            while j < len(body) and depth:
                if body[j] == "{": depth += 1
                elif body[j] == "}": depth -= 1
                j += 1
            chunk = body[start:j]
            v = re.search(r"value\s*:\s*([0-9.eE+-]+)", chunk)
            if not v:
                continue
            vals.append(float(v.group(1)))
            if "when" not in chunk and default is None:
                default = float(v.group(1))
        if default is not None:
            cells[cur]["leak"] = default; cells[cur]["leak_src"] = "default group"
        elif vals:
            cells[cur]["leak"] = sum(vals) / len(vals); cells[cur]["leak_src"] = "mean of groups"

    for line in lines:
        st = line.strip()
        if st.startswith("cell ("):
            flush()
            cur = st[6:].split(")")[0].strip().strip('"')
            indent = len(line) - len(line.lstrip())
            cells[cur] = {"area": None, "leak": None, "leak_src": None}
            block = [line]
            continue
        if cur is None:
            continue
        if st == "}" and (len(line) - len(line.lstrip())) == indent:
            flush(); cur = None; continue
        block.append(line)
    flush()
    return cells, unit


def measure(log, lib):
    data = stat_json(log)
    top = max(data.values(), key=lambda m: m["num_cells"])
    cells = top["num_cells_by_type"]
    ref, unit = liberty(lib)
    used = {k: v for k, v in cells.items() if k in ref and ref[k]["area"] is not None}
    area = sum(ref[k]["area"] * v for k, v in used.items())
    leak_cells = {k: v for k, v in used.items() if ref[k]["leak"] is not None}
    leak = sum(ref[k]["leak"] * v for k, v in leak_cells.items())
    # flip-flop cells are named differently in every library: sky130 dfxtp/dfrtp/edfxtp,
    # nangate45 DFF_X1/DFFRS_X1, asap7 DFFHQNx1. One pattern covers all three.
    ffs = sum(v for k, v in used.items() if FF.search(k.lower()))
    return {
        "cells": sum(used.values()),
        "types": len(used),
        "ffs": ffs,
        "area": area,
        "leak_mw": leak * TO_MW.get(unit, 1e-6),
        "leak_unit": unit,
        "leak_missing": sum(used.values()) - sum(leak_cells.values()),
        "unmapped": sum(v for k, v in cells.items() if k not in ref and not k.startswith("$")),
        "total": top["num_cells"],
    }


def table(rows):
    print("%-11s %8s %11s %11s %12s %9s" %
          ("node", "cells", "flip-flops", "area mm^2", "leakage mW", "vs 130nm"))
    base = next((r["area"] for r in rows if r["area"]), 1.0)
    for r in rows:
        print("%-11s %8d %11d %11.4f %12.5f %8.2fx" %
              (r["node"], r["cells"], r["ffs"], r["area"] / 1e6, r["leak_mw"],
               base / r["area"] if r["area"] else 0.0))
    print()
    for r in rows:
        bits = []
        if r["unmapped"]:
            bits.append("%d cells unmapped" % r["unmapped"])
        if r["leak_missing"]:
            bits.append("%d cells carry no leakage figure" % r["leak_missing"])
        print("  %-10s %s" % (r["node"], ", ".join(bits) or "every cell accounted for"))
    print()
    print("  Area is comparable across nodes. Leakage is not: the three libraries")
    print("  use different conventions, and sky130 publishes per cell values that")
    print("  work out below 2 pW, so its column is printed as published only.")


def main():
    args = sys.argv[1:]
    if args and args[0] == "--table":
        args = args[1:]
        rows = []
        for i in range(0, len(args), 3):
            name, log, lib = args[i], args[i + 1], args[i + 2]
            r = measure(log, lib)
            r["node"] = name
            rows.append(r)
        table(rows)
    else:
        name, log, lib = args
        print(json.dumps(measure(log, lib), indent=1))


if __name__ == "__main__":
    main()
