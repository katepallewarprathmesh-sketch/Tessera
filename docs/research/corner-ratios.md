# Spike: does the slow corner change the clock a die would get?

Decision brief for `experiments/corner_sta.py`. Checked against
[`docs/design-principles.md`](design-principles.md) and [`docs/project-goals.md`](project-goals.md)
before the experiment, and the verdict is written after it. Run 2026-12-29, commit `8291774`.

## Alignment

| document | what it says about this |
| --- | --- |
| DP-1 | a number states its tier, and a missing number is listed as missing |
| DP-6 | two independent measurements, or a stated spread — one corner is neither |
| G-1 | the reports are tt-only today, which is a gap, not a small caveat |
| PHY-2 | "timing is closed at three corners, not one" — **not met** |

The simpler alternative considered first: do nothing, and keep quoting the tt figures with the
caveat already in `reports/phase16_pnr.json`. Rejected, because the tapeout track's next decision
is a clock target, and a clock target taken from tt is the kind of number DP-1 exists to stop.

## Hypothesis, written before the run

If the same mapped netlist is timed at ss, tt and ff on sky130A, then the slow corner is at
least **20 % slower** than typical (period ratio ≥ 1.25), and the block that decides a die's
clock is `systolic_array`, not `requant_unit`.

- **Pass:** every block's `ss/tt` frequency ratio below 0.8, and the array's pre-layout ss figure
  under 60 MHz.
- **Disproved if:** any block's `ss/tt` ratio is above 0.9, or the array is faster than
  `requant_unit` at ss.
- **Guardrails:** the tt pre-layout figure for `mac_pe` must be within 30 % of the routed tt
  figure (101.9 MHz), otherwise the netlist being timed is not the netlist that was routed and
  the whole comparison is void.
- **Time limit:** 30 minutes. **Isolation:** mapping and timing in a temporary directory; the
  repository's reports are only written by the adopted tool, not by the spike.

## Method

`physical/synth.tcl` maps each block to sky130 cells against the **tt** liberty, exactly as the
place-and-route flow does — a corner sweep over a differently mapped netlist would be a different
design — and then `sta` times that one netlist at `tt_025C_1v80`, `ss_n40C_1v60` and
`ff_n40C_1v95`. Period 5 ns, ideal clock, no wire RC, no input or output delay. Therefore: the
absolute frequencies are not a clock this chip will run at, and are not quoted as one. The
measurement is the ratio.

## Result

| block | tt MHz | ss MHz | ff MHz | ss/tt |
| --- | --- | --- | --- | --- |
| systolic_array | 96.6 | 42.2 | 166.7 | 0.437 |
| mac_pe | 122.2 | 54.8 | 211.9 | 0.448 |
| conv_window | 416.7 | 199.2 | 653.6 | 0.478 |
| deep_acc | 289.0 | 130.4 | 469.5 | 0.451 |
| skew_fifo | 413.2 | 185.5 | 662.3 | 0.449 |
| dma_ctrl | 147.7 | 52.9 | 218.3 | 0.358 |
| requant_unit | 1587.3 | 666.7 | 2500.0 | 0.420 |
| zero_gate | 446.4 | 204.1 | 709.2 | 0.457 |

Median `ss/tt` = **0.449** over eight blocks; range 0.358 to 0.478. Guardrail met: `mac_pe`
pre-layout tt 122.2 MHz against the routed 101.9 MHz, 20 % apart, which is the expected direction
and size for a netlist with no wires.

## Verdict: **adopt the measurement, reject the third clause of the hypothesis**

The ratio passes the criterion by a wide margin — the slow corner is **2.2× slower**, not 1.25×,
and it is remarkably uniform across blocks, which is what a standard-cell process corner should
look like. So: **a tt clock is not a clock target**, and `reports/phase16_pnr.json` being tt-only
now has a measured size attached to it instead of a caveat.

The third clause was wrong, and it matters. `requant_unit` is *not* the block that decides the
die's clock. In the routed tt numbers it looked like the bottleneck (54.2 MHz against everything
else at 100 to 200), but that is a consequence of its own wires and size, not of its logic: on
identical terms at ss it runs at 666.7 MHz. The array, which has never been routed, is the slow
one on logic alone — **42.2 MHz at ss** — and routing can only make that worse.

So the die's clock target is **set by the array at the slow corner, somewhere in the tens of
megahertz**, and not by `requant_unit`. Anyone quoting 122.8 MHz for this design is quoting a
typical-case estimate for a part of it.

## What stays unmeasured

- **Routed ss.** The flow cannot place and route at ss on this machine (1 GB), so the honest
  statement is a pre-layout ratio plus a tt routed number, not a routed slow corner. PHY-2 stays
  **not met**, with a new baseline.
- **Wire RC** at any corner: this OpenROAD build has no OpenRCX.
- **Hold:** `report_worst_slack -max` only. Min is a separate pass and would be the next stage.

## Consequence for the tapeout track

The first die's bring-up plan should assume tens of megahertz, and the probe's clock divider
should be built for a range whose bottom is well under 40 MHz — a probe that only works at
50 MHz cannot be characterised on the silicon it is fabricated on. That is a change to the
wrapper, not to the mesh, and it is cheap now and expensive later.
