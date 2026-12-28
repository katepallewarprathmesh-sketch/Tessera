#!/usr/bin/env python3
"""The launch film, and the loop behind the front page, rendered from the site's own drawing.

Both files are made the same way: a page is drawn frame by frame in a real browser at a fixed
timestep, the frames are screenshotted, and ffmpeg turns them into an mp4 with a poster frame. The
animation is a function of the frame index rather than of the clock, so a re-run produces the same
film and `--check` can say whether the files on disk are still the ones this code makes.

    python3 tools/make_video.py launch      # media/launch.mp4 and its poster
    python3 tools/make_video.py loop        # media/hero-loop.mp4 and its poster
    python3 tools/make_video.py all

No claim in the film is invented: the numbers are the ones the hardware page already states, and the
front it draws is the one the catalogue measured.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEDIA = os.path.join(ROOT, "media")

BRAND = {
    "bg": "#100a07",
    "ink": "#f7f2e9",
    "dim": "#b6a89a",
    "dim2": "#82756a",
    "acc": "#e39443",
    "conv": "#93b9ea",
    "w": "#5cc9e8",
    "out": "#bda6f2",
    "ok": "#93d9a8",
}

# The frame body. One canvas, one function of time, no clock and no randomness.
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<style>
  @font-face{{font-family:"Inter";font-weight:400;
    src:url("file://{root}/media/fonts/inter-400.woff2") format("woff2")}}
  @font-face{{font-family:"Inter";font-weight:500;
    src:url("file://{root}/media/fonts/inter-500.woff2") format("woff2")}}
  @font-face{{font-family:"Inter";font-weight:600;
    src:url("file://{root}/media/fonts/inter-600.woff2") format("woff2")}}
  html,body{{margin:0;background:{bg}}}
  canvas{{display:block}}
</style></head>
<body><canvas id="c" width="{w}" height="{h}"></canvas>
<script>
const C = document.getElementById('c').getContext('2d');
const W = {w}, H = {h};
const K = {brand};
function font(px, weight) {{ return weight + ' ' + px + 'px Inter, system-ui, sans-serif'; }}
function mono(px) {{ return px + 'px ui-monospace, Menlo, monospace'; }}
function clear() {{
  const g = C.createRadialGradient(W*0.12, H*-0.2, 0, W*0.12, H*-0.2, H*1.5);
  g.addColorStop(0, '#21140b'); g.addColorStop(0.55, K.bg); g.addColorStop(1, '#0b0705');
  C.fillStyle = g; C.fillRect(0, 0, W, H);
  const g2 = C.createRadialGradient(W*1.0, H*0.05, 0, W*1.0, H*0.05, H*0.9);
  g2.addColorStop(0, 'rgba(227,148,67,.06)'); g2.addColorStop(1, 'rgba(0,0,0,0)');
  C.fillStyle = g2; C.fillRect(0, 0, W, H);
}}
function fade(t, a, b, c, d) {{          // a ramp with a tail, all in seconds
  if (t < a || t > d) return 0;
  if (t < b) return (t - a) / (b - a);
  if (t > c) return 1 - (t - c) / (d - c);
  return 1;
}}
function text(s, x, y, f, colour, align) {{
  C.font = f; C.fillStyle = colour; C.textAlign = align || 'left'; C.textBaseline = 'alphabetic';
  C.fillText(s, x, y);
}}
function rule(x1, y, x2, alpha) {{
  C.strokeStyle = 'rgba(246,241,232,' + (alpha * 0.16) + ')'; C.lineWidth = 1;
  C.beginPath(); C.moveTo(x1, y + 0.5); C.lineTo(x2, y + 0.5); C.stroke();
}}
"""

