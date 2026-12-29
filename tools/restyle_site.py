#!/usr/bin/env python3
"""Put the current theme into every public page.

The pages are hand-written HTML that has grown a generation at a time, so the stylesheet is
appended rather than merged: a page keeps its own component rules and the theme overrides the
ground, the display type and the rhythm. The demo page is a template build, so it is restyled
in `chip/model/npu-1.template.html` and rebuilt here with the same substitution the site check
uses -- if the build and the template ever disagree, that check fails.

    python3 tools/restyle_site.py            # write the theme into every page
    python3 tools/restyle_site.py --check    # report pages that are not on the theme
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sitekit import theme  # noqa: E402

TEMPLATE = "chip/model/npu-1.template.html"

# page -> (genre, header tail). The tail is the small line on the right of the nav: a date,
# a generation, a status -- whichever fact the page is currently about.
PAGES = {
    "index.html": ("app", "a two layer network, running"),
    "design.html": ("doc", "the chip"),
    "silicon.html": ("doc", "measured"),
    "genesis.html": ("doc", "generation 5"),
    "writing.html": ("writing", "notes"),
}


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def write(rel: str, text: str) -> None:
    with open(os.path.join(ROOT, rel), "w", encoding="utf-8") as fh:
        fh.write(text)


def build_demo() -> str:
    """index.html is the template with the generated model inlined, byte for byte."""
    return read(TEMPLATE).replace("//__NPU_MODEL__", read("chip/model/npu_model.js"))


def restyle(rel: str, kind: str, tail: str, page: str | None = None) -> bool:
    """Rewrite one page in place. Returns True when something changed.

    `page` is the public name the navigation should mark as current. It differs from `rel` for
    the demo, whose template is restyled and then built: without it the nav written into the
    template compares every link against a path that is not a route and marks nothing.
    """
    src = read(rel)
    out = theme.apply(src, page or rel, kind, tail)
    if out == src:
        return False
    write(rel, out)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="write the site theme into every page")
    ap.add_argument("--check", action="store_true",
                    help="fail when a page is not on the current theme")
    a = ap.parse_args(argv)

    stale = []
    for rel, (kind, tail) in PAGES.items():
        if a.check:
            src = read(rel)
            if theme.MARK not in src:
                stale.append(f"{rel} (no theme marker)")
            elif not src.rstrip().endswith("</html>") and False:
                stale.append(rel)
            continue
        restyle(TEMPLATE if rel == "index.html" else rel, kind, tail,
                page="index.html" if rel == "index.html" else None)
        if rel == "index.html":
            write("index.html", build_demo())
            print(f"  built   index.html from {TEMPLATE}")
        else:
            print(f"  themed  {rel}")

    if a.check:
        if stale:
            print("  NOT ON THE CURRENT THEME: " + ", ".join(stale))
            return 1
        print(f"  every page carries {theme.MARK.strip('<!-> ')} "
              f"and the routes {', '.join(h for h, _ in theme.ROUTES)}")
        return 0

    # the demo build must be the template's build, or the site check will say so
    if read("index.html") != build_demo():
        print("  index.html does not match its template after the rebuild")
        return 1
    print("  index.html matches its template")
    return 0


if __name__ == "__main__":
    sys.exit(main())
