# The website

Three pages, one build, one deploy. This file records what each page is allowed to claim and
how that is enforced, because the failure mode here is not a broken link — it is a page that
still shows last month's numbers, or one that prints a simulated cycle count and an estimated
clock frequency as if they were the same kind of fact.

## Pages

| Page | What it is | Source |
|---|---|---|
| `index.html` | the demo: drawing pad, live inference, the evaluation lab, the optimisation story | **built** from `chip/model/npu-1.template.html` + `chip/model/npu_model.js` |
| `design.html` | the chip deep dive: one tile, one wavefront, the analysis behind the mesh | hand written |
| `silicon.html` | the hardware after phase 12: architecture, results dashboard, timeline, limits, roadmap | hand written |

`index.html` is a build product. Never edit it directly — edit the template and rebuild:

```
python3 chip/model/build_page.py     # template + model -> index.html
make site                            # check all three pages
```

`build_page.py` also writes `npu-1.html`, the same content under the name the older tools in
`chip/tools/` look for. It is gitignored; `index.html` is the page the repository tracks and
Vercel deploys.

## What `silicon.html` has to say

Every number on the page carries one of six labels: **rtl sim**, **integer ref**, **synthesis**,
**timing est**, **analytical**, **not measured**. The page is allowed to state these, and
`tools/check_site.py` fails if any of them disappears:

| Number | Claim | Label |
|---|---|---|
| 3,082 cycles | one eight-digit batch through the whole network, register file memory | rtl sim |
| 3,406 cycles | the same batch on SRAM-compatible ping-pong buffers, 426 cycles a digit | rtl sim |
| 98.75 % | accuracy over 400 held-out images, bit exact, 5 wrong | rtl sim |
| 122.8 MHz | estimated clock, upper bound, **not signoff** | timing est |
| 0.530 mm² | mapped logic area, no placement, no routing | synthesis |
| 24,576 bits | streaming buffer storage, 16 banks | synthesis |
| 206 cycles | DMA starvation, two tiles out of 54 | rtl sim |
| 162.0 MHz | the mesh with the MAC pipelined, which did **not** move the design clock | timing est |

It also has to keep saying the things that cap those claims: the register file build is *not
physically realisable*, `act_mem` is *not SRAM realisable* at eight read and eight write ports,
the frequency assumes an *ideal clock* and *zero wire delay*, power is *not measured*, and phase 12
is described as producing *no end to end gain* because the buffer is the binding block.

The page reconciles the four cycle counts the project has quoted — 2,482 (the demo's analytical
model), 2,542 (RTL per tile), 3,082 (RTL network, register file) and 3,406 (RTL network, SRAM
buffers) — because a reader who sees 2,482 on one page and 3,406 on another deserves an answer,
not two numbers. `CYCLE_REPORT.md` has the long version.

## Checks

```
make site           # static: files, links, numbers, honesty labels, the deploy command
make sitebrowser    # the same plus headless Chromium: no console errors, the pad still infers,
                    # the diagram draws 64 PEs, and neither page scrolls sideways on a phone
```

`make site` also runs the Vercel build command in a temporary directory and asserts that all
three pages land in `dist/`, so a page that exists but is not copied by the build is caught
here rather than in production. The full suite (`make tests`) runs `tools/check_site.py` as
well, so a stale page fails the same command that fails a broken RTL change.

## Deploy

- Project: `tessera` on Vercel, team `psk12`, connected to `main` of this repository.
- `vercel.json` and the project settings both carry the build command
  `mkdir -p dist && cp index.html design.html silicon.html dist/`, output directory `dist`.
- Production aliases: `tessera-psk12.vercel.app`, `tessera-eight-coral.vercel.app`,
  `tessera-git-main-psk12.vercel.app`.

**A push is not a deploy.** After pushing, check the deployment reached `READY` and its
`githubCommitSha` is the commit that was pushed, then fetch the production URL and search it for
a marker string that only exists in the new build. The deploy that carries this file's first
version was verified that way; the markers used were the nav label `silicon &amp; results` and
the string `3,406`.

## The public pages expose no implementation detail

The site shows the architecture, the results and the limits. It does not show how the work was
done. That rule is enforced, not remembered: `tools/check_site.py` scans `silicon.html` and the
demo page's results strip for repository paths, source file names, tool and library names, internal
module and parameter names, build commands, test infrastructure and development-process words, and
fails the deploy check if any of them appear.

What stays on the page is the language a reader needs to judge a number: what was simulated, how
many images, what the reference model is, what a synthesis estimate does and does not include, why
an analytical timing estimate is an upper bound, and what is simply not measured. Methodology, yes;
workbench, no.

All three pages are covered. That includes `design.html`, which used to print the source of a
processing element and a column of file names next to each block: it now describes what the cell
does on each clock beat and what each block buys, and the walkthrough reads better for it. The
demo page's footer and its offline measurements say what was measured, not which script ran.