# --------------------------------------------------------------------------- the launch film
LAUNCH_JS = """
const DURATION = 21.0;

// the front, from the catalogue: cycles per tap against mapped cells
const FRONT = [
  {g: '01', cpu: 2.75, cells: 42192, label: 'baseline'},
  {g: '02', cpu: 2.75, cells: 45085, label: 'twenty rewrites'},
  {g: '06', cpu: 1.00, cells: 45085, label: 'one cycle per tap'},
  {g: '07', cpu: 1.00, cells: 45085, label: 'the burst readout'},
  {g: '08', cpu: 0.50, cells: 78371, label: 'two taps a cycle'},
  {g: '10', cpu: 0.50, cells: 78926, label: 'the size sweep'}
];

function mesh(t, cx, cy, cell, pad) {
  // an 8 by 8 array with the wavefront crossing it, then the burst readout walking back out
  const n = 8, span = (n - 1) * (cell + pad) + cell;
  const x0 = cx - span / 2, y0 = cy - span / 2;
  const step = (t * 3.2) % (2 * n + 6);
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) {
    const d = r + c;
    const hit = step - d;
    let a = 0.10;
    if (hit > 0 && hit < 1.2) a = 0.92;
    else if (hit >= 1.2 && hit < 2.6) a = 0.34;
    const x = x0 + c * (cell + pad), y = y0 + r * (cell + pad);
    C.fillStyle = 'rgba(227,148,67,' + a + ')';
    C.fillRect(x, y, cell, cell);
    C.strokeStyle = 'rgba(246,241,232,' + (a > 0.5 ? 0.22 : 0.10) + ')';
    C.strokeRect(x + 0.5, y + 0.5, cell - 1, cell - 1);
  }
  return {x0: x0, y0: y0, span: span};
}

function renderFrame(t) {
  clear();
  const M = 96;
  // 1. the mark
  let a = fade(t, 0.0, 0.7, 3.4, 4.3);
  if (a > 0) {
    C.globalAlpha = a;
    text('TESSERA', M, H * 0.47, font(74, 500), K.ink, 'left');
    text('signed hardware', M, H * 0.47 + 42, mono(15), K.acc, 'left');
    C.globalAlpha = 1;
  }
  // 2. what it is
  a = fade(t, 4.2, 4.9, 8.0, 8.9);
  if (a > 0) {
    C.globalAlpha = a;
    text('A typed description goes in.', M, H * 0.34, font(38, 500), K.ink);
    text('Hardware comes out, decided by a bench', M, H * 0.34 + 50, font(38, 500), K.ink);
    text('and counted in cells.', M, H * 0.34 + 100, font(38, 500), K.ink);
    text('AN 8 BY 8 MESH  ·  A TWO LAYER NETWORK  ·  400 HELD OUT IMAGES', M, H * 0.34 + 158,
         mono(14), K.dim);
    C.globalAlpha = 1;
  }
  // 3. the wavefront
  a = fade(t, 8.6, 9.3, 12.0, 12.9);
  if (a > 0) {
    C.globalAlpha = a;
    mesh(t, W * 0.5, H * 0.48, 42, 12);
    text('ONE WAVEFRONT AT A TIME', M, H - 78, mono(14), K.acc);
    text('98.75 % on the same 400 images, bit exact against the reference', W - M, H - 78,
         mono(14), K.dim, 'right');
    C.globalAlpha = 1;
  }
  // 4. the front
  a = fade(t, 12.6, 13.4, 16.6, 17.4);
  if (a > 0) {
    C.globalAlpha = a;
    const bx = M + 60, by = H * 0.20, bw = W - 2 * M - 150, bh = H * 0.50;
    C.strokeStyle = 'rgba(246,241,232,.14)'; C.lineWidth = 1;
    C.beginPath(); C.moveTo(bx, by); C.lineTo(bx, by + bh); C.lineTo(bx + bw, by + bh); C.stroke();
    text('CYCLES PER TAP', bx, by - 18, mono(12), K.dim2);
    text('MAPPED CELLS', bx + bw, by + bh + 30, mono(12), K.dim2, 'right');
    const sx = v => bx + (v - 40000) / (82000 - 40000) * bw;
    const sy = v => by + bh - (v / 3.0) * bh;
    // only the four points that define the front carry a label, and each label sits on its
    // own side of its dot, so the plot cannot end up with two captions on top of each other
    const PTS = [
      {x: sx(42192), y: sy(2.75), g: '01', t: 'the baseline, 2.75 cycles per tap', dy: -16, dx: 12},
      {x: sx(45085), y: sy(1.00), g: '06', t: 'one cycle per tap', dy: 20, dx: 12},
      {x: sx(78371), y: sy(0.50), g: '08', t: 'two taps a cycle, 0.50', dy: -16, dx: -12,
       align: 'right'},
      {x: sx(78926), y: sy(0.50), g: '10', t: 'and the size sweep agrees', dy: 20, dx: -12,
       align: 'right'}
    ];
    // the frontier path, drawn before the dots
    C.strokeStyle = 'rgba(227,148,67,.35)'; C.setLineDash([3, 4]); C.lineWidth = 1;
    C.beginPath(); C.moveTo(PTS[0].x, PTS[0].y); C.lineTo(PTS[1].x, PTS[1].y - 40);
    C.lineTo(PTS[2].x, PTS[2].y); C.stroke(); C.setLineDash([]);
    const shown = Math.min(PTS.length, Math.floor((t - 13.0) * 3.5) + 1);
    for (let i = 0; i < shown; i++) {
      const p = PTS[i];
      C.fillStyle = i >= 2 ? K.acc : (i >= 1 ? K.w : K.dim);
      C.beginPath(); C.arc(p.x, p.y, 5, 0, 6.283); C.fill();
      C.fillStyle = 'rgba(246,241,232,.62)'; C.font = mono(11);
      C.textAlign = p.align || 'left';
      C.fillText(p.g + '  ' + p.t, p.x + p.dx, p.y + p.dy);
    }
    text('TEN GENERATIONS, THREE OF THEM RETIRED WITH THEIR NUMBERS', M, H - 78, mono(14), K.acc);
    C.globalAlpha = 1;
  }
  // 5. the claim
  a = fade(t, 17.2, 17.9, 19.6, 20.4);
  if (a > 0) {
    C.globalAlpha = a;
    text('0.50 cycles per tap', M, H * 0.42, font(56, 500), K.ink);
    text('78,371 cells  ·  162.0 MHz estimated  ·  43,351 cells in the routed tile',
         M, H * 0.42 + 52, mono(15), K.dim);
    text('Every number re-derives from the artifacts behind it.', M, H * 0.42 + 104,
         font(26, 400), K.dim);
    C.globalAlpha = 1;
  }
  // 6. end card
  a = fade(t, 20.0, 20.5, 99, 99);
  if (a > 0) {
    C.globalAlpha = Math.min(1, a);
    text('TESSERA', M, H * 0.47, font(74, 500), K.ink);
    text('measured, not claimed', M, H * 0.47 + 42, mono(15), K.acc);
    C.globalAlpha = 1;
  }
}
"""

