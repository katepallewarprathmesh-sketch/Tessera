# "Extropic level": what it is, measured, and what of it is reachable here

The ask: *make the site more premium — extropic.ai level.* That is a reference, not a
specification, so the first job is to turn the reference into numbers. A browser loaded
`https://extropic.ai` at 1440×900 and read its computed styles; the same browser read ours. The
gap is then a table, and the table decides the work.

## H2 — the claim under test

**Our site is already at the reference's level of typographic scale, spatial generosity and
material confidence.**

Disproved if the measurements below differ in the ways listed under each criterion, on any route.

## Pass / disprove criteria, fixed before the edits

| # | Criterion | Reference measurement | Disproves H2 if ours is |
|---|---|---|---|
| C9 | The page is composed on a gutter, not a narrow centred column | content starts at x = 60 at 1440; wide blocks 1256–1320 | a centred column of 1120 or less |
| C10 | Display type is measured against the viewport, not the column | display 96 px / 0.90 leading / −0.04 em; 100.8 px in the kinetic band | display under 96 px at 1440 |
| C11 | Body copy is set at reading size, not at UI size | 20 px on 21 px for the lede (1.05) | lede under 20 px |
| C12 | The mono face is allowed to be a display face, not only a label face | the product name is 66 px mono, uppercase, −0.05 em | mono only at 11–14 px |
| C13 | Sections are rooms, not bands | sections 599–900 px tall, one idea each | section padding of 64 px or less |
| C14 | Chrome is square and drawn with hairlines | 1.6 % of elements have a radius; 8.2 % carry a border | radii, shadows or filled pills |
| C15 | A call to action is a bordered mono box with a direction | "INSIDE XTR-0 →" in a hairline box, mono uppercase | underlined text only |
| C16 | Motion is one signature move, and it stops on request | a repeated display word driven by a clock | no kinetic element, or one that ignores `prefers-reduced-motion` |

## Measured, reference against ours (1440×900)

| | extropic.ai | this site, before | verdict |
|---|---|---|---|
| ground | `rgb(28,1,1)` oxblood, with pure black sections | `#100a07` warm black, radial glows | different, not worse |
| content inset | 60 px gutter, 1320 px blocks | 1120 px centred column, 20 px padding | **C9 fails** |
| display size | 96 px @ 0.90, −0.04 em; 100.8 px band | 58 px in the demo hero, 96 px max on doc pages | **C10 fails** |
| lede | 20 px on 21 px (1.05) | 16 px on ~1.6 | **C11 fails** |
| mono | 12 px nav labels **and** a 66 px product name | 11–13 px labels only | **C12 fails** |
| section rhythm | 599–900 px, one idea per screen | 64 px padding bands, several ideas per screen | **C13 fails** |
| chrome | radius on 1.6 % of elements, borders on 8.2 % | no radii — already square | C14 holds |
| CTA | hairline mono box with an arrow | underlined links | **C15 fails** |
| motion | repeated display word on a clock | the hero band and the film | **C16 fails** |
| type sizes in use | 100.8 / 96 / 67.2 / 66 / 64 / 36 / 24 / 20 / 16 / 14 / 12 px | ~13 sizes, none above 96 | — |

Six of eight criteria fail. H2 is disproved, so the work is to close the six, not to restyle
everything: the palette, the serif, the square chrome and the honesty machinery are already at
the reference's level or belong to this project's own voice.

## What was reachable, and what was not

**Reachable, and done:** the gutter, the display scale, the reading-size lede, mono as a display
face, rooms instead of bands, the bordered mono CTA, and one kinetic band that stops on request.

**Not reachable, and not faked:** the reference's hero is a photoreal octagonal chip render with a
vignette, and its product panel is a second render. This repository has no such asset and cannot
generate one honestly — an AI-generated "photoreal chip" would be a picture of hardware that does
not exist, on a page whose entire argument is that its numbers are real. The equivalent move here
is the opposite one: the drawings we do have are **generated from the design** (`reports/`, the SVG
mesh, the canvases), so the full-bleed panel on this site is given to a drawing that is the actual
artefact. That is the same compositional role — a large object on black, type at the left — with an
image that can be defended.

## R9 — the gutter, the scale, the rooms

`--maxw` 1320 px and a 60 px gutter above 1280 px (24 px on a phone); display type
`clamp(44px, 8.2vw, 116px)` at 0.90 leading and −0.04 em; lede 20 px on 1.12; section padding
64 → 96 px; hero given a minimum height so the first screen is a room.

Measured after, in the browser rather than in the stylesheet: content at **x = 60**, wrap
**1320 px**, hero h1 **116 px / 104.4 px / −4.64 px**; lede **20 px / 22.8 px**; section padding
**96 / 96**; hero min-height **702 px**; at 390 px h1 **40.6 px**, lede **18.5 px / 24.8 px**,
gutter **22 px**, no horizontal overflow.

