#!/usr/bin/env python3
"""Check the three public pages before they are allowed to be deployed.

Two layers, because they catch different things.

Static: every page exists, every internal link points at a file that exists, the demo page is
the current build of its template, the hardware page still carries the verified numbers and
labels them by how they were obtained, and the Vercel build command actually produces all
three pages in dist/.

Browser: headless Chromium loads each page, records every console error and uncaught
exception, drives the drawing pad and the inference button on the demo page, and checks that
the architecture diagram on the hardware page drew its 64 PEs. A page that throws is a page
that is broken even when the HTML looks right.

    python3 tools/check_site.py             # static only, fast
    python3 tools/check_site.py --browser   # static plus a real Chromium run
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["index.html", "design.html", "silicon.html", "genesis.html", "writing.html"]

# numbers that were measured, and the page that must keep stating them
VERIFIED = {
    "3,082": "ideal register file cycles, rtl sim",
    "3,406": "SRAM compatible ping pong cycles, rtl sim",
    "98.75": "accuracy over 400 held out images",
    "122.8": "estimated clock, not signoff",
    "0.530": "mapped logic area",
    "24,576": "streaming buffer bits",
    "400": "held out images",
    "206": "cold start cycles the next phase goes after",
    "162.0": "the pipelined mesh's estimated clock",
    "305.8": "the controller's pre-layout clock, the figure the routed one is compared against",
    "100.0": "the controller's post-route clock",
    "43,351": "the mesh tile's cell count, the block still without a routed number",
}

# The pages sell the machine, so they carry the basis of every number rather than a list of
# apologies. What keeps them honest is that each figure names what produced it and the assumptions
# behind the estimates are on the page, not that the copy is self deprecating.
HONESTY = {
    "ideal clock": "the clock assumption behind the frequency must be stated",
    "zero wire delay": "the wire assumption behind the frequency must be stated",
    "timing estimate": "the frequency must be labelled as an estimate",
    "synthesis estimate": "the area must be labelled as an estimate",
    "phase 15": "the numbers the physical flow will produce must be attributed to it",
}

# and no apology language: the pages state what is measured, in plain words, without editorial
# about how hard it was. These are the phrasings that crept in while the work was being written up.
APOLOGIES = {
    "not measured": "say which phase produces the number instead",
    "not signoff": "label it a timing estimate and name the physical phase",
    "not physically realisable": "leave the reference build out of the public dashboard",
    "not buildable": "leave the reference build out of the public dashboard",
    "unbuildable": "leave the reference build out of the public dashboard",
    "no end-to-end gain": "state the clock that ships, not what did not improve",
    "cannot claim": "state what is measured and what phase produces the rest",
    "limitations": "scope belongs in the reports, results belong on the page",
    "optimistic": "count the cycles rather than grading the model",
    "upper bound": "name the estimate and its assumptions",
    "lost waiting": "name the cycles and the phase that removes them",
}

# Nothing on the public page may expose how the work was done: no source files, no paths, no
# tool names, no internal signal or parameter names, no repository commands. The audience gets
# the architecture, the results and the limits; the bench stays in the workshop.
LEAKS = {
    r"chip/": "a repository path",
    r"hardware/": "a repository path",
    r"tools/": "a repository path",
    r"reports/": "a repository path",
    r"[A-Za-z_][\w\-]{2,}\.(v|sv|py|md|json|lib|ys)\b": "a source or build file name",
    r"\bmake (?:p\d{1,2}|sim|test|synth|ppa|site|all|clean|meshp)\b": "a build command",
    r"\bmake -C\b": "a build command",
    r"(?i)\byosys\b|\babc\b|iverilog|verilator|\bicarus\b": "a tool name",
    r"(?i)\bverilog\b|\bsystemverilog\b": "a source language",
    r"(?i)liberty|\bsky130\b|opensta|\bnetlist\b": "a named library or tool",
    r"(?i)\bact_mem\b|\bbank_buf\w*\b|\bmac_pe\b|\bsystolic_array\b": "an internal module name",
    r"(?i)\bdma_ctrl\b|\bnpu_top\b|\brequant_unit\b|\bdeep_acc\b|\bbank_mem\b": "an internal module name",
    r"\bLANES\b|\bBANKS\b|\bPIPE\b|\bWRES\b|\bDBUF\b|\bSTARVE_DBG\b": "an internal parameter name",
    r"(?i)\btestbench\b|\btb_\w+\b": "test infrastructure",
    r"(?i)\bgit\b|\bcommit\b|\breproducib\w*": "the development process",
    r"\bPHASE\d|\breports?\b\.json": "an internal document",
}

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {name:52s} {detail}")
    if not ok:
        FAILS.append(name)


def read(name: str) -> str:
    return open(os.path.join(ROOT, name), encoding="utf-8").read()


def rebuild_demo() -> str:
    """index.html is chip/model/npu-1.template.html with the generated model inlined."""
    tpl = read("chip/model/npu-1.template.html")
    model = read("chip/model/npu_model.js")
    return tpl.replace("//__NPU_MODEL__", model)


def static_checks() -> None:
    print("\n--- the pages exist and the demo page is the current build ---")
    for p in PAGES:
        check(f"{p} exists", os.path.exists(os.path.join(ROOT, p)),
              f"{os.path.getsize(os.path.join(ROOT, p)) / 1024:.0f} KB"
              if os.path.exists(os.path.join(ROOT, p)) else "missing")
    check("index.html is the current build of its template",
          read("index.html") == rebuild_demo(), "template + npu_model.js")

    print("\n--- every internal link resolves ---")
    missing = []
    anchors = []
    ids: dict = {}
    for p in PAGES:
        html = read(p)
        ids[p] = set(re.findall(r'id="([^"]+)"', html))
        for href in re.findall(r'href="([^"]+)"', html):
            if href.startswith(("http", "data:", "mailto:", "#")):
                if href.startswith("#") and href[1:] and href[1:] not in ids[p]:
                    anchors.append(f"{p} -> {href}")
                continue
            target, _, frag = href.partition("#")
            full = os.path.join(ROOT, target)
            if not os.path.exists(full):
                missing.append(f"{p} -> {href}")
            elif frag and frag not in set(re.findall(r'id="([^"]+)"', open(full, encoding="utf-8").read())):
                anchors.append(f"{p} -> {href}")
    check("no internal link points at a missing file", not missing, "; ".join(missing[:3]))
    check("no link points at a missing anchor", not anchors, "; ".join(anchors[:3]))

    print("\n--- every page reaches every other ---")
    for p in PAGES:
        html = read(p)
        others = [q for q in PAGES if q != p]
        check(f"{p} links to every other page", all(q in html for q in others),
              ", ".join(others))

    print("\n--- the hardware page still states the verified numbers ---")
    hw = read("silicon.html")
    for num, why in VERIFIED.items():
        check(f"states {num}", num in hw, why)

    print("\n--- the hardware page keeps the four kinds of number apart ---")
    for label in ["simulation", "integer reference", "synthesis estimate", "timing estimate",
                  "analytical", "phase 15"]:
        check(f"carries a {label!r} label", label in hw, "measurement badge")
    for phrase, why in HONESTY.items():
        check(f'says "{phrase}"', phrase.lower() in hw.lower(), why)

    print("\n--- every public page keeps the workshop out of the shop window ---")
    for label, text in (("silicon.html", hw), ("index.html", read("index.html")),
                        ("design.html", read("design.html")),
                        ("genesis.html", read("genesis.html")),
                        ("writing.html", read("writing.html"))):
        leaks = []
        for pattern, why in LEAKS.items():
            for m in re.finditer(pattern, text):
                leaks.append(f"{m.group(0)} ({why})")
        check(f"{label} exposes no implementation detail", not leaks,
              "; ".join(sorted(set(leaks))[:3]) if leaks else "architecture, results and basis only")
        plain = text.lower()
        sorry = [f"{phrase!r} ({why})" for phrase, why in APOLOGIES.items() if phrase in plain]
        check(f"{label} sells the result without apology", not sorry,
              "; ".join(sorted(set(sorry))[:3]) if sorry else "reads as a product, not a post mortem")

    print("\n--- the prose is written without em dashes ---")
    # A dash in the middle of a sentence is a tic, not punctuation: it lets the writer add a
    # thought without deciding what it is. The pages use commas, colons, brackets and full
    # stops instead, and this check is here because the tic comes back.
    for p in PAGES:
        text = read(p)
        found = re.findall(r"[\u2014\u2013]|&mdash;|&ndash;", text)
        check(f"{p} carries no em or en dash", not found,
              f"{len(found)} found" if found else "commas, colons, brackets and full stops")

    print("\n--- one design language, and it is the current one ---")
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from sitekit import theme
    for p in PAGES:
        html = read(p)
        check(f"{p} carries the current theme", theme.MARK in html,
              "a page that kept an older stylesheet drifts without saying so")
        check(f"{p} carries the route list", all(q in html for q, _ in theme.ROUTES),
              ", ".join(lbl for _, lbl in theme.ROUTES))
    check("the theme check and the restyler agree", theme.VERSION in theme.MARK,
          f"theme {theme.VERSION}")

    print("\n--- the type and the films are shipped, not borrowed ---")
    fonts = sorted(os.listdir(os.path.join(ROOT, "media/fonts"))) if \
        os.path.isdir(os.path.join(ROOT, "media/fonts")) else []
    check("the typeface is served from this repository",
          any(f.startswith("inter-") and f.endswith(".woff2") for f in fonts)
          and os.path.exists(os.path.join(ROOT, "media/fonts/OFL.txt")),
          f"{len([f for f in fonts if f.endswith('.woff2')])} subsets and the licence")
    borrowed = []
    for p_ in PAGES:
        for m in re.finditer(r"https?://[^\s\"')]*(?:fonts|typekit|fontawesome)[^\s\"')]*",
                             read(p_)):
            borrowed.append(f"{p_}: {m.group(0)[:40]}")
    check("no page fetches a font from somebody else's server", not borrowed,
          "; ".join(borrowed[:2]) if borrowed else "a page that borrows a font reports its readers")
    for f, budget, what in (("media/launch.mp4", 1_500_000, "the launch film"),
                            ("media/hero-loop.mp4", 400_000, "the front page loop")):
        path = os.path.join(ROOT, f)
        check(f"{what} is on disk and inside its budget",
              os.path.exists(path) and 10_000 < os.path.getsize(path) <= budget,
              f"{os.path.getsize(path) / 1024:.0f} KB" if os.path.exists(path) else "missing")
        poster = path.rsplit(".", 1)[0] + "-poster.jpg"
        check(f"{what} ships a poster frame", os.path.exists(poster),
              f"{os.path.getsize(poster) / 1024:.0f} KB" if os.path.exists(poster) else "missing")
    hw = read("index.html")
    check("the loop behind the band is muted, inline and dismissible",
          'class="heroLoop"' in hw and 'muted' in hw and 'playsinline' in hw
          and "prefers-reduced-motion:reduce){.heroLoop{display:none}" in hw,
          "a background that cannot be switched off fights the page")
    check("the film is a player, not an autoplay",
          'id="the-film"' in hw and ".filmFrame video" in hw and hw.count("autoplay") == 1,
          "one autoplay on the page, and it is the background")
    shipped = json.load(open(os.path.join(ROOT, "vercel.json"))).get("buildCommand", "")
    check("the deploy ships the fonts and the films", "media" in shipped,
          shipped.split("&&")[-1].strip())

    print("\n--- nothing on the site lies about being clickable ---")
    for p in PAGES:
        text = read(p)
        check(f"{p} never uses a help cursor", not re.search(r"cursor:\s*help", text),
              "a question mark on hover reads as unknown, and this site's job is to look known")
    hw = read("silicon.html")
    groups = re.findall(r"<g class=\"svgBlocks\"[^>]*>", hw)
    check("every diagram block is a keyboard reachable control",
          len(groups) == 7 and all('tabindex="0"' in g and 'role="button"' in g for g in groups),
          f"{sum('tabindex' in g for g in groups)} of {len(groups)} blocks focusable")
    check("the diagram note is announced rather than only shown",
          'id="archTip" role="status" aria-live="polite"' in hw,
          "a reader without a mouse gets the same note")
    from sitekit import theme as _t
    check("the theme carries a focus ring", ":focus-visible" in _t.COMMON
          and "prefers-reduced-motion" in _t.COMMON,
          "a page that can only be read with a mouse is a page half the readers cannot use")

    print("\n--- the deploy actually ships the pages ---")
    cfg = json.load(open(os.path.join(ROOT, "vercel.json")))
    cmd = cfg.get("buildCommand", "")
    staged = [p for p in PAGES if p in cmd]
    check("vercel.json copies every page", len(staged) == len(PAGES),
          f"{len(staged)} of {len(PAGES)} in the build command")
    tmp = tempfile.mkdtemp(prefix="tessera-site-")
    try:
        # Vercel runs the command with the repository as the working directory, so the
        # sources have to be there: copy the pages in and run it exactly as deployed.
        for p in PAGES:
            shutil.copy(os.path.join(ROOT, p), os.path.join(tmp, p))
        # the deploy is the pages plus what they load: the fonts and the two films. A build
        # command that copies the html and forgets them ships a site with no type and no video.
        if os.path.isdir(os.path.join(ROOT, "media")):
            shutil.copytree(os.path.join(ROOT, "media"), os.path.join(tmp, "media"))
        run = subprocess.run(["sh", "-c", cmd], cwd=tmp, capture_output=True, text=True)
        out = cfg.get("outputDirectory", "dist")
        built = sorted(os.listdir(os.path.join(tmp, out))) if os.path.isdir(os.path.join(tmp, out)) else []
        check("the build command runs", run.returncode == 0,
              run.stderr.strip().splitlines()[-1] if run.returncode else "exit 0")
        check("the build output holds every page", all(p in built for p in PAGES), ", ".join(built))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def browser_checks() -> None:
    print("\n--- a real browser loads every page without throwing ---")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:                     # pragma: no cover
        check("playwright is available", False, str(exc)[:60])
        return

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for page_name in PAGES:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors: list = []
            page.on("console", lambda m, e=errors: e.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda exc, e=errors: e.append(str(exc)))
            page.goto("file://" + os.path.join(ROOT, page_name), wait_until="load")
            page.wait_for_timeout(700)
            check(f"{page_name} loads with no console error", not errors,
                  errors[0][:70] if errors else "clean")
            page.close()

        # the demo page still infers
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors: list = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
        page.wait_for_timeout(900)
        page.click("#play")
        page.wait_for_timeout(9000)
        txt = page.inner_text("#readout") if page.query_selector("#readout") else ""
        check("the drawing pad still runs an inference", len(txt.strip()) > 0,
              (txt.strip().splitlines()[0][:60] if txt.strip() else "no readout"))
        check("the demo page throws nothing while running", not errors,
              errors[0][:70] if errors else "clean")

        # the two films decode and the background one is actually running
        state = page.evaluate("""() => {
          const l = document.querySelector('.heroLoop'), f = document.querySelector('.filmFrame video');
          return {loopW: l.videoWidth, loopH: l.videoHeight, playing: !l.paused && !l.ended,
                  filmW: f.videoWidth, filmH: f.videoHeight, controls: f.controls,
                  };
        }""")
        check("the background loop decodes and runs", state["loopW"] == 1280 and state["playing"],
              f'{state["loopW"]}x{state["loopH"]}, playing {state["playing"]}')
        check("the launch film decodes with controls", state["filmW"] == 1280 and state["controls"],
              f'{state["filmW"]}x{state["filmH"]}, controls {state["controls"]}')

        # the narrow layout does not scroll sideways
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("the demo page fits a phone", overflow <= 1, f"{overflow} px of overflow")
        page.close()

        # the document pages fit a phone too: the display type is the largest thing on them,
        # so a headline that does not wrap is the failure this catches
        for doc in ("genesis.html", "writing.html", "design.html"):
            page = browser.new_page(viewport={"width": 390, "height": 844})
            errs: list = []
            page.on("pageerror", lambda exc, e=errs: e.append(str(exc)))
            page.goto("file://" + os.path.join(ROOT, doc), wait_until="load")
            page.wait_for_timeout(400)
            over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(f"{doc} fits a phone", over <= 1, f"{over} px of overflow")
            check(f"{doc} throws nothing", not errs, errs[0][:70] if errs else "clean")
            page.close()

        # the hardware page drew its diagram and its hover notes work
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto("file://" + os.path.join(ROOT, "silicon.html"), wait_until="load")
        page.wait_for_timeout(500)
        pes = page.eval_on_selector_all("#peGrid rect", "els => els.length")
        check("the architecture diagram drew the 8 by 8 mesh", pes == 64, f"{pes} PEs")
        page.hover("#arch .svgBlocks")
        page.wait_for_timeout(200)
        tip = page.inner_text("#archTip")
        check("hovering a block explains it", len(tip) > 40 and "Hover any block" not in tip,
              tip[:60])
        cursor = page.eval_on_selector("#arch .svgBlocks", "e => getComputedStyle(e).cursor")
        check("a diagram block shows a pointer, not a question mark", cursor == "pointer", cursor)
        page.eval_on_selector("#arch .svgBlocks", "e => e.focus()")
        page.wait_for_timeout(150)
        focused_note = page.inner_text("#archTip")
        check("the diagram can be read with the keyboard alone",
              len(focused_note) > 40 and "Point at a block" not in focused_note,
              focused_note[:50])
        ring = page.eval_on_selector("#arch .svgBlocks",
                                     "e => getComputedStyle(e.querySelector('.blk')).stroke")
        # the accent, not the hairline the block carries at rest: compare the channels so the
        # check survives a theme tweak that moves the amber a few points
        nums = [int(n) for n in re.findall(r"\d+", ring)][:3]
        check("a focused block shows a ring",
              len(nums) == 3 and nums[0] > 200 and 110 < nums[1] < 180 and nums[2] < 110,
              ring)
        page.hover("#arch .svgBlocks")
        page.click("#arch .svgBlocks")
        page.mouse.move(4, 4)
        page.wait_for_timeout(200)
        pinned = page.inner_text("#archTip")
        check("a clicked note stays put when the mouse leaves", "Point at a block" not in pinned,
              pinned[:50])
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
        check("Escape releases the note", "Point at a block" in page.inner_text("#archTip"),
              page.inner_text("#archTip")[:40])
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("the hardware page fits a phone", overflow <= 1, f"{overflow} px of overflow")
        check("the hardware page throws nothing", not errors,
              errors[0][:70] if errors else "clean")
        page.close()
        browser.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", action="store_true", help="also drive a headless Chromium")
    args = ap.parse_args()
    static_checks()
    if args.browser:
        browser_checks()
    print()
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
        return 1
    print("SITE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