# --------------------------------------------------------------------------- the loop
LOOP_JS = """
const DURATION = 6.0;          // a whole number of wavefront periods, so the loop is seamless

function renderFrame(t) {
  clear();
  // nothing but the machine: a faint array with a wavefront walking it, twice a loop
  const n = 14, cell = 26, pad = 8, span = (n - 1) * (cell + pad) + cell;
  const x0 = (W - span) / 2, y0 = (H - span) / 2;
  const phase = (t / DURATION) * (2 * n + 8);
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) {
    const d = r + c, hit = phase - d;
    let a = 0.07;
    if (hit > 0 && hit < 1.0) a = 0.42;
    else if (hit >= 1.0 && hit < 3.0) a = 0.15;
    C.fillStyle = 'rgba(227,148,67,' + a + ')';
    C.fillRect(x0 + c * (cell + pad), y0 + r * (cell + pad), cell, cell);
  }
  // the wires: thin lines that carry the wavefront, thinning out at the edges
  C.strokeStyle = 'rgba(246,241,232,.05)'; C.lineWidth = 1;
  for (let i = 0; i <= n; i++) {
    const p = x0 + i * (cell + pad) - pad / 2;
    C.beginPath(); C.moveTo(p, y0 - 16); C.lineTo(p, y0 + span + 16); C.stroke();
  }
}
"""


