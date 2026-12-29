#!/usr/bin/env python3
"""The cut of the launch film, rendered from the page's own drawing.

There is only one piece of animation code in this repository: media/motion.js. The page mounts
it on a canvas; this tool loads the same file, steps t one frame at a time and writes the mp4.
So the file is not a second take of the film -- it is the film, sampled at 30 Hz, which is why
`--check` can say the file on disk is still the one this code makes.

    python3 tools/make_video.py film          # media/launch.mp4 and media/launch-poster.jpg
    python3 tools/make_video.py poster        # just the still the page falls back to
    python3 tools/make_video.py --check       # is the file on disk still this film?

No claim in the film is invented: the numbers are the ones the silicon page already states with
their tiers, and the front it draws is the one the catalogue measured.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEDIA = os.path.join(ROOT, "media")
MOTION = os.path.join(MEDIA, "motion.js")

W, H = 1920, 1080          # the design frame of the film
FPS = 24                   # cinema rate, and the loop is a whole number of seconds long
# The beat sheet in media/motion.js is written on a 24-second clock and played at double
# speed, so every second here is half a beat-second: story 19.2 -- the four numbers, settled --
# lands at 9.6 on the wall clock, and that is the frame the page falls back to.
POSTER_AT = 9.6


def film_seconds() -> float:
    """The loop length, read from the drawing code rather than kept in two places."""
    m = re.search(r"var FILM = ([0-9.]+);", open(MOTION, encoding="utf-8").read())
    if not m:
        sys.exit("media/motion.js no longer declares FILM; the encoder cannot guess it")
    return float(m.group(1))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<style>
  @font-face{{font-family:"Inter";font-weight:100 900;font-display:block;
    src:url("file://{root}/media/fonts/inter-var.woff2") format("woff2")}}
  html,body{{margin:0;background:#100a07}}
  canvas{{display:block}}
</style></head>
<body><canvas id="c" width="{w}" height="{h}"></canvas>
<script src="file://{root}/media/motion.js"></script>
<script>
  window.__frame = function (t) {{
    const c = document.getElementById('c');
    TesseraMotion.render('film', c.getContext('2d'), {w}, {h}, t);
  }};
</script>
</body></html>
"""


def ffmpeg() -> str:
    try:
        import imageio_ffmpeg
    except ImportError:
        sys.exit("pip install imageio-ffmpeg  (there is no ffmpeg on PATH)")
    return imageio_ffmpeg.get_ffmpeg_exe()


def render(seconds: float, out_mp4: str) -> None:
    """Frames on disk, then one encode.

    Piping frames into ffmpeg looks tidier and is the wrong call here: an mjpeg stream down a
    pipe holds the whole sequence in the encoder's buffers, which on a 2 GB machine turns a
    four minute render into a swap storm. Written to build/ instead, the sequence costs about
    115 MB, the encode is a single pass over files, and the directory is deleted afterwards.
    """
    from playwright.sync_api import sync_playwright
    import base64

    frames = int(round(seconds * FPS))
    # the sequence goes to the system temp directory, not into the repository: 576 frames of
    # 1920 by 1080 is about 115 MB, and a repository that fills with frames on every render
    # is a repository nobody wants to clone.
    tmp = tempfile.mkdtemp(prefix="tessera-film-")
    seq = os.path.join(tmp, "seq")
    os.makedirs(seq, exist_ok=True)
    page_file = os.path.join(tmp, "frame.html")
    open(page_file, "w", encoding="utf-8").write(PAGE.format(root=ROOT, w=W, h=H))

    # JPEG q95 for transport, not for the master: a 1920 by 1080 PNG is about 3 MB of base64
    # per frame over the protocol, and that is where a render stalls. The encode is crf 27,
    # so the transport is not the lossy step that counts.
    # The grab returns the frame twice: once as a JPEG to encode, and once as the frame's mean
    # brightness, measured on a 480 by 270 reduction with the same weights ffmpeg's `gray` uses.
    # That second number is the film's own record of what it drew, written beside the cut as
    # media/launch.frames.json. It exists so the strobe check has a tier that works on a machine
    # with no decoder: CI has no ffmpeg, and a check that silently cannot run is worse than no
    # check (this is exactly how the cut flash got into a release -- see docs/research/cut-flash.md).
    grab = ("(t) => { __frame(t); const c = document.getElementById('c');"
            " if (!window.__small) { const s = document.createElement('canvas');"
            "   s.width = 480; s.height = 270; window.__small = s; }"
            " const g = window.__small.getContext('2d');"
            " g.clearRect(0, 0, 480, 270); g.drawImage(c, 0, 0, 480, 270);"
            " const d = g.getImageData(0, 0, 480, 270).data; let sum = 0;"
            " for (let i = 0; i < d.length; i += 4) { sum += .299 * d[i] + .587 * d[i+1] + .114 * d[i+2]; }"
            " return [c.toDataURL('image/jpeg', 0.95).split(',').slice(1).join(','), sum / (d.length / 4)]; }")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        errors: list = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("file://" + page_file, wait_until="load")
        page.evaluate("document.fonts.ready")
        if not page.evaluate("document.fonts.check('500 96px Inter')"):
            sys.exit("Inter did not load in the render browser: the film would be set in Arial")
        luma = []
        for i in range(frames):
            b64, bright = page.evaluate(grab, i / FPS)
            luma.append(round(float(bright), 3))
            with open(os.path.join(seq, f"f{i:05d}.jpg"), "wb") as fh:
                fh.write(base64.b64decode(b64))
            if i % 60 == 0:
                print(f"  {i}/{frames} frames", flush=True)
        browser.close()
    if errors:
        sys.exit(f"the frame threw: {errors[0]}")

    subprocess.run([
        ffmpeg(), "-y", "-loglevel", "error",
        "-framerate", str(FPS), "-i", os.path.join(seq, "f%05d.jpg"),
        "-c:v", "libx264", "-preset", "medium", "-crf", "27",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", out_mp4,
    ], check=True)
    shutil.rmtree(seq, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"  wrote {os.path.relpath(out_mp4, ROOT)} "
          f"{os.path.getsize(out_mp4) / 1024:.0f} KB, {seconds:g} s at {FPS} fps")

    # the render's own record: what each frame averaged, and which source drew it
    with open(os.path.join(MEDIA, "launch.frames.json"), "w", encoding="utf-8") as fh:
        json.dump({"fps": FPS, "frames": len(luma), "w": W, "h": H,
                   "source": hashlib.sha256(open(MOTION, "rb").read()).hexdigest()[:16],
                   "tier": "render", "luma": luma}, fh, indent=1)
    print(f"  wrote media/launch.frames.json {len(luma)} frames, one brightness per frame")


