# Can the site be made more premium? — hypothesis, criteria, measurement

The ask was conditional: *make every route more premium if it can be done; if not, go to the
tech/novelty plan.* A conditional requires a test of the condition before the work, so the
condition is stated as a claim that can fail.

## H1 — the claim

**Every route of the site is already at the premium level its design language promises.**

If H1 is true, the premium branch is closed and the correct next move is the technical plan.
If H1 is false, each way it is false is a defect with a number attached, and the premium branch
is the correct move — not because redesign is nicer to talk about, but because something is
demonstrably below the floor the site already sets for itself.

## Pass / disprove criteria, fixed before any edit

H1 survives only if **all** of these hold on all five routes (`index`, `design`, `silicon`,
`genesis`, `writing`), at 1440×900 and at 390×844:

| # | Criterion | Measurement | Disproves H1 if |
|---|---|---|---|
| C1 | No element is painted over by another that should be beneath it | pixel comparison of the navigation strip across 1.6 s of hero animation | any pixel changes |
| C2 | Every text token clears 4.5:1 on every ground it is set on | WCAG ratio computed from the `:root` tokens, and sampled from the `design` canvas | any pair under 4.5:1 |
| C3 | No glyph is clipped by its own container | `scrollWidth` vs `clientWidth` of every text node, both widths; plus a 3× crop of any suspect glyph | any text node over its box |
| C4 | Nothing overflows a 390 px viewport | `scrollWidth − innerWidth`, and per-cell table overflow | any overflow |
| C5 | Every navigation target is reachable with a thumb | bounding box of every `.pageNav a` at 390 px | any target under 44×44 |
| C6 | No page states a fact older than the artefact it describes | every `after phase N` and `<title>… phase N` against the newest `reports/phaseN_*` | any stale N |
| C7 | Figures that are read against each other align | computed `font-variant-numeric` | proportional digits |
| C8 | A reader who asked for less motion gets less motion | `prefers-reduced-motion` rules present and exercised by the film check | any animation that ignores it |

C1–C8 are the operational definition of "premium" used here: **containment, contrast,
containment of type, fit, touch, freshness, numeric alignment, restraint.** No adjective in the
list can be argued with, which is the point.

Honest note on process: the criteria above were set from the audit before the edits, and the
edits were then made. This file was written up after the pass rather than before the first line
of CSS, so it is a record, not a pre-registration. The measurements below are the ones that
decided each question, and the two defects the audit *suspected* but did not confirm are
recorded as disproved rather than quietly dropped.

## What the audit found: 10 screenshots, 5 routes, 2 viewports

Screenshots at `/tmp` (not committed): `index|design|silicon|genesis|writing` × desktop/mobile.
Six criteria failed on the first pass, two held.

## R1 — the hero band painted over the navigation

**Symptom:** on `index.html` a mosaic tile sat over the word "writing" and a bus line ran
through "silicon", which reads as a strikethrough. It looked like a typographic bug and was not
one.

**Cause, in two parts.** The band is a `<canvas>` with `inset:-40px -20px auto -20px`, so it
starts 40 px above its parent, which is the `<header>`, which begins just under the nav. The
header is `position:relative;isolation:isolate`, so the canvas' `z-index:-1` is relative to the
header — and the header comes after the nav in document order, so it paints over it.

**Fix, both halves.**
1. The nav gets its own layer: `.pageNav{position:relative;z-index:3}`.
2. The band starts at the header, not above it: `inset:0 …`, with the mask fading in from
   transparent over the first 15 % so the band is not cut off at a hard edge.

**Measurement (C1).** Compare the 1440×56 nav strip at *t* = 0 and *t* = 1.6 s, channel by
channel:

| | changed pixels | worst channel delta |
|---|---|---|
| before | 11,481 | 60 |
| after | 0 | 0 |

The check is now `check_site.py --browser`: *the band never paints over the navigation while it
runs*. Its sensitivity was proved by re-seeding both halves of the bug — it reports 11,336
changed pixels and fails.

## R2 — small text was below the contrast floor on the darkest ground