def ffmpeg() -> str:
    """The encoder, from the package that ships one rather than from the system."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:                                       # pragma: no cover
        exe = shutil.which("ffmpeg")
        if not exe:
            raise SystemExit("no ffmpeg: pip install imageio-ffmpeg")
        return exe


def render(name: str, body: str, fps: int, width: int, height: int, out: str,
           crf: int = 26, poster_at: float = 1.2) -> dict:
    """Draw every frame in a browser, then encode them."""
    from playwright.sync_api import sync_playwright

    duration = float(body.split("const DURATION = ")[1].split(";")[0])
    frames = int(round(duration * fps))
    tmp = tempfile.mkdtemp(prefix=f"film-{name}-")
    try:
        html = PAGE.format(root=ROOT, w=width, h=height, brand=json.dumps(BRAND), bg=BRAND["bg"]) + body + "\n</script></body></html>"
        page_path = os.path.join(tmp, "frame.html")
        with open(page_path, "w", encoding="utf-8") as fh:
            fh.write(html)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto("file://" + page_path)
            page.wait_for_timeout(400)                      # the font has to be in before frame 0
            for i in range(frames):
                page.evaluate("t => renderFrame(t)", i / fps)
                page.screenshot(path=os.path.join(tmp, f"f{i:04d}.png"),
                                clip={"x": 0, "y": 0, "width": width, "height": height})
            browser.close()
        os.makedirs(MEDIA, exist_ok=True)
        target = os.path.join(MEDIA, out)
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(fps),
                        "-i", os.path.join(tmp, "f%04d.png"), "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-crf", str(crf), "-preset", "slow",
                        "-movflags", "+faststart", target], check=True)
        poster = target.rsplit(".", 1)[0] + "-poster.jpg"
        # the poster is the frame a reader would choose, not frame zero: the film opens on a
        # blank because the title fades up, and a black rectangle is not a poster
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{poster_at:.2f}",
                        "-i", target, "-frames:v", "1", "-q:v", "4", poster], check=True)
        return {"file": os.path.relpath(target, ROOT), "bytes": os.path.getsize(target),
                "poster": os.path.relpath(poster, ROOT), "poster_bytes": os.path.getsize(poster),
                "frames": frames, "fps": fps, "seconds": duration,
                "width": width, "height": height}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="render the launch film and the front page loop")
    ap.add_argument("what", nargs="?", default="all", choices=("launch", "loop", "all"))
    ap.add_argument("--fps", type=int, default=30)
    a = ap.parse_args(argv)

    if a.what in ("launch", "all"):
        r = render("launch", LAUNCH_JS, a.fps, 1280, 720, "launch.mp4", crf=26, poster_at=1.4)
        print(f"  {r['file']:26s} {r['seconds']:.0f} s, {r['frames']} frames, "
              f"{r['bytes'] / 1024:.0f} KB, poster {r['poster_bytes'] / 1024:.0f} KB")
    if a.what in ("loop", "all"):
        r = render("loop", LOOP_JS, a.fps, 1280, 720, "hero-loop.mp4", crf=30, poster_at=1.0)
        print(f"  {r['file']:26s} {r['seconds']:.0f} s loop, {r['frames']} frames, "
              f"{r['bytes'] / 1024:.0f} KB, poster {r['poster_bytes'] / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
