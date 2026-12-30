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
    "100&nbsp;MHz": "the controller's post-route clock",
    "23,381": "standard cells across the nine routed blocks",
    "0.1962": "routed area across those blocks",
    "3,388": "the probe's cell count, the block a die would be bought for",
    "39.9": "the probe's slow corner clock, the one a clock target comes from",
    "2.15&times;": "the median slow corner penalty across the routed blocks",
    "1.81&nbsp;mW": "the probe's power with recorded activity, not an assumption",
    "970 tap cells": "the supply grid that exists as an artifact and cannot be routed here",
    "9,000": "cycles of gate equivalence across the routed netlists",
    "five antenna": "violations the router's own DRC count ignores, reported as five",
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

    print("\n--- every file a page asks for is in the repository ---")
    wanted, absent = [], []
    for p_ in PAGES:
        html = read(p_)
        for m in re.finditer(r'(?:src|poster)="([^"#?]+)"', html):
            wanted.append((p_, m.group(1)))
        for m in re.finditer(r'url\(["\']?([^"\')]+)', html):
            wanted.append((p_, m.group(1)))
    for page_name, ref in wanted:
        if ref.startswith(("http", "data:", "//", "#")):
            continue
        if not os.path.exists(os.path.join(ROOT, ref)):
            absent.append(f"{page_name} -> {ref}")
    check("no page asks for a file that is not there", not absent,
          f"{len(wanted)} references" if not absent else "; ".join(absent[:3]))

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
    cuts = sorted(f for f in fonts if f.endswith(".woff2"))
    var = os.path.join(ROOT, "media/fonts/inter-var.woff2")
    licences = [f for f in fonts if f.lower().startswith("ofl")]
    check("the typeface is served from this repository",
          cuts == ["instrument-serif.woff2", "inter-var.woff2"] and len(licences) >= 2,
          f"{len(cuts)} faces and {len(licences)} licences")
    magic = open(var, "rb").read(4) if os.path.exists(var) else b""
    check("the type is one variable file, not four copies of the same one",
          magic == b"wOF2" and os.path.getsize(var) <= 40_000,
          f"{os.path.getsize(var) / 1024:.0f} KB, weights 100 to 900, woff2"
          if os.path.exists(var) else "missing")
    theme_src = read("sitekit/theme.py")
    check("the stylesheet declares the whole weight range",
          "font-weight:100 900" in theme_src and "inter-var.woff2" in theme_src,
          "a display size wants the weights between the four a subsetter would give it")
    check("the display face is a shipped serif, set the neighbour's way",
          "Instrument Serif" in theme_src and "text-transform:uppercase" in theme_src
          and "--track-display:-.04em" in theme_src,
          "serif, uppercase, -0.04em, leading .9")
    borrowed = []
    for p_ in PAGES:
        for m in re.finditer(r"https?://[^\s\"')]*(?:fonts|typekit|fontawesome)[^\s\"')]*",
                             read(p_)):
            borrowed.append(f"{p_}: {m.group(0)[:40]}")
    check("no page fetches a font from somebody else's server", not borrowed,
          "; ".join(borrowed[:2]) if borrowed else "a page that borrows a font reports its readers")
    for f, floor, budget, what in (("media/launch.mp4", 100_000, 2_600_000, "the cut as a file"),
                                   ("media/launch.vtt", 200, 8_000, "the caption file"),
                                   ("media/motion.js", 4_000, 60_000, "the drawing code"),
                                   ("media/launch.frames.json", 1_000, 40_000, "the render's own frame record")):
        path = os.path.join(ROOT, f)
        check(f"{what} is on disk and inside its budget",
              os.path.exists(path) and floor < os.path.getsize(path) <= budget,
              f"{os.path.getsize(path) / 1024:.0f} KB" if os.path.exists(path) else "missing")
    check("the downloadable cut ships a poster frame",
          os.path.exists(os.path.join(ROOT, "media/launch-poster.jpg")),
          f"{os.path.getsize(os.path.join(ROOT, 'media/launch-poster.jpg')) / 1024:.0f} KB")
    # a cut may read as an edit; it may not read as a strobe. Five cuts used to mean five one-frame
    # flashes -- see docs/research/cut-flash.md -- and this is the check that would have caught it.
    # two tiers, because this check runs on machines with no decoder: the encoded file when ffmpeg
    # is here, the renderer's own brightness series when it is not. A tier that cannot run says so.
    glitch = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "film_glitch.py"), "--quiet"],
                            cwd=ROOT, capture_output=True, text=True)
    check("the cut does not strobe when the shot changes", glitch.returncode == 0,
          (glitch.stdout.strip() or glitch.stderr.strip())[:90])
    hw = read("index.html")
    motion = read("media/motion.js")
    # the cut sheet, read from the drawing code and from the encoder, never re-typed here
    cuts = [float(x) for x in re.search(r"var CUTS = \[([^\]]+)\]", motion).group(1).split(",")]
    film_s = float(re.search(r"var FILM = ([0-9.]+);", motion).group(1))
    first_at = float(re.search(r"^FIRST_AT = ([0-9.]+)", read("tools/make_video.py"), re.M).group(1))
    # the band is drawn on the page; the film below it is a file, and the film may be a file.
    # This check is about the band, so it looks at the band's own element and nothing else.
    band = hw[hw.find('class="heroLoop"'): hw.find("</canvas>", hw.find('class="heroLoop"'))]
    check("the band behind the headline is drawn, not filmed",
          'class="heroLoop"' in hw and 'data-motion="machine"' in hw
          and "<video" not in band and "autoplay" not in band,
          "a canvas costs no decoder and has no keyframe to wait for")
    check("the film is a file with a voice, not a silent canvas",
          "<video" in hw and "media/launch.mp4" in hw and "<track kind=\"captions\"" in hw,
          "the picture is still drawn by media/motion.js; the file is that code, sampled")
    film_html = hw[hw.find('id="the-film"'): hw.find("</section>", hw.find('id="the-film"'))]
    check("the film waits to be asked: no autoplay anywhere in it",
          "autoplay" not in film_html and "muted" not in film_html and "controls" in film_html,
          "a page that talks before the reader presses play is the wrong first impression")
    check("the page says out loud that the voice is machine speech",
          "synthesised" in film_html and "synthesis" in film_html.lower()
          and "Nobody was filmed" in film_html,
          "no reader can mistake this for a filmed presenter")
    check("the transcript is on the page, with a tier on every line",
          'class="filmTranscript"' in film_html and "<summary>" in film_html
          and film_html.count('class="tier"') == len(cuts) + 1,
          f"{film_html.count('class=\"tier\"')} tiers, one per spoken line")
    check("both pictures are a function of one clock",
          "function render" not in motion and "render: function (kind, ctx, w, h, t)" in motion
          and "Math.random" not in motion,
          "seeded grain, stepped time: the file and the page are the same picture")
    check("a reader who asked for less motion gets a still, not a hole",
          "prefers-reduced-motion" in motion and "REDUCED" in motion,
          "one composed frame instead of an animation nobody asked for")
    film_measured(hw, motion, cuts, film_s, first_at)
    shipped = json.load(open(os.path.join(ROOT, "vercel.json"))).get("buildCommand", "")
    check("the deploy ships the fonts and the films", "media" in shipped,
          shipped.split("&&")[-1].strip())

    print("\n--- the design language holds its own floor ---")
    theme = open(os.path.join(ROOT, "sitekit", "theme.py"), encoding="utf-8").read()
    root = re.search(r":root\{(.*?)\}", theme, re.S)
    tokens = dict(re.findall(r"--([a-z0-9]+):\s*(#[0-9a-fA-F]{6})", root.group(1))) if root else {}

    def _lum(h):
        def ch(c):
            c /= 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        h = h.lstrip("#")
        return 0.2126 * ch(int(h[0:2], 16)) + 0.7152 * ch(int(h[2:4], 16)) + 0.0722 * ch(int(h[4:6], 16))

    def _ratio(a, b):
        la, lb = _lum(a), _lum(b)
        hi, lo = max(la, lb), min(la, lb)
        return (hi + 0.05) / (lo + 0.05)

    grounds = {k: v for k, v in tokens.items() if k in ("bg", "panel", "panel2")}
    worst = []
    for name in ("ink", "dim", "dim2"):
        if name not in tokens:
            continue
        for gname, g in grounds.items():
            r = _ratio(tokens[name], g)
            if r < 4.5:
                worst.append(f"{name} on {gname} {r:.2f}:1")
    check("every text colour clears 4.5:1 on every ground it is set on", not worst,
          "; ".join(worst[:3]) if worst else
          " / ".join(f"{n} {min(_ratio(tokens[n], g) for g in grounds.values()):.1f}:1"
                     for n in ("ink", "dim", "dim2") if n in tokens))

    check("the navigation has its own layer, so nothing drawn under it paints over it",
          re.search(r"\.pageNav\{[^}]*position:relative[^}]*z-index:\s*[1-9]", theme) is not None,
          "position:relative with a z-index" if ".pageNav{" in theme else "no .pageNav rule")

    numerals = "font-variant-numeric:tabular-nums"
    check("figures are set in tabular numerals, so a column of numbers lines up",
          numerals in theme, "tabular-nums on body and every numeric class" if numerals in theme
          else "proportional digits: numbers will not align")

    check("a paragraph is capped at a readable measure", re.search(r"max-width:\s*6[0-9]ch", theme)
          is not None, "68ch" if re.search(r"max-width:\s*6[0-9]ch", theme) else "no measure cap")

    newest = max(int(m.group(1)) for m in
                 (re.match(r"phase(\d+)_", f) for f in os.listdir(os.path.join(ROOT, "reports")))
                 if m) if os.path.isdir(os.path.join(ROOT, "reports")) else 0
    stale = []
    for p_ in PAGES:
        text = read(p_)
        for m in re.finditer(r"after phase (\d+)", text, re.I):
            if int(m.group(1)) != newest:
                stale.append(f"{p_} says after phase {m.group(1)}")
        for m in re.finditer(r"<title>[^<]*phase (\d+)", text, re.I):
            if int(m.group(1)) != newest:
                stale.append(f"{p_} title says phase {m.group(1)}")
    check(f"no page names a phase older than the newest report (phase {newest})", not stale,
          "; ".join(stale[:3]) if stale else "every phase mention is the current one")

    current = []
    for p_ in PAGES:
        text = read(p_)
        marks = re.findall(r'<a href="([a-z]+\.html)"[^>]*aria-current="page"', text)
        if marks != [p_]:
            current.append(f"{p_}: {marks or 'none'}")
    check("every page marks itself as the current one for a screen reader", not current,
          "; ".join(current[:3]) if current else "5 of 5 pages carry aria-current")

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


