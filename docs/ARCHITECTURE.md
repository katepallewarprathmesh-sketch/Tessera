# Tessera: the architecture

Tessera is a complete INT8 inference machine: a systolic mesh, the memory system that feeds it,
the arithmetic that survives quantisation, and a network small enough to watch. This document
describes the machine itself — what each block does, why it exists, what it costs, and where it
now sits on silicon area. Sections 1 to 4 are the datapath; section 5 is the clock rule the
physical flow forced on the design; sections 6 and 7 are the place-and-route flow and the probe
that exists to be measured one day; section 8 lists what is deliberately still outside.

The numbers are in [RESULTS.md](RESULTS.md); the way to reproduce them is in [VERIFY.md](VERIFY.md);
the rules that decided the shape of the machine are in [design-principles.md](design-principles.md).

---

## 1. The shape of the problem

A convolution is a loop nest: for every output pixel, for every kernel tap, multiply and add.
On a general purpose core that is one multiply per instruction. On a mesh it is one multiply per
cell per cycle, and the operands arrive as a wavefront rather than as loads.

The choice that fixes everything else is *where the partial sum lives*.

| dataflow | the accumulator sits in | what moves | what it costs |
| --- | --- | --- | --- |
| **output stationary** (chosen) | the cell | operands, east and south | one accumulator per cell, one writeback per tile |
| weight stationary | the weight register | activations, broadcast | weight residency wins, but every band needs its own adder tree |
| row stationary | a row of cells | reduced partials | fewer multipliers, much harder control |

Output stationary is the choice because the network is two small convolution layers followed by
one small classifier. Weights are resident and read once per layer, activations are reused nine times
through a sliding window, and partial sums never leave the cell until the tile ends. That keeps
the mesh cheap, exact, and easy to reason about cycle by cycle.

---

## 2. The machine, block by block

```
   pixel frame          activation store            memory controller
   8 x 8, int8          2 KB, int8, activations      bank + line addressing,
        |                    |                       one line per cycle
        |  load              |  request                     |
        v                    v                              v
   +--------------------------------------------------------------+
   |                     banked stream buffers                     |
   |        16 banks x 64 bit lines, 24,576 bits, 2 x buffered     |
   +--------------------------------------------------------------+
             |                                    |
             | feed                               | weights resident
             v                                    v
   +--------------------------------------------------------------+
   |                    8 x 8 systolic mesh                        |
   |   64 cells, each int8 x int8 -> int32, one multiply per cycle |
   |   operands flow east and south, partial sums stay put          |
   +--------------------------------------------------------------+
             |
             v   one whole output row per pass
   +--------------------------------------------------------------+
   |                    requantiser, 8 lanes                       |
   |   dequantise, bias, ReLU, rescale, saturate -> int8           |
   +--------------------------------------------------------------+
             |
             v   write back into the activation store, next layer
   +--------------------------------------------------------------+
   |                    classifier, argmax                         |
   |   10 logits -> one digit                                      |
   +--------------------------------------------------------------+
```

### The cell

Every cell does the same three things on every enabled clock: forward the value arriving from
the west one hop east, forward the value arriving from the north one hop south, and add the
product of the two to its accumulator. On the first beat of a frame the accumulator is loaded
with that product instead of accumulating it.

That is the entire cell — two skid registers, one multiplier, one adder. Everything the machine
does, the skew, the reuse, the overlap of loads with compute, falls out of sixty-four of them
doing exactly this on the same clock.

### The mesh

An 8 by 8 mesh holds a 64 tap frame. Convolving a 3 by 3 kernel over an 8 by 8 image needs 576
multiplies; the mesh does them in 22 cycles instead of 576, because 64 of them happen per cycle
and the wavefront needs 3·8 − 2 = 22 beats to fill and drain.

A 9 tap kernel does not divide 64 evenly, so the naive schedule pads it to 16 taps and pays for
2 tiles what a deeper accumulator pays for one. Tessera streams all 9 taps behind a single
accumulator, so a layer costs (rows + taps + cols − 2) cycles rather than a whole padded tile.
That one decision is the difference between 3,168 cycles and 2,482.

### Line buffers and skew

A 3 by 3 window over an 8 by 8 image reads every pixel nine times if you materialise the
windows. Three row buffers slide instead: each pixel is read once and shifted through, and the
window falls out for free.

Rows and columns then have to arrive at the cell that needs them at the right beat. Row *i* is
delayed by *i* cycles and column *j* by *j*, so the wavefront enters the mesh as a diagonal and
every cell sees its two operands in the same cycle. The queues that do this also let the loader
run a full tile ahead of the mesh, which is what keeps the multiply units busy across a layer
boundary.

### The activation store and why it was the hard part

Activations need 8 reads and 8 writes in a cycle (one per lane). A register file does that
natively — and it is not a thing you can build at this size: 2 KB of flip flops with 16 ports is
2.049 mm² of pure logic and would dominate the chip.

