#!/usr/bin/env python3
"""Shrink the plan diagrams without changing a pixel of them.

The eight plan drawings in `docs/` are exported by a floor planner, and the exporter writes one
two pixel `<rect>` per cell: tens of thousands of them, at sixty odd bytes each. The drawings were a
tenth of this repository's tree and almost all of that was tag overhead: `width="2" height="2"`
repeated sixty thousand times, and a `fill` repeated once per cell.

The rewrite gives every distinct cell size an `id` in `<defs>`, then replaces each run of consecutive
stroke free cells that share a fill and a size with `<use href>` inside one `<g fill>`. Runs only, so
drawing order and therefore the result is untouched: a later shape still paints over an earlier one
exactly as it did.

    python3 tools/svg_minify.py --check docs/plan_requant_unit.svg   # say what it would save
    python3 tools/svg_minify.py --write docs/plan_*.svg              # rewrite in place
    python3 tools/svg_minify.py --write --verify docs/plan_*.svg     # and refuse anything else

`--verify` renders each file before and after in a browser and refuses to keep a rewrite that is not
pixel identical. That needs a browser, so it is off by default and worth running whenever the tool
changes.

Why `<use>` and not `<path>`. Merging cells into one path per run is smaller, another 60 odd KB a
drawing, and it is wrong here: a rectangle and a path of the same coordinates are not rendered the
same, because the rasteriser snaps the rectangle's edges to pixels and antialiases the path's. On
`plan_zero_gate.svg` the path version differed in 1,801 pixels, one per mark, every mark half a pixel
off. `shape-rendering="crispEdges"` makes it worse, not better (3,200 pixels on a synthetic case),
so the acceptance test stays "identical", measured, rather than "looks the same". A `<use>` of a
rectangle is a rectangle, so the drawing is unchanged and the saving is only the repeated attributes:
1528 KB to 888 KB across the first seven drawings, and 2118 KB to 1233 KB once
`plan_probe_n2.svg` was added, verified at 0 differing pixels each. The rewrite is idempotent: a
second pass finds no plain cells left and returns the file unchanged.
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL = {"x", "y", "width", "height", "fill"}
RECT = re.compile(r"<rect\s+([^<>]*?)\s*/>")
ATTR = re.compile(r'([\w:-]+)="([^"]*)"')


def attrs_of(body: str):
    return dict(ATTR.findall(body))


def minify(text: str):
    """A `<use>` per filled cell, grouped by fill, with the cell geometry defined once.

    Not a path: a path and a rectangle are rendered differently at fractional coordinates, one
    pixel apart per mark, which is exactly the kind of silent difference this project does not
    ship. A `<use>` of a rectangle is a rectangle, so the drawing stays identical and the saving
    comes from not repeating `width`, `height` and `fill` sixty thousand times.
    """
    cells = [m for m in RECT.finditer(text) if set(attrs_of(m.group(1))) == CELL]
    if not cells:
        return text
    shapes = {}
    for m in cells:
        a = attrs_of(m.group(1))
        shapes.setdefault((a["width"], a["height"]), []).append(a["fill"])
    order = sorted(shapes, key=lambda k: -len(shapes[k]))
    ident = {k: f"c{i}" for i, k in enumerate(order)}
    defs = "".join(f'<rect id="{ident[k]}" width="{k[0]}" height="{k[1]}"/>' for k in order)

    out, pos, run, run_key = [], 0, [], None

    def flush():
        nonlocal run, run_key
        if run:
            fill = run_key[1]
            if len(run) >= 3:
                out.append(f'<g fill="{fill}">')
                out.extend(f'<use href="#{ident[k]}" x="{x}" y="{y}"/>' for x, y, k in run)
                out.append("</g>")
            else:
                # a short run does not pay for a group, a `use` with its own fill still does
                out.extend(f'<use href="#{ident[k]}" x="{x}" y="{y}" fill="{fill}"/>'
                           for x, y, k in run)
        run, run_key = [], None

    for m in cells:
        a = attrs_of(m.group(1))
        key, fill = (a["width"], a["height"]), a["fill"]
        if run and (key, fill) != run_key:
            flush()
        out.append(text[pos:m.start()])
        run.append((a["x"], a["y"], key))
        run_key = (key, fill)
        pos = m.end()
    flush()
    out.append(text[pos:])
    body = "".join(out)
    body = re.sub(r">\s+<", "><", body)
    # the cell definitions go immediately after the root element's opening tag
    close = body.index(">") + 1
    return body[:close] + f"<defs>{defs}</defs>" + body[close:]


def sized(path):
    return os.path.getsize(path)


def render(path):
    """A pixel hash of the drawing, so a rewrite can be checked rather than trusted."""
    import asyncio
    from playwright.async_api import async_playwright

    async def shot(url):
        async with async_playwright() as p:
            b = await p.chromium.launch()
            pg = await b.new_page(viewport={"width": 700, "height": 700})
            await pg.goto(url)
            await pg.wait_for_timeout(150)
            png = await pg.screenshot(timeout=120_000)
            await b.close()
            return png

    return asyncio.run(shot("file://" + os.path.abspath(path)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="merge plan diagram rectangles into paths")
    ap.add_argument("paths", nargs="+", help="svg files, or a glob the shell did not expand")
    ap.add_argument("--write", action="store_true", help="rewrite the files in place")
    ap.add_argument("--check", action="store_true", help="report and change nothing")
    ap.add_argument("--verify", action="store_true", help="render before and after and compare")
    # The budget exists to catch an unminified export, not to cap a legitimately large block. The
    # biggest drawing here is a 10,933-cell mesh at one mark per cell: 1,524 KB raw, 845 KB after
    # the rewrite, of which almost nothing is tag overhead. 400 KB was written when the largest
    # block had 607 cells.
    ap.add_argument("--budget", type=int, default=1_000_000,
                    help="bytes a single plan diagram may occupy after the rewrite")
    a = ap.parse_args(argv)

    files = []
    for pattern in a.paths:
        files.extend(sorted(glob.glob(pattern)) or [pattern])
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        print("  no such svg")
        return 1

    before_total = sum(sized(f) for f in files)
    worst = []
    for f in files:
        text = open(f, encoding="utf-8").read()
        new = minify(text)
        try:
            ET.fromstring(new)
        except ET.ParseError as exc:
            print(f"  {f}: the rewrite is not well formed ({exc}), left alone")
            worst.append(f)
            continue
        before, after = sized(f), len(new.encode("utf-8"))
        change = (after - before) / before * 100 if before else 0
        line = (f"  {os.path.relpath(f, ROOT):44s} {before / 1024:7.1f} KB to "
                f"{after / 1024:7.1f} KB ({change:+.0f} %)")
        if after > a.budget:
            line += f"  over the {a.budget // 1000} KB budget"
            worst.append(f)
        if a.check:
            print(line)
            continue
        if a.write:
            identical = True
            if a.verify:
                old_png = render(f)
                # the temporary copy has to keep the .svg extension: a browser decides how to
                # render a file:// url from its suffix, and a ".new" suffix renders as source
                tmp = f + ".check.svg"
                open(tmp, "w", encoding="utf-8").write(new)
                identical = render(tmp) == old_png
                os.remove(tmp)
            if not identical:
                print(line + "  not pixel identical, left alone")
                worst.append(f)
                continue
            open(f, "w", encoding="utf-8").write(new)
            print(line + ("  pixel identical" if a.verify else ""))
        else:
            print(line)
    after_total = sum(sized(f) for f in files)
    print(f"  {len(files)} drawings: {before_total / 1024:.0f} KB to {after_total / 1024:.0f} KB")
    return 1 if worst else 0


if __name__ == "__main__":
    sys.exit(main())
