#!/usr/bin/env python3
"""Phase 7 synthesis: what the new memory logic costs, and what timing can be said.

Designs synthesised
  systolic_array N=8        the mesh alone, unchanged, as the reference point
  npu_top register file     the whole network with the multi port activation store
  npu_top banked x2         the banked streaming buffers, ping pong
  npu_top banked x1         one buffer per operand, no overlap
  bank_buf                  the buffer on its own, sixteen banks
  dma_ctrl                  the controller on its own

Two kinds of number come out, and they are never mixed:
  cell counts   exact, from Yosys, technology independent and mapped
  area          summed from mapped cell counts and per cell areas in the liberty,
                with no placement, no routing and no timing behind it

Storage is deliberately left out of the area figure. The buffers become $mem_v2
cells which no standard cell library can map, and in real silicon they are SRAM
macros, so the honest report is "this much logic area plus this much memory in this
geometry", not one lumped number.

Timing
  There is no OpenSTA here and no binary that reads a liberty for delay. Yosys does
  ship an `sta` command, and it was run: it takes no liberty argument, so the mapped
  sky130 cells are unrecognised, and it reports no timing paths. That result is
  recorded in the report rather than papered over with a made up frequency.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hardware.synth as S  # noqa: E402

RTL = os.path.join(S.ROOT, "chip", "rtl")
FILES_ALL = ["npu_top.v", "layer_seq.v", "act_mem.v", "requant_unit.v", "deep_acc.v",
             "systolic_array.v", "mac_pe.v", "skew_fifo.v", "zero_gate.v",
             "conv_window.v", "bank_buf.v", "dma_ctrl.v"]

# Mapping the whole network is out of reach on this machine: npu_top flattens to
# about four hundred thousand generic cells, most of them the multi port activation
# store, and technology mapping that takes longer than the work is worth. The new
# memory logic is therefore mapped on its own, which is what the question asks, and
# the whole network is reported at the technology independent level only. Every
# number says which of the two it is.
DESIGNS = [
    # name, top, files, params, map it
    ("systolic_array", "systolic_array", ["mac_pe.v", "systolic_array.v"], {"N": 8}, True),
    ("bank_buf_16banks", "bank_buf", ["bank_buf.v"], {"BANKS": 16}, True),
    ("bank_buf_single", "bank_buf", ["bank_buf.v"], {"BANKS": 16, "DBUF": 0}, True),
    ("bank_buf_8banks", "bank_buf", ["bank_buf.v"], {"BANKS": 8}, True),
    ("dma_ctrl", "dma_ctrl", ["dma_ctrl.v"], {}, True),
    ("npu_top_register_file", "npu_top", FILES_ALL, {"BANKED": 0, "DBUF": 1}, False),
    ("npu_top_banked_double", "npu_top", FILES_ALL, {"BANKED": 1, "DBUF": 1}, False),
]


def prepare(workdir: str, files: List[str], params: Dict[str, int]) -> List[str]:
    """Copy the sources and rewrite the parameter defaults.

    -chparam does not work in this build, so the defaults in the source are edited,
    which is what the earlier phases did and what makes the result reproducible.
    """
    os.makedirs(workdir, exist_ok=True)
    out = []
    for f in files:
        src = open(os.path.join(RTL, f)).read()
        for k, v in params.items():
            src, n = re.subn(rf"parameter\s+integer\s+{k}\s*=\s*\d+",
                             f"parameter integer {k} = {v}", src)
            if n == 0 and f == "bank_buf.v":
                src, n = re.subn(rf"parameter\s+integer\s+{k}\s*=\s*\d+", src, src)
        dst = os.path.join(workdir, f)
        open(dst, "w").write(src)
        out.append(dst)
    return out


def run(script: str, workdir: str, files: List[str], params: Dict[str, int]) -> str:
    yosys = S._which("yosys")
    if not yosys:
        raise RuntimeError("no yosys")
    paths = prepare(workdir, files, params)
    read = "; ".join(f"read_verilog -sv {p}" for p in paths)
    r = subprocess.run([yosys, "-p", f"{read}; {script}"], capture_output=True,
                       text=True, cwd=workdir)
    text = r.stdout + r.stderr
    if "ERROR" in text:
        raise RuntimeError(text[text.index("ERROR"):][:500])
    return text


def cellnames(text: str) -> Dict[str, int]:
    """Counts from the last stat block."""
    counts: Dict[str, int] = {}
    for m in re.finditer(r"^\s+(\d+)\s+(\$?[\w\\\[\].$-]+)\s*$", text, re.M):
        n, name = int(m.group(1)), m.group(2)
        if name in ("wires", "wire", "ports", "port"):
            continue
        counts[name] = counts.get(name, 0) + n
    return counts


def synthesise(name: str, top: str, files: List[str], params: Dict[str, int],
               workdir: str, do_map: bool = True) -> Dict[str, object]:
    print(f"  {name}: generic", flush=True)
    base = f"hierarchy -top {top}; proc; opt; fsm; opt; memory; opt"
    gen = run(f"{base}; flatten; opt_clean; stat", workdir, files, params)
    cg = cellnames(gen)
    flops_g = sum(v for k, v in cg.items() if S._is_flop(k))
    mult_g = sum(v for k, v in cg.items() if k.strip("$").startswith("mul"))
    add_g = sum(v for k, v in cg.items() if k.strip("$").startswith("add"))
    mem = sum(v for k, v in cg.items() if "mem" in k.lower())
    cells_g = sum(cg.values())

    lib = S.liberty_path()
    rec: Dict[str, object] = dict(
        design=name, top=top, params=params,
        cells_generic=cells_g, flops_generic=flops_g,
        multipliers=mult_g, adders=add_g, memory_cells=mem,
        memory_bits=S._totals(gen).get("memory bits", 0),
    )
    if lib and not do_map:
        rec["note"] = ("technology independent only: mapping this design does not fit "
                       "the compute budget here, and the number above is exact")
    elif lib:
        print(f"  {name}: mapped", flush=True)
        mapped = run(f"{base}; synth -top {top}; dfflibmap -liberty {lib}; "
                     f"abc -liberty {lib}; opt_clean; flatten; opt_clean; stat",
                     workdir, files, params)
        cm = cellnames(mapped)
        libcells = {k: v for k, v in cm.items() if k.startswith("sky130")}
        areas = S.liberty_areas()
        rec.update(
            cells_mapped=sum(libcells.values()),
            flops_mapped=sum(v for k, v in libcells.items() if S._is_flop(k)),
            area_um2=round(sum(n * areas.get(c, 0.0) for c, n in libcells.items()), 1),
            library=S.LIBERTY_NAME,
            mapped_cell_types=len(libcells),
            memory_cells_mapped=sum(v for k, v in cm.items() if "mem" in k.lower()),
            note="area is logic only: storage stays as unrouted memory cells")
    else:
        rec["note"] = "no liberty here, technology independent counts only"
    return rec


def timing_probe(workdir: str) -> Dict[str, object]:
    """What the only available timing command can actually say."""
    lib = S.liberty_path()
    if not lib:
        return dict(available=False, reason="no liberty file")
    try:
        text = run(f"hierarchy -top systolic_array; proc; opt; synth -top systolic_array "
                   f"-flatten; dfflibmap -liberty {lib}; abc -liberty {lib}; opt_clean; sta",
                   workdir, ["mac_pe.v", "systolic_array.v"], {"N": 8})
    except RuntimeError as exc:
        return dict(available=False, reason=str(exc)[:300])
    paths = "No timing paths found" not in text
    unrecognised = "not recognised" in text
    return dict(
        available=False,
        tool="yosys built in sta",
        accepted_liberty_argument=False,
        paths_found=paths,
        unrecognised_library_cells=unrecognised,
        note=("Yosys sta takes no liberty argument, so the mapped sky130 cells have no "
              "delay models and it reports no timing paths. OpenSTA is absent and has no "
              "installable package here. No frequency is claimed."),
        excerpt=[l for l in text.splitlines() if "timing paths" in l or "not recognised" in l][:3],
    )


def memory_requirements() -> List[Dict[str, object]]:
    """The macros the design asks for, from the parameters rather than a tool.

    Two buffers per operand stream, each LINES deep by one line wide, in the banked
    geometry: one array per bank, BANKS arrays per buffer, LINES/BANKS deep.
    """
    lines, width, banks = 128, 8 * 8, 16
    per_buf = lines * width
    return [
        dict(name="activation buffer A", buffers=2, banks_per_buffer=banks,
             depth_per_bank=lines // banks, width_bits=width,
             bits_per_buffer=per_buf, bits_total=2 * per_buf,
             macro="single port SRAM, 8 deep by 64 wide, 16 per buffer"),
        dict(name="weight buffer W", buffers=2, banks_per_buffer=banks,
             depth_per_bank=lines // banks, width_bits=width,
             bits_per_buffer=per_buf, bits_total=2 * per_buf,
             macro="single port SRAM, 8 deep by 64 wide, 16 per buffer"),
        dict(name="activation store", buffers=1, banks_per_buffer=8,
             depth_per_bank=4096 // 8, width_bits=8,
             bits_per_buffer=4096 * 8, bits_total=4096 * 8,
             macro="8 write ports and 1 wide read: register file or multiported SRAM"),
        dict(name="weight store", buffers=1, banks_per_buffer=1,
             depth_per_bank=4096, width_bits=8,
             bits_per_buffer=4096 * 8, bits_total=4096 * 8,
             macro="1 read 1 write SRAM, 4096 by 8"),
    ]


def main(argv=None) -> int:
    out = "reports/phase7_synthesis.json"
    workdir = "/tmp/tessera_p7_synth"
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    print("phase 7 synthesis")
    rows = []
    for name, top, files, params, do_map in DESIGNS:
        rec = synthesise(name, top, files, params, workdir, do_map)
        rows.append(rec)
        print(f"    generic {rec.get('cells_generic'):,} cells, "
              f"mapped {rec.get('cells_mapped', 'n/a')}, "
              f"area {rec.get('area_um2', 'n/a')} um2, "
              f"memory bits {rec.get('memory_bits', 0):,}", flush=True)
        json.dump(dict(designs=rows, memory=memory_requirements(),
                       timing=timing_probe(workdir)),
                  open(out, "w"), indent=1)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