`--dim2` is the colour of the route list and most small labels. Measured against all three
grounds:

| ground | `#82756a` (before) | `#8d8074` (after) |
|---|---|---|
| `--bg #100a07` | 4.40:1 | 5.12:1 |
| `--panel #160e09` | 4.27:1 | 4.97:1 |
| `--panel2 #1b120c` | 4.13:1 | 4.81:1 |

It failed on all three and it is 13 px text — small text, so 4.5:1 is the bar, not 3:1.
`#8d8074` is the smallest step that clears every ground; the hue and the quietness are kept, and
the ink hierarchy (`ink` 16.5 → `dim` 8.0 → `dim2` 4.8) still reads as three steps.

Now a check: *every text colour clears 4.5:1 on every ground it is set on*, computed from the
tokens in `sitekit/theme.py` rather than from a hard-coded list, so a future palette edit is
measured too. Re-seeding the old value fails it on all three grounds.

## R3 — the numbers on the design page's canvas were unreadable where it matters most

The PE grid draws its own labels. Sampled against the cell ground `#121a24`:

| element | before | ratio | after | ratio |
|---|---|---|---|---|
| PE index label (`i,j`) | `#31465c` | **1.80:1** | `#7f9cb8` | 6.13:1 |
| accumulator value, idle | `#3f7f5e` | **3.68:1** | `#6fbb92` | 7.67:1 |
| accumulator value, firing | `rgba(9,20,14,.85)` | 4.33:1 | `rgba(6,26,14,.92)` | 4.51:1 |

1.80:1 is the text that tells you *which* processing element you are looking at. This is a
canvas, so the token check in R2 cannot see it; it was measured by hand, and the numbers above
are the record. That is a known limit of the automated floor, stated rather than hidden.

## R4 — 25 navigation targets were 20 px tall on a phone

Every route link on every page was a line box: "demo" measured **31×20 px**, the widest 62×20.
On a 390 px viewport, with the route list the only navigation the site has, that is a target a
thumb misses.

After a `@media (max-width:760px),(pointer:coarse)` rule that gives each link an inline-flex
44×44 box with the visual rhythm kept by negative margins: **25 of 25 links, all at least
44×44**, and desktop is pixel-identical because the rule does not apply there.

Now a check: *every route link is a 44 px target on a phone.*

## R5 — five labels were sliced by their own box

C3 swept every text node on all ten page/width pairs.

| page | width | label | overflow |
|---|---|---|---|
| `design` | 390 | seven table cells — "utilisation" needed 81 px in a 60 px box | up to 31 px |
| `index` | 390 | "macs/clk" | 6 px |
| `index` | 1440 | panel head "input · strip 1/10" | 2 px |

The 2 px one is the interesting one: the text stayed in the DOM but the last glyph was cut, so
the page rendered **"STRIP 1/_"** — a correct number that arrives on screen looking like a
placeholder. Two pixels of clipping is worse than an ellipsis, because it does not announce
itself.

Fixes: the panel head's letter-spacing went from `.14em` to `.11em` (135 px needed, 135 px
available — it fits exactly); tables allowed `hyphens:auto` and a last-resort break below 760 px;
the one stat label allowed a break. **Zero clipped text nodes across 10 page/width pairs.**

Now a check: *no label is sliced by the box it sits in.*

## R6 — the silicon page described an older design than the one it shipped

The page's title said "after phase 16" and its main heading said **"where the design stands
after phase 12"** — the phase before placement and routing existed. The `<meta name="description">`
said phase 12 too, and the headline stat card still read:

```
122.8 MHz   estimated clock   ideal clock, zero wire delay, one typical corner   [timing estimate]
```

after the probe had been placed, clocked, routed and re-timed at three corners. The number was
not wrong — 122.8 MHz is a real estimate and still appears in the timing table — but the *card*
was answering a question the page had moved past, and a reader comparing it to the routed figure
would have to work out which was newer.

Now: heading, title and description say phase 16, and the clock card reads **84.0 MHz, the
probe's clock, routed — 90.8 MHz typical, 39.9 MHz at the slow corner**, badged post-route
timing. The old number survives where it belongs, in the estimate table, still labelled.

