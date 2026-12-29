# Design principles

The rules this repository decides by. Each one is drawn from a decision already made here, and
each names the alternative it rejects — a principle that cannot reject a plausible approach is
not a principle, it is a slogan. Managed with the `design-principles` skill (`.claude/skills/`).

Priority when two conflict: **DP-1 and DP-2 override everything below them.** A number without
a tier, or a capability that arrived without a probe, is not allowed to exist no matter how
useful it looks. Below that, DP-3 (the bench decides) outranks DP-4 (closed emitters), because
a design that emits cleanly and simulates wrong is worse than the reverse.

## DP-1: Every number states its tier, and an absent number is listed as absent
- **Status:** confirmed
- **Scope:** every document, every report, every page
- **Rule:** when a number appears anywhere in this repository, attach how it was produced —
  `rtl_sim`, `gate_sim`, `synth`, `sta`, `route`, `foundry`, or a named projection — and when a
  number is not known, write the gap down instead of rounding it away.
- **Reject:** quoting a synthesised area as a die area, a simulation as a measurement, or a
  company's projection as a fact.
- **Why:** the whole value of this project is that its numbers survive being checked by someone
  who wants it to be wrong. One unlabelled projection destroys that for every other number.
- **Evidence:** `docs/VERIFY.md` (the rule itself); `reports/phase15_physical.json` carries
  `die_area_claim: null` and a `not_measured` list; `reports/phase16_pnr.json` labels its own
  caveats (no PDN, estimated parasitics, vectorless power).
- **Enforcement:** `tools/check_site.py` fails a page that states a number no report backs;
  `tests/test_all.py` checks that the hardware page states every verified number.
- **Exceptions:** none.

## DP-2: New capability arrives as a probe with a kill criterion, before it arrives as a claim
- **Status:** confirmed
- **Scope:** any new mechanism, algorithm, datapath, or direction
- **Rule:** when a mechanism is proposed, build the smallest test that can kill it, name the
  observation that kills it, and publish the negative result as loudly as the positive one.
- **Reject:** building the thing first and looking for a metric after; adding a feature and
  calling its existence a result.
- **Why:** this project has retired two of its own best ideas on measurement (spike events:
  1.76× on multiplies but 1.00× on bits; multiplier sharing: 12.3 % fewer cells at 2.09× the
  cycles) and both retirements are more convincing than any of its successes.
- **Evidence:** `reports/spike_probe.json` and commit `131bf39` (retired on bits, with the
  break-even sparsity written down); `docs/MASTER_PLAN.md` §11.7 (a kill criterion per gate);
  `docs/EXTERNAL_EXTROPIC.md` §5 (the hybrid probe gated on sweeps-to-mixing, not on taste).
- **Enforcement:** every row of the §11.7 table has a "kill criterion" column; `make tests`
  runs the probes that survive.
- **Exceptions:** none.

## DP-3: The bench decides — generated and hand-written logic are checked by the same
unmodified testbench
- **Status:** confirmed
- **Scope:** `chip/`, `genesis/`, `experiments/`
- **Rule:** when logic is produced by a generator or a rewrite, drive it with the *unchanged*
  self-checking bench of the thing it replaces, through the same port contract, and compare
  against an independent integer reference.
- **Reject:** a benchmark only its author's bench can pass; a "pass" that compares a
  reimplementation against itself.
- **Why:** a generated array that passes its own bench has proven nothing about the contract it
  is supposed to satisfy.
- **Evidence:** `genesis/emit.py` ships `shim.sv` under the hand-written module name so the
  Gen-0 bench drives generated designs; `reports/phase14_network.json` (98.75 % on 400
  held-out digits, bit exact); `reports/phase16_pnr.json` gate equivalence, 8,000 cycles, 0
  mismatches across 8 routed blocks; the probe in `chip/probe/` reuses `chip/rtl/systolic_array.v` unmodified.
- **Enforcement:** `make sim`, `make net`, `make tests`; `experiments/genesis_contracts.py`.
- **Exceptions:** none.

## DP-4: Generated code is emitted from a closed set of fields, never written free-form
- **Status:** confirmed
- **Scope:** `genesis/`
- **Rule:** when code is generated, every line is selected by a field of a spec, the field set
  is closed, and a structure with no emitter raises `Illegal` before a character reaches disk.
- **Reject:** a language model or a template writing code directly into a file; a search over
  strings pretending to be a search over architectures.
- **Why:** the difference between exploring a design space and generating plausible text is
  that the first cannot emit something it does not understand.
- **Evidence:** `genesis/emit.py` module docstring and `genesis/schema.py`; `reports/genesis/`
  bundles carry the spec, the emitted files and the digest.
- **Enforcement:** `experiments/genesis_contracts.py`; the contract checks in `make tests`.
- **Exceptions:** none.

