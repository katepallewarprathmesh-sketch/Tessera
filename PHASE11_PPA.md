# Phase 11 — joint PPA, and the decision it produces

Every column below was measured somewhere else in this repository, and the table says
where. Nothing is estimated into a measured column, and power is deliberately absent
because there is no activity data behind it.

| configuration | cycles | logic mm² | buffer SRAM bits | MHz | µs/image | images/s |
|---|---|---|---|---|---|---|
| register file 8R+8W — **not buildable** | 3,082 | 2.049 | 16,384 | 128.1 | 3.01 | 332,511 |
| one buffer, weights refetched | 5,082 | 2.049 | 16,384 | 122.8 | 5.17 | 193,310 |
| one buffer, weights resident | 4,195 | 2.049 | 16,384 | 122.8 | 4.27 | 234,184 |
| ping pong, weights refetched | 3,406 | 3.725 | 32,768 | 122.8 | 3.47 | 288,432 |
| ping pong, weights resident | 3,406 | 2.887 | 24,576 | 122.8 | 3.47 | 288,432 |
| **ping pong, resident, macro build** | **3,406** | **0.530** | **24,576** | 122.8 | **3.47** | **288,432** |
| ping pong, resident, 8 banks — **infeasible** | 3,406 | 2.887 | 24,576 | 122.8 | 3.47 | — |

Sources: cycles from `reports/phase7_rtl.json` and `reports/phase8_rtl.json`; area from
`reports/phase7_synthesis.json`, `reports/phase9_timing.json` and
`reports/phase11_buffers.json` (mesh 341,501 µm², prefetcher 31,021 µm², buffers
measured per copy); frequency from `reports/phase9_timing.json`; storage counted from the
geometry. `hardware/phase11_ppa.py` rebuilds the table and `reports/phase11_ppa.json`.

## What the table decides

**One configuration is on the Pareto frontier for cycles against area: the macro build with
ping pong and resident weights.** It has the fewest cycles of any buildable configuration and
the smallest area by a factor of five, so there is no trade to make — it wins both.

The two rows that look competitive are not:

- **the register file** is 324 cycles faster and cannot be built: eight read and eight write
  ports over 2 KB is not an SRAM, and no memory compiler will produce it;
- **the 8-bank build** has identical cycles and identical area to the chosen one and is 45
  percentage points less accurate. Its cost does not show up in a PPA table at all, which is
  the phase's main lesson: an infeasible configuration can be Pareto optimal on paper.

**Weight residency pays for itself twice.** It removes 887 cycles from the single buffered
build and, in the double buffered one, removes a whole buffer copy — 8,192 bits and 0.84 mm²
of flop storage in the behavioural build — at identical cycles.

**Building the buffers out of macros is worth 2.36 mm²**, from 2.887 mm² to 0.530 mm², with
identical behaviour verified lane by lane and cycle by cycle. It is the single largest
improvement in this phase and it came from Phase 8, not from a scheduling change.

## The frequency column, and what it is worth

122.8 MHz comes from the Phase 9 pass: Liberty tables, ideal clock, zero wire delay, one
corner. It is optimistic. The mesh alone is 128.1 MHz, so **the memory is not the clock
limiter and making it faster would change nothing** — the design's frequency is set by the
mesh's unpipelined accumulate chain.

That also fixes where the next real gain is. A pipeline register halfway through the mesh's
eight rows would roughly halve the accumulate path, at the cost of one extra mesh cycle per
tile: 54 cycles on 3,406, or 1.6 %, for something like a 1.8× clock. That is the largest
remaining lever in the project and it is a datapath change, so it is in `GAP_ANALYSIS.md`
rather than in this phase.

## What is not in the table, on purpose

- **Power.** Not measured, not estimated from activity. The analytical energy model in
  `hardware/energy_model.py` would put a modelled number next to measured ones.
- **Macro area.** There is no memory compiler here, so the 24,576 bits are macro instances
  with no extracted area. The logic area is measured; the memory area is a line item waiting
  for a compiler.
- **Placement and routing.** No floorplan, so no wire delay, no congestion, no clock tree.
  Every number above is pre-placement.