Now a check (C6): *no page names a phase older than the newest report*, computed against
`reports/phaseN_*` rather than against a constant. Re-seeding "after phase 12" fails it.

## R7 — the demo page's navigation was invisible to a screen reader

`index.html` is built from `chip/model/npu-1.template.html`, and `tools/restyle_site.py` passed
the *template path* as the current page when it rewrote the navigation. No route matches a
template path, so no link was ever marked `aria-current` — and it silently overwrote the marker
whenever it ran. Fixed by passing the public page name; all five pages now mark themselves.

Now a check: *every page marks itself as the current one for a screen reader.*

## R8 — three details that are not defects but are the difference

1. **Tabular figures.** This site asks a reader to compare 2,049 cycles against 3,406, and 84.0 MHz
   against 90.8. Proportional digits make a column of numbers look hand-set. `font-variant-numeric:
   tabular-nums` is now on `body` and named explicitly on every numeric class. Check: the
   declaration must exist, because it is invisible until it is gone.
2. **A measure cap.** Paragraphs were free to run the full container. Capped at `68ch`: a line
   longer than about 68 characters stops being read, and the fix costs one declaration.
3. **Reading leading for small text.** The site keeps its evidence in 12–13 px notes. 1.45 was a
   caption; 1.68 is a paragraph, which is what those notes are.

## Disproved by measurement — two suspected defects that are not defects

Recorded because they would otherwise be "fixed" by someone reading the screenshots.

**The hero headline does not collide.** At 1440 the display setting is 58 px on a 54.52 px
leading, so the *em boxes* of adjacent lines overlap by 20 px — which is exactly what a
screenshot appears to show. The ink does not:

| line | ink band (y) | gap below |
|---|---|---|
| 1 | 130–174 | 11 px |
| 2 | 185–229 | 10 px |
| 3 | 239–283 | — |

Ten and eleven pixels of clear space, on a line pitch of 55 px. The overlap is in the line box,
not on the page.

**Nothing is clipped on the genesis headline.** The final "R" in "HARDWARE YOU CAN SIGN FOR"
looks cut in a 1× screenshot; its box metrics report `scrollWidth ≤ clientWidth`, and a 3× crop
shows a complete letterform with a thin leg. Instrument Serif's display cut at `-.04em` tracking,
not a container edge.

**And one suspected defect that is behaviour, not a bug.** The floating operand chip that sits
half off the left edge of the design page's grid is a token entering the array: it is drawn with
alpha ramping from 0 over the first 0.6 of a cell, which is the visual grammar of "the wavefront
is arriving".

## Tradeoffs, stated

- **`--dim2` is lighter than it was.** Deliberate: 4.13:1 is not a design choice, it is an
  illegible one. The hierarchy is preserved (16.5 / 8.0 / 4.8) rather than flattened.
- **The band starts lower.** The hero loses 40 px of glow above the eyebrow line. It costs a
  little of the "the machine runs behind the whole page" impression and buys containment.
- **Tables hyphenate below 760 px.** A hyphenated word in a narrow column is uglier than a
  whole one that overlaps its neighbour, and the alternative — a horizontally scrolling
  table — hides half the data behind a gesture nothing announces.
- **The silicon headline card changed number, not just label.** 84.0 MHz replaces 122.8 MHz at
  the top of the page. It is the worse-looking number; it is the true one. The estimate stays
  on the page, where it is still the right answer to a different question.
- **The nav links are 44 px on a coarse pointer too**, so a touch laptop gets the looser mobile
  rhythm rather than the desktop one. Correctness over pixel-parity.

## What this does *not* claim

The premium branch was taken because H1 failed on six criteria, and the failures are now
measured and guarded. It does not follow that the site is finished: the automated floor covers
tokens, geometry, containment and freshness, and it cannot see composition. A canvas label 6.13:1
legible is not the same as a page well composed, and R3 had to be measured by hand because the
check cannot see inside a canvas. That gap is the honest boundary of this pass.

The technical plan is untouched by this work and remains the next branch, now with a site that
argues with it on equal terms.