## DP-5: Do not move a documented number without re-measuring it
- **Status:** confirmed
- **Scope:** `chip/rtl/`, `physical/`, anything a report quotes
- **Rule:** when a change would alter a mapped or routed number, treat the change as a
  re-measurement project, and when a change is cosmetic to the author but alters the netlist,
  keep the netlist identical instead.
- **Reject:** "tidier" rewrites of arithmetic that is already measured; renaming an
  intermediate signal and assuming the synthesis result is unchanged.
- **Why:** the mapper is a heuristic over the netlist it is given. Text that reads the same to a
  human maps to a different circuit.
- **Evidence:** `chip/rtl/mac_pe.v` PIPE=0 branch keeps an inline product and says why (naming
  it moved the mapping by hundreds of cells and ~4 MHz); `docs/MASTER_PLAN.md` §456 lists the
  retired rewrites rather than quietly dropping them.
- **Enforcement:** re-run `make p7-synth` / `make pnr`; report both numbers.
- **Exceptions:** none.

## DP-6: Two independent measurements, or a stated spread
- **Status:** confirmed
- **Scope:** every timing, area and cycle figure that a document quotes
- **Rule:** when a quantity can be produced by two independent runs or two independent tools,
  report both and the spread, or report a single number and say it is single.
- **Reject:** collapsing two mapper runs into one mean; quoting an estimate as if it were a
  measurement because it is the only one available.
- **Why:** the spread between two honest runs is the error bar, and this project's claims are
  only as strong as its error bars.
- **Evidence:** `reports/phase15_physical.json` `clock_estimates_mhz` keeps the pair
  (`bank_buf_sram` 109.5 / 122.8 MHz) with the note that the spread is reported rather than
  collapsed.
- **Enforcement:** report schema; review.
- **Exceptions:** cycle counts from RTL simulation, which are exact by construction.

## DP-7: Geometry is reserved, not reflowed
- **Status:** confirmed
- **Scope:** `sitekit/theme.py`, `chip/model/npu-1.template.html`, `media/app.js`
- **Rule:** when a component's text can grow, shrink, or appear later, give the component the
  space for its largest state at build time; never let a label's length decide a box's height.
- **Reject:** letting a caption's line count drive the position of the statistics below it;
  letting a button that says "run inference" become a button that says "pause" and rewrapping
  the bar.
- **Why:** every report of the site "moving" was this, in a new place, and empty space that is
  designed reads as composition while empty space that appears reads as a bug.
- **Evidence:** `tools/check_site.py` draws a digit and runs a pass at 390, 768 and 1440 and
  fails if anything in the panels moves by one pixel; `sitekit/theme.py` reserved-height rules.
- **Enforcement:** that check, in `make tests`.
- **Exceptions:** deliberate reveals (the evaluation section), which are user-initiated.

## DP-8: Self-hosted, no third party, no claim a bundle does not back
- **Status:** confirmed
- **Scope:** `media/`, the five pages, `vercel.json`
- **Rule:** when the site needs a font, a script, or an image, serve it from this repository; and
  when a page makes a numerical claim, the report that produced it is linked or named.
- **Reject:** CDN fonts, analytics, embedded third-party widgets, and marketing sentences
  around numbers that have no report.
- **Why:** the pages are the only artifact most readers will ever check, so they must be the
  same evidence as the reports or they are advertising.
- **Evidence:** `media/fonts/` (two woff2, self-hosted, with metric-matched fallbacks in
  `sitekit/theme.py`); `tools/check_site.py` fails on a third-party host.
- **Enforcement:** `make site`, `make sitebrowser`.
- **Exceptions:** none.

## DP-9: One clock, and no block ever makes one

- **Status:** confirmed
- **Scope:** `chip/rtl/`, `chip/probe/`, any testbench that instantiates them
- **Rule:** when a block needs a slower or differently phased clock, give it an enable derived from
  the one clock it receives, and put the fact in a status bit; never divide, generate, gate or
  select a clock inside a block.
- **Reject:** a divider inside `bl_probe_ctrl.v` "because the tester may drive a slow clock"; a
  ripple counter used as a clock; a generated clock defined on an output pin of a leaf block.
- **Why:** a derived clock is invisible to every tool that matters at once. The divider made the
  CRC answer arrive a frame late (caught by equivalence simulation), produced a clock tree the CTS
  refused to build, and left the block with no `clk` port that the routed timing run could
  constrain. One bug, three tools, three different symptoms.
- **Evidence:** `chip/probe/bl_probe_ctrl.v` — the divider was removed and the enable path is
  clocked by `clk`; the status bit `mode` (`0x09`, reads `0x00`) is what a bench compares against
  the pin clock (`reports/bl_probe_ctrl.json`, 7 of 7 configurations including the monitor check).