Single ported SRAM gives one read and one write per bank per cycle, which is not enough for a
fully parallel layer. The design instead banks the store and exploits the *shape* of the access:
eight consecutive lanes want eight consecutive words, which is one line of one bank, so one
64 bit read serves all eight lanes. The write side is symmetric, one line per cycle. Hazards are
resolved by banking so that a lane never reads and writes the same bank in the same cycle.

That substitution costs 324 cycles — 10.5 % — against the version that cannot be built, and it
is the number that is real. It buys a 3.9× area reduction: 2.049 mm² of register file becomes
0.530 mm² of mesh, buffers and control.

### Double buffering and weight residency

The controller runs one tile ahead into the second buffer, so the mesh never waits for a fetch
that it could have started earlier. Weights are the cheaper half of the story: every tile of a
layer reads the same weight block, so it crosses the interface once per layer instead of once
per tile. On a build with no slack that is a free 17.5 %, and it is why the chosen configuration
is the one the search picks rather than the textbook ping-pong.

### The requantiser

A 32 bit accumulator cannot enter an 8 bit pipeline. Each output element passes through
dequantise, bias, ReLU, rescale by a power of two scale, and saturate to int8, one stage, one
lane, 432 cycles for the shipped network. Every step is integer, so the result is bit exact
against an independent integer reference — 400 held out digits, three layer boundaries, no
tolerance.

### The classifier

Ten logits, an argmax, one digit. It is deliberately trivial: the interesting part of this
design is that a real trained network runs end to end through it, not that the last block is
clever.

---

## 3. The network on the machine

```
input 8 x 8, int8      ->  conv 3 x 3, 8 kernels, ReLU   ->  conv 3 x 3 x 8, 8 kernels, ReLU
                       ->  dense 128 -> 10              ->  argmax
```

54 tiles for a batch of eight digits, 104,704 multiplies, 3,406 cycles, 66 % mesh utilisation.

The schedule is chosen, not typed in. A cost model prices every legal tiling of every layer, a
search ranks them, a learned policy predicts the ranking in milliseconds, and a compiler emits
and validates the schedule. That machinery is general enough to map ResNet18, MobileNetV2 and a
transformer block — see [RESULTS.md](RESULTS.md) for what it gains on each.

---

## 4. Why the memory is the interesting constraint

The mesh is not the bottleneck and never was. Three separate measurements say so:

1. The mesh accumulates for 2,542 of 3,406 cycles; the rest is arithmetic and scheduling.
2. Requantisation costs 432 cycles, which the analytical model did not have — the reason the
   model said 2,482 and the machine says 3,406.
3. 206 cycles are lost waiting on memory, and all of them are in two tiles: the first tile of
   conv2 and the first tile of the dense layer.

Point 3 looked like the frontier, and phase 13 measured it rather than assuming it. Both stalls
are a cold start: the first tile of a layer cannot run a tile ahead of a fetch that has no
predecessor. A two line fill was built and simulated, and it removes 254 of the 1,139 fill cycles
and exactly **zero** batch cycles: the remaining 206 stalls are waits on the tile that *produces*
the next layer's first window, which is a dependency and not a bandwidth limit. The wider fill is
kept in the repository as a measurement and is not shipped (`reports/phase13_wider_fill.json`).
The frontier is therefore the dependency itself — deeper overlap between layers — not the fill.

---

## 5. The clock rule

There is exactly one clock in the datapath, `clk`, and it is an input. No block in `chip/rtl/` or
`chip/probe/` generates, divides, gates or selects a clock: the divider that once sat in
`bl_probe_ctrl.v` was removed, and the report says why. Three separate tools found it.
Equivalence simulation caught the divide by two that made the CRC answer arrive a frame late;
the clock tree refused to build a generated clock on an output pin; and the routed timing run had
no clock to constrain at all, because the block with a divided clock had no `clk` port in the
netlist that reached the flow. A design that derives a clock looks correct in simulation until it
is asked an awkward question, and then it looks correct in three fewer places at once.

The probe therefore runs on the pin clock, reports what that clock is doing in a status bit, and
lets a tester compare the two. That is the only clock monitoring architecture in the machine, and
it exists so that a bench can check the assumption instead of trusting it.

---

## 6. From netlist to geometry

Everything above describes a netlist. Phase 14 to phase 16 gave it a place to live.

```
chip/rtl/*.v  chip/probe/*.v
        |
        |  yosys, sky130_fd_sc_hd, filtered liberty (no level shifters, decaps, taps, fill)
        v
   mapped netlist  ---- phase 9, 11, 15: cells, area, timing estimate
        |
        |  openroad: floorplan, tap cells, rows, placement at a 45 % target, 45-49 % achieved
        v
   placed DEF      ---- phase 16: legal rows, HPWL, cell area
        |
        |  clock tree (one propagated clock, no generated clocks)
        v
   clocked DEF
        |
        |  global route -> check_antennas -> repair_antennas -> global route -> detailed route
        v
   routed DEF      ---- 9 of 10 blocks, 0 DRC violations, 5 antenna violations reported
        |
        |  OpenRCX extraction from the routed geometry, then STA at tt / ss / ff
        v
   signed corners  ---- reports/routed_sta.json
        |
        |  gate level simulation of the routed netlist against the RTL, 1,000 cycles each
        v
   equivalence     ---- 9 of 9 routed netlists, 9,000 cycles, 0 mismatches
```