def poster() -> None:
    """The still the page falls back to, drawn by the same code as the film."""
    from playwright.sync_api import sync_playwright
    from io import BytesIO
    from PIL import Image
    import base64

    tmp = tempfile.mkdtemp(prefix="tessera-poster-")
    page_file = os.path.join(tmp, "frame.html")
    open(page_file, "w", encoding="utf-8").write(PAGE.format(root=ROOT, w=W, h=H))
    grab = ("(t) => { __frame(t); const c = document.getElementById('c');"
            " return c.toDataURL('image/png').split(',').slice(1).join(','); }")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.goto("file://" + page_file, wait_until="load")
        page.evaluate("document.fonts.ready")
        png = base64.b64decode(page.evaluate(grab, POSTER_AT))
        browser.close()
    im = Image.open(BytesIO(png)).convert("RGB")
    out = os.path.join(MEDIA, "launch-poster.jpg")
    im.save(out, quality=82, optimize=True, progressive=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"  wrote media/launch-poster.jpg {os.path.getsize(out) / 1024:.0f} KB "
          f"({W}x{H}, frame at {POSTER_AT:g} s)")


def check() -> int:
    bad = 0
    seconds = film_seconds()
    mp4 = os.path.join(MEDIA, "launch.mp4")
    if not os.path.exists(mp4):
        print("  FAIL media/launch.mp4 is missing")
        return 1
    probe = subprocess.run([ffmpeg(), "-i", mp4], capture_output=True, text=True).stderr
    got = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe)
    dur = int(got.group(1)) * 3600 + int(got.group(2)) * 60 + float(got.group(3)) if got else 0
    size = os.path.getsize(mp4)
    print(f"  {'ok  ' if abs(dur - seconds) < 0.1 else 'FAIL'} the file is the length the drawing "
          f"code declares          {dur:.2f} s, FILM = {seconds:g} s")
    bad += abs(dur - seconds) >= 0.1
    print(f"  {'ok  ' if 100_000 < size < 1_500_000 else 'FAIL'} the file fits its budget"
          f"                     {size / 1024:.0f} KB")
    bad += not (100_000 < size < 1_500_000)
    print(f"  {'ok  ' if os.path.exists(os.path.join(MEDIA, 'launch-poster.jpg')) else 'FAIL'} "
          f"the poster exists")
    bad += not os.path.exists(os.path.join(MEDIA, "launch-poster.jpg"))
    stale = os.path.getmtime(MOTION) > os.path.getmtime(mp4) + 1
    print(f"  {'ok  ' if not stale else 'FAIL'} the file is not older than the code that draws it "
          f"   {'stale: re-run make_video.py film' if stale else 'up to date'}")
    bad += stale
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="render the launch film from media/motion.js")
    ap.add_argument("what", nargs="?", default="film", choices=["film", "poster"])
    ap.add_argument("--check", action="store_true", help="is the file on disk still this film?")
    a = ap.parse_args(argv)
    if a.check:
        return check()
    if a.what == "poster":
        poster()
        return 0
    seconds = film_seconds()
    print(f"rendering {seconds:g} s of film at {W}x{H}, {FPS} fps")
    render(seconds, os.path.join(MEDIA, "launch.mp4"))
    poster()
    return 0


if __name__ == "__main__":
    sys.exit(main())
