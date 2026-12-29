# Empirical research: the film flashes on its own cuts

**Recommendation:** Proceed — the cut transition is measured, and the fix is a correction to the
drawing code, not a taste change. The film's five cuts each produced a one-frame flash of light;
they now sweep a hairline instead, and a check keeps it that way.

## What was reported

A reader said the launch film reads as a glitch when the shot changes: "our video — you can see the
frame changing, a glitch comes while the frame changes." The reference they pointed at is a 34 second
motion-graphics piece whose cuts carry no light event at all.

## Alignment

| Principle or goal | Effect | Evidence |
| --- | --- | --- |
| DP-1, every number states its tier | supports | the defect is stated as a count of frames, not as "it flickers" |
| DP-10, ask the tool that owns the rule | supports | "the film is fine" was never a check; now a decoded frame series is |
| WEB-1 / continuation of the motion rules on the pages | supports | a page may not look broken while it is working; neither may the film |
| DP-2, new capability arrives as a probe with a kill criterion | supports | the sweep was tried at two settings and one was rejected on its measurement |

**Alternatives considered**

1. **Delete the transition and hard cut.** Cleanest technically, but the film's own grammar is that a
   cut is an edit and the sweep is what marks it; removing it makes five shots feel like one long
   take that jumps.
2. **Render at 60 fps.** The flash is 0.03 s of light; at 60 fps it is still 0.03 s of light. Frame
   rate was never the cause — the *duration* was.
3. **Add motion blur in the encoder.** It would smear the flash into a bright two-frame smear, which
   is a different artefact, and it costs a second generation of encoding.
4. **Change nothing and call it a style.** Rejected: it was already reported as a defect by someone
   who did not know how the film was drawn, which is the only review that matters.
5. **Slow the *existing* band down (the first fix attempted).** Measured, kept at a limit: at a
   0.55 s sweep with a 480 px band and 20 % alpha the worst single-frame excursion was 1.48 luma
   units against a 1.5 limit — under the bar, but with nothing left in hand, and it still read as a
   bar of light. Rejected in favour of a hairline.

## Hypothesis and evidence

**Hypothesis:** the flash is not a rendering fault but a timing fault — the cut sweep is timed on the
story clock, which runs at twice the wall clock, so a sweep written as `.26` seconds is `.13` seconds
on screen; at 24 fps the encoder samples its bright core exactly once, and one frame of light is a
strobe. Rewriting the same sweep on the wall clock, as a hairline with an envelope that starts and
ends at nothing, removes every flash without removing the edit.

**Pass:** zero frames flagged by `tools/film_glitch.py` on the encoded film, and the transition still
visible in a still frame.
**Disproved if:** the flash survives the change, or the sweep disappears from the film, or the flag
list only moves to another frame.
**Guardrails:** the film stays under its 1 500 KB budget and 12.00 s; `make_video.py --check` still
passes; the poster frame is re-rendered from the same code; nothing else in `media/motion.js` is
touched.
**Time limit:** 45 minutes, one render.
**Isolation:** `media/motion.js` cut wipe, `tools/film_glitch.py`, `docs/research/cut-flash.md`.

| Run | Time | Change or variant | Environment and command | Expected | Observed | Exit code | Conclusion |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | 2026-12-29 11:44 UTC | measure the film as shipped | `python3 tools/film_glitch.py` on `media/launch.mp4` (`d3553a8`) | some frame-to-frame change at the cuts, nothing pathological | **8 frames flagged**: bright flashes at 46, 90, 150, 208, 258 of **+3.3 to +3.8 luma units**, and three dark frames just before them. Grain floor: 0.04 | 1 | reproduces the report as a number: five cuts, five flashes |
| R2 | 2026-12-29 11:47 UTC | where in time the flash lives | 96 fps probe render around the cut at 3.7 s | if it is a hard cut, it persists; if it is a strobe, it is shorter than a frame | the frame's bright band goes 23.2 → 33.4 → 33.1 → 23.6 in **0.031 s**: one 24 fps frame, by construction | 0 | it is a strobe, not a cut |
| R3 | 2026-12-29 11:50 UTC | time the sweep on the wall clock, widen the band, dim it | `SWEEP = .34` wall, band ±240 px, alpha .20 → then .55 s / 480 px / .20 | the excursion falls below 1.5 units | **1.48 units**: passing, with no margin, and still a bar of light rather than the hairline the code's own note describes | 0 | passes but rejected: a bar of light across a dark frame is the same idea as the bug |
| R4 | 2026-12-29 11:56 UTC | the hairline the note always described: 2 px line, ±24 px glow, `sin(pi*p)` envelope, `.34` s wall | probe render at 24 fps | the excursion collapses, the line stays visible | worst deviation **1.20 units**, and it is the trough of a beat fading out, not a flash; the line is plainly visible in a still | 0 | supports |
| R5 | 2026-12-29 12:04 UTC | full render, 288 frames plus poster, then measure the encode | `python3 tools/make_video.py film` then `python3 tools/film_glitch.py` | 0 flagged frames; budget and length unchanged | **0 strobes**; 1 305 KB; 12.00 s; the one large deviation left (1.59 at 10.71 s) is a V eight frames wide, so the check calls it a transition and not a strobe | 0 | the film is clean and the check is in the suite |

| R6 | 2026-12-29 12:20 UTC | the check ran on CI, which has no ffmpeg | GitHub Actions run #58 on `5b48395` | the check passes everywhere the film does | **the suite failed**: `FAIL the cut does not strobe when the shot changes  pi` — `film_glitch.py` exited with `SystemExit("pip install imageio-ffmpeg")`, because the decoder is a local install and not in `requirements.txt` | 1 | a guardrail that only works on the machine that wrote it is not a guardrail |
| R7 | 2026-12-29 12:40 UTC | two tiers: decode the cut when a decoder exists, otherwise read the brightness series the renderer records as it draws | `TESSERA_NO_FFMPEG=1 python3 tools/film_glitch.py` | the fallback agrees with the decode and still catches the bug | recorded series vs decoded film: **correlation 0.9994**, mean difference 0.25 luma units; the old artefact put back into the recorded series (+3.7 at frame 90) is **flagged at 90**, and the real series is clean | 0 | the check now runs on a machine with no decoder, and says which tier it ran |

**What the first fix taught.** The obvious repair — "the same sweep, slower" — measured at 1.48
against a 1.5 limit. That is not a fix, that is a fix that happens to pass. The reason the second
version is comfortable is that it changes what the transition *is*: a line of light adds almost no
exposure to the frame, so there is nothing to sample badly, at any frame rate.

## Decision

- **Tradeoffs:** the transition is now a hairline rather than a soft band, so it is quieter than it
  was. The check also has two tiers, and the weaker one (the renderer's record) cannot see an
  artefact the *encoder* introduces; the report says which tier ran so the reader can weigh it. If it ever reads as too quiet, the lever is the glow width (±24 px), not the duration — the
  duration and the brightness are what made it flash.
- **Limitations:** the check measures the *encoded* film's frame-average brightness. A localised
  flash confined to a small element (a 100 px rectangle) would not raise the frame average much; that
  class of artefact is caught by the difference column, which is reported but not failed on.
- **Next step:** `tools/film_glitch.py --quiet` is a check in `tools/check_site.py`, so `make site`
  and `make tests` both fail on a film that strobes — on the encode tier where ffmpeg exists and on
  the render tier where it does not, which is what CI is.
- **Reconsider if:** the film gains a beat with a deliberately strobing effect (a flicker as a
  motif), which would need an explicit allow-list — with the frame numbers written down, and the
  three-per-second photosensitivity limit stated next to them.
