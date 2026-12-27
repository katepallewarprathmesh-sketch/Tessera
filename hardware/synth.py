"""Synthesis, with technology independent counts kept separate from physical area.

Two different kinds of answer come out of Yosys and they must never be mixed.

Technology independent synthesis rewrites the design into generic cells: and, or,
xor, mux, adder, multiplier, flip flop. Those counts are exact and portable, and
they say how much logic a configuration needs. They are reported as cells.

Gate mapping against a standard cell library turns each generic cell into a real
library cell. This build of Yosys does not print a chip area line, so area is
summed here from the cell counts in the mapped netlist and the per cell area in
the liberty file. That is a transparent calculation, it names the library and the
corner, and it is called an estimate because there is no placement, no routing and
no timing behind it.

No frequency and no power is reported. There is no static timing tool in this
environment, so a nanosecond figure would be invented rather than measured.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.check_toolchain import _which, detect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RTL = os.path.join(ROOT, "chip", "rtl")
LIBERTY_DIRS = [os.environ.get("TESSERA_LIBERTY", ""), os.path.expanduser("~/.cache/pdk"), "/usr/share/pdk"]
LIBERTY_NAME = "sky130_hd.lib"
MESH_FILES = ["mac_pe.v", "systolic_array.v"]
TOP_FILES = ["mac_pe.v", "systolic_array.v", "zero_gate.v", "skew_fifo.v",
             "deep_acc.v", "requant_unit.v", "conv_window.v", "npu_top.v"]

_AREAS: Optional[Dict[str, float]] = None


def liberty_path() -> Optional[str]:
    for d in LIBERTY_DIRS:
        if d and os.path.isfile(os.path.join(d, LIBERTY_NAME)):
            return os.path.join(d, LIBERTY_NAME)
    return None


def liberty_areas() -> Dict[str, float]:
    """Per cell area in square micrometres, straight out of the liberty file."""
    global _AREAS
    if _AREAS is not None:
        return _AREAS
    path = liberty_path()
    areas: Dict[str, float] = {}
    if path:
        text = open(path, errors="ignore").read()
        # a cell body holds nested blocks such as leakage_power and timing arcs, so the
        # body is found by matching braces from the header instead of by a lazy regex
        for m in re.finditer(r'cell\s*\(\s*"?([\w.\[\]\\]+)"?\s*\)\s*\{', text):
            start = m.end() - 1
            depth, i = 0, start
            while i < len(text):
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            a = re.search(r"\barea\s*:\s*([0-9.]+)", text[start:i])
            if a:
                areas[m.group(1)] = float(a.group(1))
    _AREAS = areas
    return areas


def _prepare(workdir: str, files: List[str], params: Dict[str, int]) -> List[str]:
    """Copy the sources with the mesh parameters rewritten.

    chparam is broken in this Yosys build and a wrapper module would need the whole
    port list, so the parameter defaults are edited in a temporary copy. The files
    in chip/rtl are never modified.
    """
    out = []
    for f in files:
        src = open(os.path.join(RTL, f)).read()
        if f == "systolic_array.v":
            for k, v in params.items():
                src = re.sub(rf"parameter\s+integer\s+{k}\s*=\s*\d+",
                             f"parameter integer {k} = {v}", src)
        dst = os.path.join(workdir, f)
        open(dst, "w").write(src)
        out.append(dst)
    return out


def _run(script: str, workdir: str, files: List[str], params: Dict[str, int] = None) -> str:
    yosys = _which("yosys")
    if not yosys:
        raise RuntimeError("yosys is not available, so no synthesis can be claimed")
    paths = _prepare(workdir, files, params or {})
    read = "; ".join(f"read_verilog -sv {p}" for p in paths)
    out = subprocess.run([yosys, "-p", f"{read}; {script}"], capture_output=True,
                         text=True, cwd=workdir)
    text = out.stdout + out.stderr
    if "ERROR" in text:
        raise RuntimeError(text[text.index("ERROR"):][:400])
    return text


def _stat(text: str) -> Dict[str, int]:
    """Per cell counts from the last stat block. Yosys prints the count first."""
    counts: Dict[str, int] = {}
    for m in re.finditer(r"^\s+(\d+)\s+(\$?[\w\\\[\].]+)\s*$", text, re.M):
        n, name = int(m.group(1)), m.group(2)
        if name in ("wires", "wire", "ports", "port"):
            continue
        counts[name] = counts.get(name, 0) + n
    return counts


def _totals(text: str) -> Dict[str, int]:
    out = {}
    for key in ("wires", "wire bits", "cells", "memories", "memory bits"):
        m = re.findall(rf"^\s+(\d+)\s+{key}\s*$", text, re.M)
        if m:
            out[key] = int(m[-1])
    return out


def _is_flop(name: str) -> bool:
    n = name.lower()
    return any(t in n for t in ("dff", "adff", "sdff", "dfxtp", "dfrtp", "dfstp",
                                "dfbbp", "edfxtp", "sdfxtp", "dlxtp"))


@dataclass
class Synth:
    top: str
    params: Dict[str, int]
    cells_generic: int
    cells_mapped: int
    flops: int
    comb: int
    multipliers: int
    adders: int
    area_um2: Optional[float] = None
    library: Optional[str] = None
    claim: str = "synthesized"
    notes: str = ""

    def row(self) -> Dict[str, object]:
        return dict(design=f"{self.top} N={self.params.get('N')}",
                    params=self.params, cells_generic=self.cells_generic,
                    cells_mapped=self.cells_mapped, flops=self.flops, comb=self.comb,
                    multipliers=self.multipliers, adders=self.adders,
                    area_um2=None if self.area_um2 is None else round(self.area_um2, 1),
                    library=self.library, claim=self.claim, notes=self.notes)


def synthesise_mesh(N: int = 8, W: int = 8, ACCW: int = 32, mapped: bool = True,
                    workdir: str = "/tmp/tessera_synth") -> Synth:
    os.makedirs(workdir, exist_ok=True)
    params = dict(N=N, W=W, ACCW=ACCW)
    base = "hierarchy -top systolic_array; proc; opt"

    # the abstract netlist: multipliers, adders and flip flops are still visible
    abstract = _stat(_run(f"{base}; stat", workdir, MESH_FILES, params))
    fa = [v for k, v in abstract.items() if _is_flop(k)]
    mult = sum(v for k, v in abstract.items() if k.strip("$") .startswith("mul"))
    add = sum(v for k, v in abstract.items() if k.strip("$").startswith("add"))
    flops = sum(fa)

    # technology independent gates
    generic_txt = _run(f"{base}; techmap; opt; stat", workdir, MESH_FILES, params)
    cells_generic = _totals(generic_txt).get("cells", 0)

    lib = liberty_path()
    cells_mapped, area, note = 0, None, ""
    if mapped and lib:
        mapped_txt = _run(f"{base}; synth -top systolic_array; dfflibmap -liberty {lib}; "
                          f"abc -liberty {lib}; opt_clean; flatten; opt_clean; stat",
                          workdir, MESH_FILES, params)
        counts = _stat(mapped_txt)
        libcells = {k: v for k, v in counts.items()
                    if k.startswith("sky130") or "_df" in k or "_dl" in k}
        cells_mapped = sum(libcells.values())
        areas = liberty_areas()
        if areas:
            area = sum(n * areas.get(c, 0.0) for c, n in libcells.items())
            missing = [c for c in libcells if c not in areas]
            if missing:
                note = f"{len(missing)} mapped cell types had no area in the liberty"
        if counts:
            flops = sum(v for k, v in counts.items() if _is_flop(k))
    elif mapped:
        note = f"no {LIBERTY_NAME} here, so only technology independent counts are given"

    return Synth("systolic_array", params, cells_generic, cells_mapped, flops,
                 max(0, cells_generic - flops), mult, add,
                 area, LIBERTY_NAME if (lib and area) else None, "synthesized", note)


def synthesise_top(workdir: str = "/tmp/tessera_synth_top") -> Synth:
    """The whole datapath. Its three buffers dominate the flop count."""
    os.makedirs(workdir, exist_ok=True)
    params = dict(N=8, W=8, ACCW=32)
    base = "hierarchy -top npu_top; proc; opt; fsm; opt; memory; opt"
    text = _run(f"{base}; stat", workdir, TOP_FILES, params)
    counts = _stat(text)
    cells_generic = _totals(text).get("cells", 0)
    flops = sum(v for k, v in counts.items() if _is_flop(k))
    membits = _totals(text).get("memory bits", 0)
    note = (f"the weight buffer and the two activation banks are {membits} memory bits of "
            f"storage and dominate the count") if membits else "buffers dominate the count"
    return Synth("npu_top", params, cells_generic, 0, flops, max(0, cells_generic - flops),
                 sum(v for k, v in counts.items() if k.strip("$").startswith("mul")),
                 sum(v for k, v in counts.items() if k.strip("$").startswith("add")),
                 None, None, "synthesized", note)


def sweep_sizes(sizes=(4, 8, 16), mapped: bool = True) -> List[Synth]:
    return [synthesise_mesh(N=n, mapped=mapped) for n in sizes]


def write_report(path: str = "reports/synthesis.json", rows: Optional[List[Synth]] = None) -> str:
    tc = detect()
    rows = rows or sweep_sizes() + [synthesise_top()]
    blob = dict(
        claim="Yosys synthesis. Cell counts are technology independent. Area is summed from "
              "mapped cell counts and liberty cell areas, with no placement, routing or timing.",
        tools=dict(yosys=tc["tools"]["yosys"]["version"], present=tc["tools"]["yosys"]["present"]),
        library=LIBERTY_NAME if liberty_path() else None,
        timing="no static timing tool present, so no frequency and no nanosecond figure is reported",
        designs=[r.row() for r in rows],
    )
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    json.dump(blob, open(path, "w"), indent=1)
    return path


def main() -> int:
    print("toolchain")
    tc = detect()
    if not tc["tiers"]["synthesized"]:
        print("  yosys is not available, so no synthesis is claimed on this machine")
        return 1
    print(f"  yosys {tc['tools']['yosys']['version']}, library {LIBERTY_NAME if liberty_path() else 'none'}")
    rows = sweep_sizes() + [synthesise_top()]
    print(f"\n  {'design':18s} {'gen cells':>10s} {'mapped':>8s} {'flops':>7s} {'mul':>5s} {'add':>5s} {'area um2':>10s}")
    for r in rows:
        area = "n/a" if r.area_um2 is None else f"{r.area_um2:,.0f}"
        print(f"  {r.top + ' N=' + str(r.params.get('N','')):18s} {r.cells_generic:10d} "
              f"{r.cells_mapped:8d} {r.flops:7d} {r.multipliers:5d} {r.adders:5d} {area:>10s}")
        if r.notes:
            print(f"    {r.notes}")
    print(f"\n  wrote {write_report(rows=rows)}")
    print("  no frequency and no power is reported: there is no static timing tool here")
    return 0


if __name__ == "__main__":
    sys.exit(main())