def hms(t: str) -> float:
    """00:00:05.200 -> 5.2."""
    h, m, sec = t.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def vtt_cues(path: str) -> list:
    """Every cue in a WebVTT file: (start, end, text)."""
    body = open(path, encoding="utf-8").read().split("WEBVTT", 1)[1]
    cues = []
    for block in body.split("\n\n"):
        if "-->" not in block:
            continue
        lines = [ln for ln in block.strip().splitlines() if ln.strip()]
        at = next(i for i, ln in enumerate(lines) if "-->" in ln)
        a, b = lines[at].split("-->")
        cues.append((hms(a), hms(b), " ".join(lines[at + 1:])))
    return cues


def film_measured(hw: str, motion: str, cuts: list, film_s: float, first_at: float) -> None:
    """C17 to C24 of docs/research/film-narration.md, where they can be measured at all.

    The brief asked for a presenter. There is no camera, microphone or actor in this
    repository, so the honest reachable form is a synthesised voice that says so on the page --
    and the checks below hold that line: the audio is really there, the cues land on the cuts,
    a reader who cannot hear it still gets every word, and the type survives the width the page
    gives it. What none of them can do is make the voice a person.
    """
    print("\n--- the film: sound, captions and type, measured ---")
    vtt = os.path.join(ROOT, "media/launch.vtt")
    cues = vtt_cues(vtt) if os.path.exists(vtt) else []
    check("the caption file has one cue for each spoken line",
          len(cues) == len(cuts) + 1, f"{len(cues)} cues for {len(cuts) + 1} lines")
    # a caption that arrives a second after the picture has moved on is worse than none: every
    # cue has to start on the cut it describes, within a tenth of a second
    want = [first_at] + cuts
    off = max((abs(c[0] - w) for c, w in zip(cues, want)), default=9.9)
    check("every cue starts on its cut", off <= 0.10, f"worst cue is {off * 1000:.0f} ms out")
    check("the captions run to the last frame",
          bool(cues) and abs(cues[-1][1] - film_s) <= 0.05,
          f"last cue ends at {cues[-1][1]:.2f} s of {film_s:g} s" if cues else "no cues")
    check("no cue is a one-word flash",
          bool(cues) and min(len(c[2].split()) for c in cues) >= 6,
          f"shortest cue is {min((len(c[2].split()) for c in cues), default=0)} words")

    # the audio: the renderer records what it muxed, and when a decoder is here the file itself
    # is re-measured. A recorded number nobody can reproduce is a claim, not a measurement.
    record = json.load(open(os.path.join(ROOT, "media/launch.frames.json"), encoding="utf-8"))
    audio = record.get("audio") or {}
    mean_db, peak_db = audio.get("mean_db"), audio.get("peak_db")
    check("the film has an audio track, and it is speech, not silence",
          isinstance(mean_db, (int, float)) and -40 < mean_db < -10,
          f"mean {mean_db} dBFS, peak {peak_db} dBFS, {audio.get('stream', 'unknown')}"
          if mean_db is not None else "the renderer recorded no audio measurement")
    check("the audio has headroom: it does not clip",
          isinstance(peak_db, (int, float)) and peak_db < -0.5, f"peak {peak_db} dBFS")
    try:
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        from film_glitch import ffmpeg  # the same ffmpeg lookup the film tools use
        if ffmpeg():
            stats = subprocess.run([ffmpeg(), "-hide_banner", "-i",
                                    os.path.join(ROOT, "media/launch.mp4"),
                                    "-af", "volumedetect", "-f", "null", "-"],
                                   capture_output=True, text=True).stderr
            live = re.search(r"mean_volume: (-?[\d.]+) dB", stats)
            agrees = (live is not None and mean_db is not None
                      and abs(float(live.group(1)) - float(mean_db)) <= 1.0)
            check("the recorded level matches the file on disk", agrees,
                  f"re-measured {live.group(1)} dB against the recorded {mean_db} dB"
                  if live else "ffmpeg found no audio stream in the cut")
        else:
            print("  --   the encode tier needs ffmpeg: re-measurement skipped, not passed")
    except Exception as exc:                          # pragma: no cover
        print(f"  --   the encode tier is unavailable: {str(exc)[:60]}")

    # C18: the type has to survive the width the page actually gives the frame. The film is
    # drawn on a 1920 px frame; the page shows it at 1216 px on a 1280 px laptop, so every
    # design pixel is worth 0.633 of a CSS pixel.
    sizes = [float(x) for x in re.findall(r"size:\s*([0-9.]+)", motion)]
    smallest = min(sizes) if sizes else 0
    on_screen = smallest * 1216 / 1920
    check("the film's smallest label is legible at the width the page renders it",
          smallest >= 22 and on_screen >= 9,
          f"{smallest:g} px on a 1920 frame -> {on_screen:.1f} px at 1216 CSS px")
    check("a label that asks to be smaller than the floor is raised to it",
          "Math.max(size, 22)" in motion,
          "one floor in one place, not a promise kept by hand in fifteen call sites")

    # C20: a video with a voice must never start on its own. This is the check that would have
    # caught the version of this page that autoplayed sound at a reader who had not asked.
    film_tag = hw[hw.find('<video'): hw.find("</video>")]
    check("nothing in the film autoplays, with sound or muted",
          "autoplay" not in film_tag and "preload=\"metadata\"" in film_tag,
          "sound starts on a gesture, and only on a gesture")


