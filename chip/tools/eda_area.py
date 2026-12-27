#!/usr/bin/env python3
"""eda_area.py -- turn a yosys `stat -json` log plus a liberty file into area.

The synthesis log is the only input. Cell counts come from the JSON block that
`stat -json` writes, areas come from the liberty file itself, and the product is
summed here. Nothing is estimated and nothing is typed in by hand, so the
reported area always matches the netlist that was just built.

    ./chip/tools/eda_area.py .eda/out/area.log .eda/sky130_fd_sc_hd__tt_025C_1v80.lib
"""
import json
import sys


def stat_json(path):
    """Pull the last stat -json object out of a yosys log."""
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
    raise SystemExit("no complete JSON object in the log")


def liberty_areas(path):
    """cell name -> area, straight out of the liberty file."""
    areas, cur = {}, None
    for line in open(path, encoding="utf-8", errors="replace"):
        s = line.strip()
        if s.startswith("cell ("):
            cur = s[6:].split(")")[0].strip().strip('"')
        elif cur and s.startswith("area :"):
            try:
                areas[cur] = float(s.split(":")[1].rstrip(";").strip())
            except ValueError:
                pass
            cur = None
    return areas


def main():
    log, lib = sys.argv[1], sys.argv[2]
    data = stat_json(log)
    top = max(data.values(), key=lambda m: m["num_cells"])
    cells = top["num_cells_by_type"]
    areas = liberty_areas(lib)

    mappable = {k: v for k, v in cells.items() if k in areas}
    unmapped = {k: v for k, v in cells.items() if k not in areas and not k.startswith("$")}
    total_area = sum(areas[k] * v for k, v in mappable.items())
    dffs = sum(v for k, v in mappable.items()
               if "_df" in k or "_dlcl" in k or "_sdf" in k)

    print("mapped cells    %8d   (%d cell types)" % (sum(mappable.values()), len(mappable)))
    print("flip-flops      %8d" % dffs)
    print("chip area       %8.0f um^2   = %.3f mm^2" % (total_area, total_area / 1e6))
    if unmapped:
        print("unmapped        %8d   %s" % (sum(unmapped.values()), sorted(unmapped)[:4]))
    print()
    print("largest contributors")
    for a, k, v in sorted((areas[k] * v, k, v) for k, v in mappable.items())[::-1][:6]:
        print("  %-36s %6d  %8.0f um^2" % (k, v, a))


if __name__ == "__main__":
    main()
