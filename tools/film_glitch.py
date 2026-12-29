#!/usr/bin/env python3
"""Does the film flicker when the shot changes?

The launch film is an edit: five shots, five cuts. A cut is meant to read as "new shot", and the
way this film does that is a warm hairline that sweeps down the frame -- which is the right idea
and, at 24 frames a second, was the wrong speed. The sweep crossed the whole frame in about a
thirtieth of a second, so the encoder sampled its bright core exactly once and the cut arrived as a
one-frame flash. On a phone in daylight nobody names it; on a laptop in a dark room it looks like a
glitch, which is what a reader reported.

So the film is measured the way everything else here is measured. Two numbers per frame pair:

- **flash**: the frame's mean brightness against the mean of its four neighbours. A single-frame
  excursion that returns to trend is a strobe, not a transition. Film grain and the drift of the key
  light sit around 0.2 luma units; a flash is an order of magnitude more.
- **jump**: the frame-to-frame difference against the local median difference. A cut raises this
  legitimately (the picture really does change), so this one is reported and not failed on -- it is
  the second opinion that says where the flashes are.

    python3 tools/film_glitch.py            # measure media/launch.mp4
    python3 tools/film_glitch.py --quiet    # one line, for the test suite

Exit code is 1 when a frame flashes. A film that stutters is a bug in the film, not a taste.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILM = os.path.join(ROOT, "media", "launch.mp4")

PROBE_W, PROBE_H = 480, 270      # enough to see a full-frame flash, small enough to be instant
FLASH_LIMIT = 1.5                # mean luma units; the grain floor is about 0.2, a strobe is 3.6
NEIGHBOURS = 2                   # frames either side used for the local trend


def ffmpeg() -> str:
    try:
        import imageio_ffmpeg
    except ImportError:
        sys.exit("pip install imageio-ffmpeg  (there is no ffmpeg on PATH)")
    return imageio_ffmpeg.get_ffmpeg_exe()


def frames(path: str) -> np.ndarray:
    """The film as a grey array, one entry per frame."""
    tmp = tempfile.mkdtemp(prefix="tessera-glitch-")
    raw = os.path.join(tmp, "grey.raw")
    try:
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", path,
                        "-vf", f"scale={PROBE_W}:{PROBE_H},format=gray",
                        "-f", "rawvideo", raw], check=True)
        a = np.fromfile(raw, dtype=np.uint8)
    finally:
        for f in os.listdir(tmp):
            os.unlink(os.path.join(tmp, f))
        os.rmdir(tmp)
    n = a.size // (PROBE_W * PROBE_H)
    return a[:n * PROBE_W * PROBE_H].reshape(n, PROBE_H, PROBE_W).astype(np.float64)


def measure(a: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    luma = a.mean(axis=(1, 2))
    diff = np.abs(np.diff(a, axis=0))
    mad = diff.mean(axis=(1, 2))
    n = len(luma)
    dev = np.zeros(n)
    for i in range(n):
        lo, hi = max(0, i - NEIGHBOURS), min(n, i + NEIGHBOURS + 1)
        others = np.concatenate([luma[lo:i], luma[i + 1:hi]])
        if len(others) >= 2:
            dev[i] = luma[i] - float(np.median(others))
    return luma, mad, dev


def flashes(luma: np.ndarray, dev: np.ndarray) -> list[tuple[int, float]]:
    """A single-frame excursion: it leaves the trend and comes straight back.

    Being off the local trend is not enough to be a strobe. A beat that fades out and the next
    that fades in makes a shallow V, eight or ten frames wide, and a V is a transition. The mark of
    a strobe is that the frame recovers most of its excursion on *both* sides inside one frame --
    light arrives and leaves again before the eye has a chance to read it as movement.
    """
    out = []
    for i in range(1, len(luma) - 1):
        if abs(dev[i]) <= FLASH_LIMIT:
            continue
        before = luma[i] - luma[i - 1]
        after = luma[i + 1] - luma[i]
        if before * after >= 0:
            continue                                  # monotone: it is going somewhere
        if min(abs(before), abs(after)) < 0.5 * abs(dev[i]):
            continue                                  # a V, not a strobe
        out.append((i, float(dev[i])))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--film", default=FILM)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    if not os.path.exists(a.film):
        print(f"  FAIL {os.path.relpath(a.film, ROOT)} is missing")
        return 1

    frames_ = frames(a.film)
    luma, mad, dev = measure(frames_)
    hits = flashes(luma, dev)
    fps = 24.0
    duration = len(luma) / fps

    if not a.quiet:
        print(f"  {os.path.relpath(a.film, ROOT)}: {len(luma)} frames, {duration:.2f} s at {fps:g} fps")
        print(f"  grain floor: mean |deviation| {np.median(np.abs(dev)):.2f} luma units, "
              f"mean frame-to-frame difference {np.median(mad):.2f}")
        print(f"  the film is allowed {FLASH_LIMIT:.1f} luma units of single-frame excursion")
        print()
        if hits:
            print("  frame   time     deviation   brightness   verdict")
            for i, d in hits:
                print(f"  {i:5d}  {i / fps:5.2f} s  {d:+9.2f}   {luma[i]:9.2f}   "
                      f"{'flash' if d > 0 else 'dip'}")
            print()
            print(f"  {len(hits)} frames flash. A cut is an edit; a bright frame that lasts one")
            print("  twenty-fourth of a second is a strobe, and it reads as a glitch.")
        else:
            print("  no frame leaves the trend and returns inside a frame: the film does not strobe")
        moves = []
        for i in range(1, len(mad) - 1):
            lo, hi = max(0, i - 6), min(len(mad), i + 7)
            local = float(np.median(np.concatenate([mad[lo:i], mad[i + 1:hi]])))
            if mad[i] > 2.5 and mad[i] > 2.0 * local:
                moves.append((i, mad[i], local))
        if moves:
            print()
            print("  frames where the picture changes a lot (reported, not failed -- these are the cuts):")
            for i, m, local in moves:
                print(f"  {i:5d}  {i / fps:5.2f} s  difference {m:5.2f} ({m / max(local, 1e-6):.1f}x its neighbours)")
    else:
        print(f"film: {len(luma)} frames, {len(hits)} flashing")

    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
