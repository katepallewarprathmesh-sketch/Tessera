# The film needs a voice: narration, legible type, and a transcript

The suggestion, in the reviewer's words: *a front-page technical demo should have audio, legible
type, and a presenter explaining what is going on — silent technical demos are uniquely
frustrating.*

That is a fair hit. The film on the demo page is twelve seconds of moving type with no audio
track, its smallest labels are drawn at 16 px on a 1920×1080 canvas, and the page offers no
transcript. This brief fixes the criteria before the work, as every other ask here has.

## H3 — the claim under test

**The film already explains itself.**

Disproved if any of the criteria below fails. It fails on C17 and C18 immediately and obviously,
which is the point of writing them down rather than agreeing in prose.

## Pass / disprove criteria

| # | Criterion | How it is measured | Disproves H3 if |
|---|---|---|---|
| C17 | The film has an audio track, and it is not silence | `ffprobe` stream list; RMS and peak of the decoded audio; a spoken-word check that the track is not a tone | no audio stream, or RMS below −40 dBFS, or no speech |
| C18 | Every caption the drawing sets is legible at the width the page renders it | smallest `size:` in the film code and a measured cap height on a rendered frame at the page's real display width | any caption under a 9 px cap height at 1280 CSS px |
| C19 | What is spoken matches what is on screen | cue sheet: each narration line starts inside its beat's wall-clock window | a line that describes a beat that has already left the screen |
| C20 | A reader who cannot hear it gets the same content | a WebVTT caption track on the video, and the transcript in the page itself | no track, or cues that do not cover the spoken words |
| C21 | Audio never starts without a decision | `autoplay` muted or absent; controls present; no sound on load | sound that begins without a gesture |
| C22 | The numbers spoken carry the same tiers as the numbers printed | each figure in the script checked against `tools/check_readme.py`'s claims | a spoken number with no tier, or a tier that differs from the page |
| C23 | The file is still shippable | bytes on disk against a stated budget | over budget |
| C24 | The cut still does not strobe | `tools/film_glitch.py`, both tiers | any flashing frame |

## What is reachable, and what is not

**A live human presenter is not reachable from here.** There is no camera, no studio and no
person to film, and a stock "presenter" would be a fiction on a page whose argument is that
nothing is invented. What is reachable is the thing the complaint is actually about: a voice
that explains the picture in time with it, captions for anyone who cannot hear the voice, and a
transcript for anyone who will not.

**So the honest version:** a synthesised narration voice, labelled as such on the page, with a
script that lives in the repository (`media/narration.txt`) and a cue sheet generated from the
same beat constants the drawing uses. No claim of a filmed person is made anywhere.

## R15 — the film gets longer so the voice has somewhere to be

Twelve seconds cannot carry six explanations. The beat sheet is written on a 24-second story
clock; the cut currently plays it at double speed. `FILM = 30` and `STORY = 30` plays the same
sheet at 1.25× the story clock, so every beat keeps its content and gains a quarter more wall
time: 720 frames at 24 fps. Beat boundaries move to **4.63 / 9.25 / 15.5 / 21.5 / 26.75 s**.

## R16 — the type gets bigger, and the collision risk is real

The labels are absolute sizes on a 1920-wide canvas, and the page renders the canvas at up to
1320 CSS px, so a 16 px label arrives at 11 px. At the 1280 px check width it is 9.7 px, and in
the 4:5 portrait cut it is smaller still. The four smallest sizes go up by roughly 1.5×, and each
beat is re-shot and looked at, because type that grows into a diagram collides with it.

## R17 — the narration is written to the beats, not to the film

The script is one line per beat, each starting inside its window, each figure traceable to the
front page's own claims. The voice is given the script with beat timings; the audio is laid to
the same clock the drawing uses, so a change to `FILM` moves both.

## R18 — captions, transcript, and a control

A `media/launch.vtt` track with one cue per line, `default` on, plus the transcript in the page
under a `<details>`. The video is `controls playsinline preload="metadata"` with a poster, and
**no autoplay with sound**: the page may still animate the silent canvas loop it already has, but
the narrated film waits for a click.

## Tradeoffs

- **The page gets heavier**: 1.3 MB becomes up to 3.4 MB, and the budget rises with it. A
  front-page film with a voice in it is not free, and a 12-second silent loop was cheap.
- **The loop is no longer a loop.** A narrated film has a beginning; the ambient quality the
  silent cut had is lost, and that was a real quality.
- **A synthesised voice is not a presenter.** It reads a script well; it cannot point at the
  screen, pause for a reaction, or answer a question. The captions and transcript exist partly
  because the voice cannot do the job a person would.
- **Bigger type is not free either**: the film's tight single-screen compositions were composed
  around small labels, and 1.5× eats the margins the composition needed.

---

# Report: what was built, and what it measures

Written after the work, in the order the work happened. Every number here was produced by the
tool named beside it; nothing is quoted from memory.

## The cut

`media/motion.js` now declares `FILM = 40.0` and `STORY = 40.0`, so the story clock and the wall
clock are the same and the 24-unit beat sheet is no longer played at double speed. `CUTS` is
`[5.2, 11.6, 19.3, 25.3, 32.4]`, giving six windows of 5.2 / 6.4 / 7.7 / 6.0 / 7.1 / 7.6 s.

