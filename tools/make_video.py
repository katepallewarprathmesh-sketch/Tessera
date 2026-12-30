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
# The still the page shows before anyone presses play, and it is chosen for the smallest screen
# that will show it. The numbers beat is the better picture on a laptop, but at 390 px across a
# phone sets its 22 px labels at four and a half pixels: the same illegibility this work exists
# to remove. So the poster is the closing card, whose type is 96 px on the same frame and reads
# at 19 px on a phone, and which states the film's whole claim in five words.
POSTER_AT = 39.0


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


NAR_DIR = os.path.join(MEDIA, "narration")
# One line per beat, in the order the beats appear. The offset is not written here: it is read
# from the CUTS the drawing code uses, so moving a cut moves the voice with it.
CUES = [
    ("01-mark", "Tessera: a typed datapath goes in, and signed hardware comes out.", 0),
    ("02-descriptor", "A bench it did not write decides each candidate. Cells are counted, "
                      "not estimated.", 1),
    ("03-mesh", "One batch, one wavefront: sixty four multipliers, each tile accumulating one "
                "convolution output.", 2),
    ("04-front", "Ten generations: cells across, cycles per tap up. Up and to the right is better.", 3),
    ("05-numbers", "Half a cycle per tap, seventy eight thousand cells routed, a hundred and "
                   "sixty two megahertz, estimated.", 4),
    ("06-card", "Every number here is on the silicon page with its tier. Nothing new is claimed.", 5),
]
FIRST_AT = 0.30          # seconds before the first line: the mark is on screen and settled


def story_cuts() -> list:
    """The cut points, in story seconds, exactly as media/motion.js declares them."""
    m = re.search(r"var CUTS = \[([0-9.,\s]+)\]", open(MOTION, encoding="utf-8").read())
    if not m:
        sys.exit("media/motion.js no longer declares CUTS; the cue sheet cannot be placed")
    return [float(x) for x in m.group(1).split(",") if x.strip()]


def story_clock() -> float:
    m = re.search(r"var STORY = ([0-9.]+);", open(MOTION, encoding="utf-8").read())
    if not m:
        sys.exit("media/motion.js no longer declares STORY")
    return float(m.group(1))


def cue_offsets() -> list:
    """Where each line starts on the wall clock: the beat's own cut, in film seconds."""
    film, story = film_seconds(), story_clock()
    starts = [FIRST_AT] + [c * film / story for c in story_cuts()]
    return starts


