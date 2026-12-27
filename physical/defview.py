"""Read a routed DEF well enough to count cells, measure wirelength and draw it.

    hpwl, stats = stats(def_path)
    svg          = render(def_path)

Only the two DEF sections that matter here are parsed: COMPONENTS for placement, NETS
for connectivity. Pin geometry is not used, so a net's length is the bounding box of
its instances' origins: that is half perimeter wirelength, closes enough to compare two
flows, and it is stated as such rather than as routed wire length.
"""

from __future__ import annotations

import re


def parse(def_path: str) -> dict:
    cells = {}
    nets = []
    die = None
    section = None
    net = None
    with open(def_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if s.startswith("DIEAREA"):
                m = re.search(r"\(\s*(\d+)\s+(\d+)\s*\)\s*\(\s*(\d+)\s+(\d+)\s*\)", s)
                if m:
                    x0, y0, x1, y1 = (int(v) for v in m.groups())
                    die = ((x1 - x0) / 1000.0, (y1 - y0) / 1000.0)
                continue
            if s.startswith("UNITS DISTANCE MICRONS"):
                continue
            if re.match(r"COMPONENTS\s+\d+\s*;", s):
                section = "comp"
                continue
            if re.match(r"NETS\s+\d+\s*;", s):
                section = "net"
                continue
            if s.startswith("END COMPONENTS"):
                section = None
                continue
            if s.startswith("END NETS"):
                if net is not None:
                    nets.append(net)
                    net = None
                section = None
                continue
            if section == "comp":
                m = re.match(r"-\s+(\S+)\s+(\S+)", s)
                mp = re.search(r"\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\w)", s)
                if m and mp:
                    inst = m.group(1).lstrip("\\")
                    cells[inst] = (int(mp.group(1)) / 1000.0, int(mp.group(2)) / 1000.0,
                                   m.group(2))
            elif section == "net":
                if s.startswith("-"):
                    if net is not None:
                        nets.append(net)
                    net = {"name": s.split()[1], "pins": []}
                    # DEF puts the pin list on the same line as the net name
                    for grp in re.findall(r"\(([^)]*)\)", s):
                        net["pins"].extend(grp.split())
                elif net is not None:
                    for grp in re.findall(r"\(([^)]*)\)", s):
                        if "ROUTED" in s or "NEW" in s or "FIXED" in s:
                            continue
                        net["pins"].extend(grp.split())
    if net is not None:
        nets.append(net)

    hpwl = 0.0
    measured = 0
    for n in nets:
        xs, ys = [], []
        for p in n["pins"]:
            inst = p.split("/")[0].lstrip("\\")
            if inst in cells:
                xs.append(cells[inst][0])
                ys.append(cells[inst][1])
        if len(xs) > 1:
            hpwl += (max(xs) - min(xs)) + (max(ys) - min(ys))
            measured += 1
    return {
        "cells": len(cells),
        "nets": len(nets),
        "nets_with_two_or_more_placed_pins": measured,
        "hpwl_um": round(hpwl, 1),
        "die_um": [round(die[0], 2), round(die[1], 2)] if die else None,
        "placement": cells,
    }


def render(def_path: str, width: int = 640) -> str:
    """A top-down plan view: one rectangle per placed instance, coloured by class."""
    st = parse(def_path)
    cells = st["placement"]
    die = st["die_um"] or [100.0, 100.0]
    scale = width / max(die)

    def klass(cell: str) -> str:
        if "fill" in cell or "decap" in cell or "tap" in cell:
            return "filler"
        if "clkbuf" in cell or "buf" in cell:
            return "clock buffer"
        if "df" in cell or "dl" in cell or "sdf" in cell or "dlclkp" in cell:
            return "flip flop"
        return "logic"

    def colour(cell: str) -> str:
        return {"filler": "#eeeeee", "clock buffer": "#2f6f4f",
                "flip flop": "#1f4e8c", "logic": "#c07a2a"}[klass(cell)]

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{round(die[1] * scale) + 26}" viewBox="0 0 {width} {round(die[1] * scale) + 26}">',
        '<rect width="100%" height="100%" fill="#fbfaf7"/>',
        f'<rect x="0" y="0" width="{round(die[0] * scale)}" height="{round(die[1] * scale)}" '
        'fill="#ffffff" stroke="#333" stroke-width="0.8"/>',
    ]
    # cells are small at this scale; 2 px minimum keeps every instance visible
    for name, (x, y, cell) in cells.items():
        parts.append(
            f'<rect x="{round(x * scale, 1)}" y="{round(die[1] * scale - y * scale, 1)}" '
            f'width="2" height="2" fill="{colour(cell)}"/>'
        )
    counts = {}
    for _n, (_x, _y, cell) in cells.items():
        k = klass(cell)
        counts[k] = counts.get(k, 0) + 1
    legend = "  ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    parts.append(
        f'<text x="4" y="{round(die[1] * scale) + 18}" font-family="monospace" font-size="11" '
        f'fill="#444">{die[0]} x {die[1]} um   {legend}</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)