The first attempt simply moved the cuts and left each beat's own animation on the old lengths.
That does not work, and the frames say why: every beat had been written to complete in 2.6 to 5 s,
so in a longer window the animation finished in the first half and the second half was a still.
Worse, the closing card faded itself out on its old 2.6-second clock and by 36 s the screen was
empty ground with four seconds of narration still to play: a film that stopped rather than ended.

So `beatAt(t)` (R15) maps wall time onto each beat's own clock: the local time is stretched to
fill the window and then clamped just before the beat's fade-out, with the closing card clamped
earlier still (0.45 s) so it holds at full presence to the last frame. The reveal of each shot now
takes its whole beat, and every shot is bright when the cut arrives.

## The voice

Six lines, written to the beats in `media/narration.txt` and generated with the speech tool, then
trimmed and placed by `tools/make_video.py`:

| cue | starts | room | speech, trimmed | words |
|---|---|---|---|---|
| 1 | 0.30 s | 4.9 s | 4.46 s | 11 |
| 2 | 5.20 s | 6.4 s | 5.97 s | 15 |
| 3 | 11.60 s | 7.7 s | 7.27 s | 16 |
| 4 | 19.30 s | 6.0 s | 5.55 s | 11 |
| 5 | 25.30 s | 7.1 s | 6.69 s | 16 |
| 6 | 32.40 s | 7.6 s | 4.94 s | 12 |

`silencedetect` on the shipped file (n=-40 dB, d=0.35 s) puts the six speech boundaries at
5.2 / 11.6 / 19.3 / 25.3 / 32.4 / 37.2 s: each line starts on its cut, and each ends a little
before the next. Nothing needs time-stretching; `atempo` is capped at 1.25 and never reaches it.

Measured on the shipped file, not on the mix: **mean -19.3 dBFS, peak -2.0 dBFS**, AAC 128 kbps
48 kHz stereo, loudness normalised to -16 LUFS before the mux. The renderer records that
measurement in `media/launch.frames.json` beside the frame series, and `check_site.py` re-measures
the file when ffmpeg is present, so the recorded number cannot drift from the file.

## The type

The reviewer's complaint was legibility, so the film's type was fixed as a floor, not a habit:
`label()` in `media/motion.js` now takes `Math.max(size, 22)`, and the four smallest call sites
were raised (16→26, 21→30, 24→32, 30→36). The smallest label on the frame is **26 design px on a
1920 px frame, which is 16.5 CSS px in the 1216 px the page gives it at a 1280 px viewport**.

Growing type at absolute coordinates collides, and it did: on the front beat the rotated
`CYCLES PER TAP` title ran into the `2.00` tick, and `CELLS` sat on top of `78,000`. Both were
moved rather than shrunk (axis title to `x0-118`, `CELLS` to `y1+78` right-aligned, the point
blocks re-spaced at 34/66/98 px), which is the whole lesson of R16: a floor without a re-layout
is a collision.

## The frame on the page

`#the-film` is now a `<video controls playsinline preload="metadata" poster>` with a `<track>`
out of `media/launch.vtt` (generated from `CUTS`, never typed), a `.filmNote` that says the voice
is synthesised and nobody was filmed, and the transcript in a `<details>` with a tier on every
line. No autoplay, muted or otherwise.

The poster was moved from the numbers beat to the closing card for the same reason the type was
raised: at 390 px a phone sets the numbers beat's 22 px labels at four and a half pixels, and a
poster showing that is the complaint, not the fix. The card's 96 px type reads at 19 px on the
same phone.

## What the checks now hold

`make site` (103 static) and `make sitebrowser` (145 browser) grew the following, all measured:

- one cue per spoken line, each starting within **0 ms** of its cut, last cue ending at 40.00 s;
- the audio is speech and not silence (-19.3 dBFS mean), with headroom (peak -2.0 dBFS), and the
  recorded level matches a fresh decode of the file on disk;
- the smallest label is at least 22 design px and at least 9 CSS px at the width the page renders
  it, and the floor lives in one place;
- nothing in the film tag autoplays, and `preload="metadata"` means a reader who never presses
  play fetches a header rather than three megabytes;
- in a browser over real http, the caption track loads, has six cues, starts on the file's cues,
  is `showing` by default, and the player agrees the film is 40.00 s;
- under `file://` Chromium refuses a text track ("Unsafe attempt to load URL"), so that one
  console message is subtracted by name and everything else still fails the check. The captions
  are proved on the file and in a served player instead of being excused.

## What is still not true

- **There is no human presenter.** No camera, microphone, actor or recorded voice exists in this
  repository, and none can be produced here. The page says so. A machine voice that explains the
  picture is the reachable form of the request; a person is not.
- **The voice cannot point.** It cannot pause where a viewer looks puzzled, and it reads its
  script at one pace. That is the difference between narration and a presenter, and no amount of
  encoding closes it.
- **2.0 MB, not 3.4 MB.** The budget was written for crf 27; the encode is crf 30 with AAC audio
  and lands at 1 868 199 bytes, so the ceiling in `check_site.py` is 2 600 000 and the actual
  figure sits well inside it.
- **The box could not encode it at `medium`.** 960 frames of 1080p at `preset medium` was killed
  mid-encode (SIGKILL) on a 2 GB machine; `veryfast` with two threads and a short lookahead
  encodes the same picture in 16 s. `tools/film_glitch.py` was trimmed from a 480×270 probe to
  320×180 for the same reason: 960 frames at the old probe was a gigabyte of float64.