- **Enforcement:** the probe's routed netlist has exactly one clock port; equivalence and routed
  STA both require a clock, so a block that hides its clock cannot be signed.
- **Exceptions:** none. A testbench may generate a clock, because a testbench is not silicon.

## DP-10: Ask the tool that owns the rule, then report its number

- **Status:** confirmed
- **Scope:** every "clean", "closed", "passing" or "verified" in a report or a document
- **Rule:** when a claim is of the form "nothing is wrong", run the check that owns that rule and
  quote its count — including when the count is not zero — rather than quoting a neighbouring
  check that happens to be green.
- **Reject:** "0 DRC violations, therefore the layout is manufacturable" (routing DRC ignores
  antenna rules, well spacing, density and LVS); "the placement is legal, therefore the design has
  power" (the PDN is a separate artifact, `check_power_grid` is the check that exists); "the flow
  finished, therefore the DEF is complete".
- **Why:** the checks that pass are the ones the flow was built to run. The rules it does not
  implement are exactly where a design that looks finished is not: the routed probe was "DRC 0"
  and carried 5 antenna violations, found only when the flow was asked the fab's question.
- **Evidence:** `check_antennas` on `probe_n2` — 3,513 nets, **5 violations** after 3 diodes were
  inserted (`reports/phase16_pnr.json` `probe_n2.antenna`); `check_power_grid` on the PDN artifact
  (`reports/pdn_grid.json`); both reported as counts, not as adjectives.
- **Enforcement:** `tests/test_all.py` asserts the antenna record exists and carries a number for
  the routed probe; `docs/TAPEOUT.md` gate 4 stays "partly answered" until the count reaches zero.
- **Exceptions:** a rule whose check needs a tool this machine cannot run (Magic, Netgen) — then the
  absence of the tool is the reported result, with the gate left open.

## Reference cases

| ID | Task | Expected decision | Evidence |
| --- | --- | --- | --- |
| RC-1 | A draw-your-own-digit demo shows text shifting as the digit changes | reserve geometry; add a pixel-movement guard rather than redesigning the page | DP-7; `8319c16` |
| RC-2 | A proposal to pivot to thermodynamic sampling because a competitor raised money | do not pivot; price the competitor's claim, publish the gap, keep the roadmap | DP-1, DP-2; `docs/EXTERNAL_EXTROPIC.md` |
| RC-3 | A rewrite that saves 12.3 % of cells | measure it, find it costs 2.09× the cycles, retire it and publish the retirement | DP-2, DP-5; `docs/MASTER_PLAN.md` §456 |
| RC-4 | A tidy refactor of a measured multiplier path | keep the netlist identical, record why in the file | DP-5; `chip/rtl/mac_pe.v` |
| RC-5 | A routed DEF exists and someone asks for the chip's area | refuse the word "die": quote mapped logic area with its tier, and list what is missing | DP-1; `reports/phase15_physical.json` |

| RC-6 | A block answers a tester a frame late | find the derived clock, replace it with an enable, and report the status bit a bench can compare | DP-9; `chip/probe/bl_probe_ctrl.v`, `reports/bl_probe_ctrl.json` |
| RC-7 | The router says "DRC 0" and the design is called manufacturable | run `check_antennas`, insert diodes, publish the remaining count | DP-10; `reports/phase16_pnr.json` `probe_n2.antenna` |
| RC-8 | A routed DEF exists and the number is flattering | quote tt beside ss and the ratio, never tt alone | DP-6, DP-1; `reports/routed_sta.json` |
| RC-9 | A front page number is a few months old | recompute it from its report and fail the suite when they disagree, rather than editing the prose by hand | DP-1, DP-5; `tools/check_readme.py`, `docs/research/readme-freshness.md` |
| RC-10 | The docked fill lever saves cycles on paper | build it, measure 254 fill cycles and 0 net cycles, ship it as a measurement and retire the lever | DP-2; `reports/phase13_wider_fill.json` |
| RC-11 | An antenna diode cell is filtered out of the liberty "to keep the library clean" | keep the cell; the filter is two layers away from the router that needs it | DP-5, DP-10; `physical/filter_liberty.py` |

## Changes

| Date | Change | Reason |
| --- | --- | --- |
| 2026-12-29 | created DP-1 … DP-8, RC-1 … RC-5 | first version, drawn from the repository's own history at `8291774` |
| 2026-12-29 | added DP-9 (one clock), DP-10 (ask the tool that owns the rule), RC-6 … RC-11 | phase 16 produced three failures that were not about numeric honesty: a derived clock, a "DRC 0" that hid five antenna violations, and a liberty filter that silently disabled a repair stage |
| 2026-12-29 | DP-5 exercised, not just written | the full-split accuracy was re-measured (97.33 → 97.83 %) and the old value is named in `RESULTS.md` rather than overwritten |
