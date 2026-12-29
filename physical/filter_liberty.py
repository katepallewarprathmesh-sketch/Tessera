"""Produce a liberty without the cells abc must not map into.

The sky130_fd_sc_hd liberty contains the lpflow family: level shifters, isolation buffers
and power switch helpers. They are cheap in area, so abc uses lpflow_isobufsrc_1 as an
ordinary buffer; its SLEEP pin is then left floating and the timing pass charges it about
four nanoseconds of delay with a five and a half nanosecond output slew. That single cell
turned a two and a half thousand cell controller into a twenty three nanosecond critical
path.

`abc -constr` with a dont_use list did not remove them from the mapping, so the library
itself is filtered instead: the cell is gone, abc cannot pick it, and the timing pass reads
the same filtered library the netlist was mapped against, which is the property that makes
the two numbers comparable.

    python3 physical/filter_liberty.py                    writes the filtered library
    python3 physical/filter_liberty.py --report           lists what is removed
"""

from __future__ import annotations

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PDK = os.path.expanduser("~/.cache/mamba/envs/pnr/share/pdk/sky130A")

# `diode` was in this pattern too, and that was a mistake of the same kind as the ones the physical
# flow keeps finding: removing the antenna diode from the library also removed it from the tool that
# has to *insert* one when a wire lands on a gate with too much charging area. The probe had five
# such nets and `repair_antennas` answered "Diode not found" -- a filter meant to stop abc mapping a
# cell had disabled a fabrication rule check one layer away. Diodes stay: they have no logic function,
# so abc cannot map into them anyway.
BLOCK = re.compile(r"lpflow|decap|tap|fill|probe|isowell")


def parse_cells(text: str):
    """Yield (name, block_text) for each top level cell group in a liberty file."""
    i = 0
    n = len(text)
    pat = re.compile(r"\bcell\s*\(\s*\"?([A-Za-z0-9_]+)\"?\s*\)\s*\{")
    while True:
        m = pat.search(text, i)
        if not m:
            return
        start = m.start()
        j = m.end()
        depth = 1
        while j < n and depth:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            j += 1
        yield m.group(1), text[start:j]
        i = j


def build(src: str, dst: str, drop_pattern=BLOCK) -> dict:
    with open(src, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    kept, dropped = [], []
    for name, block in parse_cells(text):
        if drop_pattern.search(name):
            dropped.append(name)
        else:
            kept.append(block)
    head = text[: text.find("cell (")]
    out = head + "\n".join(kept) + "\n}\n"
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(out)
    return {"kept": len(kept), "dropped": sorted(dropped), "path": dst}


def ensure(pdk: str = DEFAULT_PDK) -> str:
    """Return the filtered liberty, building it once in the cache directory."""
    src = os.path.join(pdk, "libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib")
    out_dir = os.path.expanduser("~/.cache/pnr/lib")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "sky130_fd_sc_hd__tt_025C_1v80_nolp.lib")
    if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
        build(src, dst)
    return dst


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    path = ensure()
    src = os.path.join(DEFAULT_PDK,
                       "libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib")
    info = build(src, path) if args.report else None
    print(f"  filtered liberty: {path}")
    if info:
        print(f"  kept {info['kept']} cells, dropped {len(info['dropped'])}")
        for n in info["dropped"]:
            print(f"    - {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