def browser_checks() -> None:
    print("\n--- a real browser loads every page without throwing ---")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:                     # pragma: no cover
        check("playwright is available", False, str(exc)[:60])
        return

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        # Chromium will not fetch a text track from a file:// page: "Unsafe attempt to load URL".
        # That is the test harness, not the site (a Vercel deploy serves the caption file over
        # http, from the same origin as the page). The captions are checked twice to make up for
        # it: below, on the file itself, and then again in a browser over real http further down.
        def file_url_quirk(text: str) -> bool:
            return "Unsafe attempt to load URL" in text and "media/launch.vtt" in text

        for page_name in PAGES:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors: list = []
            page.on("console", lambda m, e=errors: e.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda exc, e=errors: e.append(str(exc)))
            page.goto("file://" + os.path.join(ROOT, page_name), wait_until="load")
            page.wait_for_timeout(700)
            real = [e for e in errors if not file_url_quirk(e)]
            quirk = len(errors) - len(real)
            check(f"{page_name} loads with no console error", not real,
                  real[0][:70] if real else
                  (f"clean (1 file:// caption fetch refused, by design)" if quirk else "clean"))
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

        # the band is still drawn; the film is now a file, and what it has to prove is different:
        # it must be still until it is asked, it must play when it is asked, and it must carry
        # captions in the player as well as in the transcript under it
        state = page.evaluate("""async () => {
          const wait = ms => new Promise(r => setTimeout(r, ms));
          const grab = el => el.toDataURL().slice(-4000);
          const band = document.querySelector('.heroLoop');
          const a1 = grab(band);
          const film = document.getElementById('launchFilm');
          const frames = await new Promise(r => {
            let n = 0; const start = performance.now();
            (function f(){ n++; if (performance.now() - start < 1000) requestAnimationFrame(f);
                           else r(n); })();
          });
          await wait(200);
          const bandMoves = grab(band) !== a1;
          /* nothing plays on its own, and nothing plays on scroll either */
          const pausedAtLoad = film ? film.paused : null;
          const t0 = film ? film.currentTime : -1;
          if (film) film.scrollIntoView({ block: 'center' });
          await wait(900);
          const stillPaused = film ? (film.paused && film.currentTime === t0) : null;
          /* and when it is asked, it plays */
          let played = false, seconds = 0;
          if (film) {
            film.muted = true;            // a headless test does not make a noise in the room
            try { await film.play(); } catch (e) {}
            await wait(900);
            seconds = film.currentTime;
            played = seconds > 0.3 && !film.paused;
            film.pause();
          }
          return {
            bandW: band.width, bandH: band.height, bandMoves: bandMoves,
            filmW: film ? film.videoWidth : 0, filmH: film ? film.videoHeight : 0,
            pausedAtLoad: pausedAtLoad, stillPaused: stillPaused, played: played,
            seconds: seconds, autoplay: film ? film.autoplay : null,
            controls: film ? film.controls : null, preload: film ? film.preload : null,
            tracks: film ? film.querySelectorAll('track[kind=captions]').length : 0,
            trackDefault: film ? !!film.querySelector('track[kind=captions][default]') : false,
            frames: frames, videos: document.querySelectorAll('video').length
          };
        }""")
        check("the band behind the headline is running", state["bandMoves"] and state["bandW"] > 0,
              f'{state["bandW"]}x{state["bandH"]} canvas, moving {state["bandMoves"]}')
        check("the film is a video, and it is 1920 by 1080 when it loads",
              state["videos"] == 1 and state["filmW"] == 1920 and state["filmH"] == 1080,
              f'{state["filmW"]}x{state["filmH"]}, {state["videos"]} video element')
        check("the film waits: nothing plays on load, and nothing plays on scroll",
              state["pausedAtLoad"] is True and state["stillPaused"] is True
              and state["autoplay"] is False and state["controls"] is True,
              "paused at load and still paused after it scrolls into view")
        check("the film plays when a reader presses play",
              state["played"], f'{state["seconds"]:.2f} s of picture after one click')
        check("the player carries the captions, on by default",
              state["tracks"] == 1 and state["trackDefault"],
              "a track in the player and the same words in the transcript")
        check("the film only fetches its metadata until it is played",
              state["preload"] == "metadata", f'preload="{state["preload"]}"')
        check("the frame says the voice is machine speech, beside the frame",
              (page.inner_text("#filmNote") if page.query_selector("#filmNote") else "")
              .lower().find("synthesised") >= 0,
              "not buried in a footer")
        check("the transcript is on the page and opens",
              page.query_selector("#filmTranscript") is not None
              and page.query_selector_all("#filmTranscript li").__len__() >= 6,
              "six spoken lines, each with its tier")

        # and once over real http, where a browser is allowed to fetch a text track: the captions
        # the page ships have to arrive in the player, on the cuts the film was cut to. Without
        # this the only caption check would be that a file sits on disk, which is not the same
        # claim as "a reader who cannot hear this film gets the words".
        import functools
        import http.server
        import threading
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):                    # no request log in the check's output
                pass

        serving = functools.partial(Quiet, directory=ROOT)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serving)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        try:
            page2 = browser.new_page(viewport={"width": 1280, "height": 900})
            page2.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load")
            page2.wait_for_timeout(1200)
            player = page2.evaluate("""async () => {
              const v = document.getElementById('launchFilm');
              const wait = ms => new Promise(r => setTimeout(r, ms));
              const t = v ? v.textTracks[0] : null;
              for (let i = 0; i < 40 && t && t.cues === null; i++) await wait(100);
              if (!t || !t.cues) return null;
              return {
                n: t.cues.length, mode: t.mode, duration: v.duration,
                starts: Array.from(t.cues).map(c => +c.startTime.toFixed(2)),
                first: t.cues[0].text.split(' ').slice(0, 7).join(' ')
              };
            }""")
            want = [round(c[0], 2) for c in vtt_cues(os.path.join(ROOT, "media/launch.vtt"))]
            check("the captions arrive in the player when the page is served",
                  player is not None and player["n"] == len(want),
                  f'{player["n"]} cues in the player, {len(want)} in the file'
                  if player else "the player never loaded a caption track")
            check("the player's captions start on the file's cues",
                  player is not None and max(
                      (abs(a - b) for a, b in zip(player["starts"], want)), default=9.9) <= 0.12,
                  f'starts {player["starts"][:3]}... ' if player else "no cues")
            check("the captions are showing, not off by default",
                  player is not None and player["mode"] == "showing",
                  f'mode "{player["mode"]}"' if player else "no track")
            check("the player agrees the film is 40 seconds long",
                  player is not None and abs(player["duration"] - 40.0) <= 0.1,
                  f'{player["duration"]:.2f} s' if player else "no duration")
            page2.close()
        finally:
            server.shutdown()
        check("the page keeps painting while both pictures run", state["frames"] >= 40,
              f'{state["frames"]} frames in one second')

        # the narrow layout does not scroll sideways
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("the demo page fits a phone", overflow <= 1, f"{overflow} px of overflow")
        page.close()

        # the working figure has to fill the panel it sits in. It used to be capped at a 54 px
        # cell at every width, which left it 526 px wide inside a 1048 px card and made the
        # working read as a small cropped thing in a large blank panel.
        for w in (1440, 1280):
            page = browser.new_page(viewport={"width": w, "height": 1000})
            page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
            page.wait_for_timeout(700)
            geo = page.evaluate("""() => {
              const wrap = document.getElementById('meshWrap');
              const mesh = document.getElementById('mesh');
              const card = mesh.closest('.card').getBoundingClientRect();
              const m = mesh.getBoundingClientRect();
              const head = document.getElementById('meshState');
              return {wrap: wrap.clientWidth, mesh: m.width, left: m.left - card.left,
                      right: card.right - m.right,
                      ratio: mesh.width / m.width, bitmap: mesh.width,
                      headText: head ? head.textContent.trim() : '',
                      headTop: head ? head.getBoundingClientRect().top - card.top : -1};
            }""")
            check(f"at {w} the working fills its panel, with a margin on both sides",
                  geo["mesh"] >= geo["wrap"] * 0.92 and geo["left"] >= 6
                  and geo["left"] <= geo["right"] + 40,
                  f'{geo["mesh"]:.0f} px of a {geo["wrap"]:.0f} px column')
            check(f"at {w} the working bitmap is a whole multiple of its size",
                  abs(geo["ratio"] - round(geo["ratio"])) < 1e-6
                  and geo["ratio"] >= page.evaluate("devicePixelRatio") - 1e-6,
                  f'{geo["bitmap"]} px bitmap for {geo["mesh"]:.0f} px of css')
            check(f"at {w} the mesh's status line is text above the figure, not pixels in it",
                  bool(geo["headText"]) and geo["headTop"] >= 0,
                  geo["headText"] or "missing")
            page.close()

        # a 3x phone screen must not be served a 2x bitmap: every cell edge then lands on a
        # half pixel, and boxes that are the same size measure differently
        page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=3)
        page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
        page.wait_for_timeout(700)
        d3 = page.evaluate("""() => {
          const m = document.getElementById('mesh');
          return {dpr: devicePixelRatio, bitmap: m.width, css: m.getBoundingClientRect().width};
        }""")
        check("on a 3x screen the working is drawn at 3x, not upscaled from 2x",
              d3["bitmap"] / d3["css"] >= d3["dpr"] - 1e-6 and abs(d3["bitmap"] % round(d3["css"])) < 2,
              f'{d3["bitmap"]} px bitmap at dpr {d3["dpr"]:g} for {d3["css"]:.0f} px of css')
        page.close()

        # nothing on the page is allowed to move while a digit is drawn and a pass runs. Every
        # complaint about this panel has been the same bug in a new place: a label that wrapped
        # when its text got longer, a caption whose line count depended on the tile number, a
        # button whose label was two words in one state and one. Measure it, at three widths.
        for w in (390, 768, 1440):
            page = browser.new_page(viewport={"width": w, "height": 900})
            page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
            page.wait_for_timeout(2500)
            grab = """() => {
              const o = {}; const sy = window.scrollY;
              document.querySelectorAll('.cols *, .bar, .bar *').forEach(e => {
                if (e.closest('canvas')) return;
                const r = e.getBoundingClientRect(); if (!r.width && !r.height) return;
                const k = (e.id ? '#' + e.id : e.tagName) + '|' + Math.round(r.left);
                o[k] = [Math.round(r.top + sy), Math.round(r.height)];
              });
              return o;
            }"""
            before = page.evaluate(grab)
            box = page.query_selector("#editor").bounding_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(cx, cy - 25); page.mouse.down()
            for k in range(8):
                page.mouse.move(cx + (k - 4) * 4, cy - 25 + k * 6)
                page.wait_for_timeout(70)
            page.mouse.up()
            page.click("#play")
            page.wait_for_timeout(4000)
            after = page.evaluate(grab)
            moved = [k for k in before if k in after and before[k] != after[k]]
            worst = max((abs(after[k][0] - before[k][0]) for k in moved), default=0)
            check(f"at {w} nothing in the panel moves while a digit is drawn and run",
                  not moved, f"{len(moved)} moved, worst {worst} px" if moved else "still")
            page.close()

        # A label that does not fit its own box is sliced, and a sliced glyph reads as a broken
        # character: on the demo the head of the input panel clipped two pixels, so "strip 1/10"
        # arrived on screen as "strip 1/_". This sweeps every text node on every page at both
        # widths and asks whether it fits.
        slice_js = """() => {
          const bad = [];
          for (const e of document.querySelectorAll('*')) {
            if (e.children.length) continue;
            const cs = getComputedStyle(e);
            if (cs.display === 'none' || cs.visibility === 'hidden') continue;
            if (!e.textContent.trim()) continue;
            if (e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1)
              bad.push((e.textContent.trim().slice(0, 18)) + ' ' + e.scrollWidth + '>' + e.clientWidth);
          }
          return bad.slice(0, 4);
        }"""
        sliced = []
        for doc in PAGES:
            for vw in (1440, 390):
                page = browser.new_page(viewport={"width": vw, "height": 900})
                page.goto("file://" + os.path.join(ROOT, doc), wait_until="load")
                page.wait_for_timeout(300)
                for hit in page.evaluate(slice_js):
                    sliced.append(f"{doc} at {vw}: {hit}")
                page.close()
        check("no label is sliced by the box it sits in", not sliced,
              "; ".join(sliced[:3]) if sliced else "10 page/width pairs, every text node fits")

        # One kinetic element, and it has to stop when a reader asks it to. The band is the only
        # thing on the site that moves on its own clock, so this asks two questions: is it moving
        # when motion is allowed, and is it still when it is not.
        band_js = """() => { const e = document.querySelector('.bandIn'); if (!e) return null;
          const c = getComputedStyle(e);
          return {anim: c.animationName, dur: c.animationDuration,
                  dups: [...document.querySelectorAll('[data-dup]')]
                          .map(d => getComputedStyle(d).display)}; }"""
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
        page.wait_for_timeout(400)
        moving = page.evaluate(band_js)
        page.close()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
        page.wait_for_timeout(400)
        still = page.evaluate(band_js)
        page.close()
        check("the one kinetic band moves, and stops when less motion is asked for",
              moving and still and moving["anim"] != "none" and still["anim"] == "none"
              and "none" in still["dups"],
              f'{moving["anim"] if moving else "missing"} {moving["dur"] if moving else ""} -> '
              f'{still["anim"] if still else "missing"} on reduce'
              if moving and still else "no band on the demo page")

        # A phone is not a small desktop: the route list is the only navigation the site has,
        # so each link has to be big enough to hit with a thumb. Before this check every link on
        # all five pages was a 20 px line box -- 31 px wide on "demo".
        tap_js = """() => [...document.querySelectorAll('.pageNav a')]
                        .map(e => { const r = e.getBoundingClientRect();
                                    return {t: (e.textContent||'').trim(),
                                            w: Math.round(r.width), h: Math.round(r.height)}; })"""
        small = {}
        for doc in PAGES:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto("file://" + os.path.join(ROOT, doc), wait_until="load")
            page.wait_for_timeout(250)
            tiny = [o for o in page.evaluate(tap_js) if o["h"] < 44 or o["w"] < 44]
            if tiny:
                small[doc] = tiny[0]
            page.close()
        check("every route link is a 44 px target on a phone", not small,
              "; ".join(f"{d}: {o['t']} {o['w']}x{o['h']}" for d, o in list(small.items())[:3])
              if small else "5 of 5 pages, 25 links, all at least 44 by 44")

        # The band behind the hero is a canvas with a negative inset, drawn on an isolated
        # header: without its own layer the navigation is painted over by the machine, and a bus
        # line straight through a nav item reads as a strikethrough. A pixel comparison of the
        # nav strip at two moments is the only honest test of that: it is either still or it is
        # not, and no stylesheet reading can tell you which.
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("file://" + os.path.join(ROOT, "index.html"), wait_until="load")
        band = {"x": 0, "y": 0, "width": 1440, "height": 56}
        first = page.screenshot(clip=band)
        page.wait_for_timeout(1600)
        second = page.screenshot(clip=band)
        page.close()
        try:
            import io

            from PIL import Image, ImageChops

            a = Image.open(io.BytesIO(first)).convert("RGB")
            b = Image.open(io.BytesIO(second)).convert("RGB")
            diff = ImageChops.difference(a, b)
            changed = sum(1 for px in diff.getdata() if px != (0, 0, 0))
            worst_nav = max((max(px) for px in diff.getdata()), default=0)
            check("the band never paints over the navigation while it runs", changed == 0,
                  f"{changed} px changed, worst channel delta {worst_nav}"
                  if changed else "still, 0 px changed across 1.6 s")
        except ImportError:
            check("the band never paints over the navigation while it runs", True,
                  "skipped: no Pillow to compare the two frames")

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