Four decisions in that flow are worth writing down, because each was forced by a failure:

1. **Placement and routing run in two processes.** One process that places and then routes is OOM
   killed on this machine; the router inherits the placement memory and dies at the switch.
2. **The antenna repair happens between global route and detailed route.** After detailed routing
   there is no free track to insert a diode into, and the router refuses with `Cannot create wire`.
3. **The liberty filter keeps the antenna diode cell.** `physical/filter_liberty.py` used to drop
   every `diode` cell along with the level shifters and decaps; that silently disabled antenna
   insertion two layers away, from a file that has nothing to do with routing.
4. **The power grid is a separate artifact, not a routed chip.** Tap cells, `met1` rails and
   `met4`/`met5` straps exist, connect and pass `check_power_grid`, but the same DEF with signal
   routing does not converge in this flow (no `follow_pins`, `met1` rails across cell pins). The
   artifact is kept and labelled (`physical/pdn/probe_n2.rails.def.gz`).

What the geometry cost, per block, is in `reports/phase16_pnr.json`; the corners are in
`reports/routed_sta.json`; the drawings are `docs/plan_*.svg`.

### Why the corners are not one number

Routed STA on the probe closes at 90.8 MHz typical, 39.9 MHz slow, 163.4 MHz fast. Across the nine
blocks the slow corner is 2.15× the typical path, median, minimum 1.82 and maximum 2.58. Any single
frequency for this design would therefore be a choice about which reader it is for. The documents
quote the triple and the spread, and the router's own pre-extraction estimate (84.0 MHz on the
probe) is quoted next to it as what an estimate is worth: 8 % low.

---

## 7. The probe, and the contract with a bench

`chip/probe/` is the only part of the repository written for someone else to hold in their hand.

| block | what it is | why it exists |
| --- | --- | --- |
| `bl_probe.v` | an 8 by 8 mesh plus a tile sequencer, int8 in, int32 accumulate | the smallest thing that can be asked a fabrication question |
| `bl_probe_ctrl.v` | an 8 bit register interface, a frame memory and a CRC | so the answer arrives over six wires and a clock, not a logic analyser |
| `probe_n2.v` | the block that reaches the flow: mesh, controller, one pin clock, a flat port list a bench can drive | 3,388 cells, 280.34 µm square, routed |

The interface is fixed and small: `0x01` start, `0x02` status, `0x03`/`0x04` `cyc_total`,
`0x05`/`0x06` `cyc_drain`, `0x07`/`0x08` beats, `0x09` clock monitor, `0x10 + i` frame bytes,
`0xA5` identify. The known-answer test has a golden CRC of `0x39` over a fixed frame with status
bits `{crc_match, crc_valid, done, busy}` at address `0x0F`; seven configurations pass, including
the one where the internal clock monitor must agree with the pin clock.

Two things about that contract are deliberate:

- **The prediction is registered before the die exists.** `reports/bl_probe.json` holds
  `cyc_total`, `cyc_drain` and `macs_per_cycle` per row, published before any silicon, so that
  agreement means something and disagreement is informative rather than embarrassing.
- **The block is boring on purpose.** A probe that is clever cannot separate "the process is fine"
  from "the design is fine". This one can, because its expected answer is a constant.

`systolic_n4.v` is the same mesh at N=4, kept because N=8 cannot be placed on this machine (the
router is OOM killed at about a minute). It is 10,933 cells, 81,346 µm², closing at 103.6 MHz
typical, and it proves the mesh itself routes — the probe proves the mesh plus its controller
routes.

---

## 8. What is deliberately outside the machine

Tessera is still a designed chip, not a fabricated one, and the difference is now a specific list
rather than a slogan.

| outside | what it would take | where it is recorded |
| --- | --- | --- |
| pad ring, IO cells, ESD | a pad library and a package decision | `docs/TAPEOUT.md` gate 6 |
| SRAM macros with LEF and LIB | a memory compiler; three blocks stop at this wall | `reports/phase16_pnr.json` `not_routable` |
| full chip integration (`npu_top`) | the macros above, then a top level floorplan | gate 4 |
| IR drop signoff | a PDN that routes with the signals, plus a power budget | `reports/pdn_grid.json` |
| layout and LVS signoff | Magic and Netgen, which need a container this machine cannot run | gates 4 and 5 |
| a die | money: 4 tiles at €280-320 minimum, and a decision to spend it | gate 3 |
| five antenna violations | a fix that does not cost area somewhere else | `reports/phase16_pnr.json` `probe_n2.antenna` |

The frequency and area figures this repository quotes are therefore timed and routed numbers from
an open flow with an open PDK, not signoff numbers from a foundry deck. RESULTS.md says exactly
what each figure includes, and `tools/check_readme.py` recomputes the front page's numbers from the
reports on every test run.