Getting there took two corrections worth recording, because both were silent:

1. **A rule in the wrong string.** `style_tag()` emits `COMMON` and then the genre sheet, so a
   display rule written in `COMMON` is overridden by one written later in the genre sheet — the h1
   stayed at 96 px while the source said 116. The scale is now stated once, in the sheet that owns
   it.
2. **A phone rule that could not win.** Two `@media (max-width:900px)` blocks were overtaken by
   base rules that live further down whichever string they were written in, which is how a 20 px
   lede survived on a 390 px screen after being "fixed". Phone rules now live in one `TAIL` block
   emitted **after every genre**, so source order cannot defeat them. Measured before and after:
   lede 20 px → 18.5 px at 390 px.

## R10 — the mono face at display size

Each route gets a masthead line in the mono face at `clamp(30px, 4.2vw, 62px)`, uppercase,
−0.045 em, sitting above the serif headline: `TESSERA T8`, `MAC ARRAY 8×8`, `TESSERA SILICON`,
`FABRIC COMPILER`, `FIELD NOTES`. It is the one thing on the reference that reads as *hardware
company* rather than *magazine*, and it costs one class.

## R11 — the bordered mono call to action

`.cta`: hairline box, no radius, mono 12 px uppercase, 0.16 em tracking, an arrow that moves 3 px
on hover, 44 px minimum height so C12 and the touch floor agree. Applied to the primary onward
link on each route.

## R12 — one kinetic band, and it stops

A single band of repeated words — `PIXELS IN · SILICON DOES THE MATH · DIGITS OUT ·` — translated
on a 60 s linear clock, masked at both ends, `aria-hidden="true"`, and **stopped dead** under
`prefers-reduced-motion: reduce`, where it renders as one static line. Words only, no numbers: a
number moving past at speed is a number without its tier, which this repository does not publish.

## R13 — the full-bleed panel

The product-panel composition from the reference (type left in a narrow measure, a large object
right, a hairline separating them, the whole thing full-bleed on black) applied to the silicon
route, whose object is the datapath SVG already on that page and already checked by `check_site`
(64 PEs drawn). The architecture section became the panel: the paragraph moved into the side
column, the drawing into the figure, and the onward action is a `.cta`. The panel is `--void` black against the warm ground, which gives the
page the two-tone rhythm the reference uses.

## R14 — the wider field broke a width the app had been built around

Widening the colour column from 288 to 360 px and the input column from 262 to 300 px gave the
demo's output panel the room its prose needed, and immediately failed a check that had been
written for a real bug: *the working fills its panel*, 490 px of a 566 px column. The 8×8 mesh
canvas was capped at a 54 px cell, so a wider column left the drawing 13 % short of its own box.
The cap is now 62 px — **554 px of a 566 px column at 1440**, 458 of 462 at 1280 — which is the
check doing exactly what it was built to do, on a change it had never seen.

## Criteria, re-measured

| # | after the pass | measurement |
|---|---|---|
| C9 gutter | **holds** | content at x = 60, wrap 1320 at 1440 |
| C10 display | **holds** | h1 116 px / 0.90 / −0.04 em |
| C11 lede | **holds** | 20 px / 1.14 at 1440; 18.5 / 1.34 at 390 |
| C12 mono display | **holds** | masthead 60.5 px at 1440, 28.9 px at 390 |
| C13 rooms | **holds** | section padding 96 px, hero min-height 702 px |
| C14 square chrome | holds (it did before) | the only new element, `.cta`, is a hairline box |
| C15 CTA | **holds** | `.cta` on the silicon panel; bordered mono boxes on three routes |
| C16 one kinetic band | **holds** | `.bandIn` 49 px, 60 s linear, `prefers-reduced-motion` renders one static line |

## Tradeoffs

- **A 1320 px gutter reduces the air on the sides** at 1440. The reference accepts that; the
  centred 1120 px column was the more conservative choice and the one that reads as "blog".
- **A 116 px headline is a claim about the words.** Short headlines survive it ("THE MACHINE,
  MEASURED"); a long one would wrap into a wall. Two routes had their headline shortened rather
  than shrunk, which is the right way round.
- **The kinetic band is the least "productive" thing on the site.** It is also the cheapest way to
  signal that this is a product page and not documentation, and it is 1.4 KB of CSS with a
  reduced-motion branch.
- **The panel is a drawing, not a render.** It is the honest version of the reference's hero, and
  it is visibly less impressive. That gap is not closable from this repository and is not papered
  over.

## What this does not fix

The reference's confidence comes substantially from photography and rendering — material,
lighting, depth of field. Type, scale and rhythm can be matched; a photograph cannot be written.
Everything above closes the *typographic and spatial* distance and leaves the *photographic*
distance exactly where it was, which is the boundary of a site built from its own artefacts.