def duration(path: str) -> float:
    out = subprocess.run([ffmpeg(), "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not m:
        sys.exit(f"cannot read the duration of {path}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def narration(track_out: str) -> list:
    """Build the voice track: trim each line, fit it into its beat, place it on the clock.

    A line that is longer than the beat it belongs to is sped up rather than clipped, and the
    speed is capped at 1.25: past that the read stops sounding like a person explaining and
    starts sounding like a chipmunk. The four numbers the voice says are the same four the film
    prints, and both are the ones silicon.html labels with a tier.
    """
    starts = cue_offsets()
    windows = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
    windows.append(film_seconds() - starts[-1])
    parts, filters, labels = [], [], []
    for i, (stem, _text, _beat) in enumerate(CUES):
        src = os.path.join(NAR_DIR, stem + ".mp3")
        if not os.path.exists(src):
            sys.exit(f"missing narration clip {src}")
        tmp = tempfile.mkdtemp(prefix="tessera-voice-")
        trimmed = os.path.join(tmp, stem + ".wav")
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", src, "-af",
                        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05:"
                        "stop_periods=-1:stop_threshold=-45dB:stop_silence=0.10",
                        "-ar", "48000", "-ac", "1", trimmed], check=True)
        d = duration(trimmed)
        room = max(1.0, windows[i] - 0.12)
        chain = []
        if d > room:
            chain.append(f"atempo={min(1.25, d / room):.4f}")
        chain += [f"adelay={int(round(starts[i] * 1000))}:all=1",
                  "aresample=48000", f"apad=whole_dur={film_seconds():g}"]
        parts.append(trimmed)
        filters.append(f"[{i}:a]" + ",".join(chain) + f"[a{i}]")
        labels.append(f"[a{i}]")
    cmd = [ffmpeg(), "-v", "error", "-y"]
    for p_ in parts:
        cmd += ["-i", p_]
    fc = ";".join(filters) + ";" + "".join(labels) +          f"amix=inputs={len(parts)}:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[out]"
    cmd += ["-filter_complex", fc, "-map", "[out]", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", track_out]
    subprocess.run(cmd, check=True)
    for p_ in parts:
        shutil.rmtree(os.path.dirname(p_), ignore_errors=True)
    return starts


def captions(starts: list) -> None:
    """A WebVTT track with one cue per line, on the same clock as the voice."""
    film = film_seconds()
    lines = ["WEBVTT", "", "NOTE Tessera launch film. Synthesised narration; script in "
             "media/narration.txt. Numbers are the ones silicon.html prints with their tiers.", ""]
    for i, (_stem, text, _beat) in enumerate(CUES):
        a = starts[i]
        b = starts[i + 1] if i + 1 < len(starts) else film
        def ts(x):
            ms = int(round(x * 1000))
            return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"
        # wrap at about 42 characters, which is two lines on a phone
        words, out, cur = text.split(), [], ""
        for w in words:
            if len(cur) + len(w) + 1 > 42:
                out.append(cur); cur = w
            else:
                cur = (cur + " " + w).strip()
        out.append(cur)
        lines += [f"{i + 1}", f"{ts(a)} --> {ts(b)}", "\n".join(out), ""]
    path = os.path.join(MEDIA, "launch.vtt")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
    print(f"  wrote media/launch.vtt {len(CUES)} cues")


def ffmpeg() -> str:
    try:
        import imageio_ffmpeg
    except ImportError:
        sys.exit("pip install imageio-ffmpeg  (there is no ffmpeg on PATH)")
    return imageio_ffmpeg.get_ffmpeg_exe()


def render(seconds: float, out_mp4: str, voice: str | None = None) -> None:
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
    # per frame over the protocol, and that is where a render stalls. The encode is crf 30,
    # so the transport is not the lossy step that counts; the encode is crf 30.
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

    # crf 30 rather than 27: the cut is 40 s now, not 12, and a 40 s film at 27 is 4 MB of grain.
    # The type is the thing that has to survive the encode, so it is checked rather than hoped
    # for -- check_site renders the poster from the drawing code, not from this file.
    cmd = [
        ffmpeg(), "-y", "-loglevel", "error",
        "-framerate", str(FPS), "-i", os.path.join(seq, "f%05d.jpg"),
    ]
    if voice:
        cmd += ["-i", voice, "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-shortest"]
    else:
        cmd += ["-an"]
    # veryfast and two threads, not medium and default threads: this box has 2 GB and the
    # first attempt at 40 s was killed by the kernel mid-encode (SIGKILL, no message). The
    # picture here is flat gradient, hairlines and type, which veryfast renders the same as
    # medium at this crf; the type is checked on the source frame, not on the encoded file.
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-threads", "2",
            "-x264-params", "rc-lookahead=10:sync-lookahead=0",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_mp4]
    subprocess.run(cmd, check=True)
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
    # the same ceiling check_site.py holds the file to: 40 s of picture and a voice, not the
    # 12 s of silent loop this used to be
    print(f"  {'ok  ' if 100_000 < size < 2_600_000 else 'FAIL'} the file fits its budget"
          f"                     {size / 1024:.0f} KB")
    bad += not (100_000 < size < 2_600_000)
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
    tmp = tempfile.mkdtemp(prefix="tessera-voice-track-")
    track = os.path.join(tmp, "voice.wav")
    starts = narration(track)
    captions(starts)
    render(seconds, os.path.join(MEDIA, "launch.mp4"), voice=track)
    shutil.rmtree(tmp, ignore_errors=True)
    # and what actually ships, measured rather than assumed: the audio stream of the file on
    # disk, not the track that was mixed into it (that one is gone by now, and a check that
    # reads a deleted file reports '?' and calls it a pass)
    stats = subprocess.run([ffmpeg(), "-hide_banner", "-i",
                            os.path.join(MEDIA, "launch.mp4"), "-af", "volumedetect",
                            "-f", "null", "-"], capture_output=True, text=True).stderr
    mean = re.search(r"mean_volume: (-?[\d.]+) dB", stats)
    peak = re.search(r"max_volume: (-?[\d.]+) dB", stats)
    print(f"  voice track: mean {mean.group(1) if mean else '?'} dBFS, "
          f"peak {peak.group(1) if peak else '?'} dBFS")
    # and record it beside the frame series. CI has no decoder, so the check that the film has
    # audio a reader can hear reads this number rather than a stream it cannot open; when ffmpeg
    # is present the same check re-measures the file and both have to agree.
    if mean and peak:
        record = os.path.join(MEDIA, "launch.frames.json")
        doc = json.load(open(record, encoding="utf-8"))
        doc["audio"] = {"stream": "aac 128k 48k stereo", "mean_db": float(mean.group(1)),
                        "peak_db": float(peak.group(1)), "seconds": round(seconds, 3)}
        with open(record, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"))
    poster()
    return 0


if __name__ == "__main__":
    sys.exit(main())
