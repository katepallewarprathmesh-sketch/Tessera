# Tessera: the measured numbers

Every figure below names its own basis. Nothing here is copied forward from a presentation: each
row is produced by running the machine and can be regenerated with the commands in
[VERIFY.md](VERIFY.md).

**Bases.** `simulation` — cycle-accurate simulation of the shipped design. `integer reference` —
an independent pure integer model written separately from the hardware, used to prove the
hardware right. `synthesis estimate` — mapped standard cells, no placement, no routing.
`timing estimate` — a static timing pass over mapped logic, one typical corner. `route` —
floorplan, placement, clock tree and routed wires from OpenROAD, with the router's own DRC count.
`routed sta` — static timing on that DEF with parasitics extracted from the routed geometry, one
propagated clock tree, three process corners. `gate sim` — the routed netlist simulated against
its RTL over random stimulus. `analytical` — a cost model, valid for ranking, not for quoting as
measurement.

---

**Where these come from.** `reports/measurements.json` holds one record per configuration, and every
metric inside it names its own basis and the report it was copied from. `make db` rebuilds it,
`make dbcheck` validates it against the reports, and a value recorded as modelled cannot be returned
by a query that asks for measured data. The tables below are that file, written out.

## The dashboard

| metric | value | basis |
| --- | --- | --- |
| cycles per batch of 8 digits | **3,406** | simulation |
| cycles per digit | **426** | simulation |
| clock, pre-layout | **122.8 MHz** | timing estimate over mapped logic; the routed probe closes at 84.0 MHz in the router and 90.8 / 39.9 / 163.4 at tt / ss / ff with extracted RC |
| time per digit | **3.47 µs** | timing estimate |
| digits per second | **288,432** | timing estimate |
| area | **0.530 mm²** | synthesis estimate |
| streaming buffer storage | 24,576 bits | synthesis estimate |
| accuracy, 400 held out digits | **98.75 %** | simulation, bit exact against the integer reference |
| accuracy, full 1,797 digit split | **97.83 %** | integer reference |
| mesh utilisation | **66 %** | simulation |
| multiplies per batch | 104,704 | analytical, confirmed by simulation |

---

## The cycle budget

A batch of eight digits is 54 tiles: conv1 1,306 cycles, conv2 1,659, dense 441, plus
requantisation and boundary overheads.

| component | cycles | share |
| --- | --- | --- |
| mesh accumulating | 2,542 | 74.6 % |
| requantisation | 432 | 12.7 % |
| hand-off and launch gaps | 108 | 3.2 % |
| cold start stalls | 206 | 6.0 % |
| priming and fill | 118 | 3.5 % |
| **total** | **3,406** | |

The four numbers that describe the same workload:

| model | cycles | what it assumes |
| --- | --- | --- |
| analytical tiling | 2,482 | no requantisation, ideal memory |
| per tile simulation | 2,542 | requantisation added |
| whole network, ideal memory | 3,082 | 8 read and 8 write ports, not physically realisable |
| **whole network, buildable memory** | **3,406** | SRAM compatible banking — **this is the number to quote** |

The 324 cycle gap between 3,082 and 3,406 is not overhead to be squeezed away by better
scheduling: every one of those cycles is a counted stall caused by giving up sixteen ports for
banked single port memory.

---

## Memory configurations, all measured over 400 held out digits

| configuration | cycles | area (mm²) | bit exact | accuracy |
| --- | --- | --- | --- | --- |
| register file, 8 read + 8 write ports — reference only, not physically realisable | 3,082 | 2.049 | yes | 98.75 % |
| banked, one buffer per stream | 5,082 | — | yes | 98.75 % |
| banked, one buffer, weights resident | 4,195 | — | yes | 98.75 % |
| banked, ping pong | 3,406 | — | yes | 98.75 % |
| **banked, ping pong, weights resident — shipped** | **3,406** | **0.530** | yes | 98.75 % |
| banked, ping pong, 8 banks | 3,406 | — | no | 53.25 % |

The last row is the most useful experiment in the repository. Eight banks is not slower than
sixteen, it is **wrong**: conv2's eight lanes land on lines 0,1,2,3,6,7,8,9, which modulo eight
banks is two collisions per fetch, and a collision returns stale data rather than stalling. Same
cycle count, same counters, 45 percentage points of accuracy gone. The memory search now
rejects that configuration before it is built rather than after.

### The lane by lane bench, which was failing and now passes

`make memequiv` replays one stimulus into the behavioural buffer and into the macro-backed one and
compares every lane on every read. It failed for a while, and both causes are recorded because both
were real:

| `make memequiv` | before | after |
| --- | --- | --- |
| lane reads compared | 235 | 235 |
| mismatches | 235 | **0** |
| conflicts, out of window reads, reads | agree at 11, 34, 35 | agree at 11, 34, 35 |

The bench was written before phase 13A added a second fill port and left `f2_we`, `f2_line` and
`f2_data` floating; tying them off took 235 mismatches to 230. The remaining 230 were a genuine RTL
defect: `bank_buf_sram.v` muxed the lane byte with an `always @(*)` block over `bank_rdata`, an
unpacked array of nets driven by the macro instances inside a `generate`, so the block was sensitive
to the two index registers and not to the array. A macro write landed, the bank data bus carried the
right line, and `r_data` stayed unknown for the whole run. The mux is now one continuous `assign`
per lane inside a `generate`.

The fix moves no published number. The macro-backed network was re-run at 400 held out images
afterwards: 3,406 cycles a batch, 98.75 %, bit exact, 50 of 50 batches — identical to the
behavioural build. The network's schedule happened to hide the sensitivity bug; the lane by lane
bench did not, which is the argument for keeping both.

---

## The activation store, as memory

The store the datapath uses is a register file: eight read ports, eight write ports, 4 KB of
flops. Nothing turns that into a macro. `chip/rtl/act_mem_sram.v` is the same store on sixteen
single ported macro banks, and both halves of the question were answered by running something.

What the store actually sees came first, because the access pattern depends on how the sequencer,
the requantiser and the DMA interleave and cannot be read off the code with confidence. One batch
of the whole network was traced, every cycle (`+ACTTRACE`), and the trace is committed:

| over one batch, 8,089 cycles | count |
| --- | --- |
| line reads, one line a cycle for the DMA | 1,139 |
| line writes, one line a cycle from the requantiser | 416 |
| of those, inside a single 8 word line | 416 |
| straddling two lines | 0 |
| host loads during preload | 512 |
| cycles where a write wanted the bank the read was using | 2 |

That last row is why sixteen banks is the right number and eight is not: banking costs two
cycles of deferral in a batch, and the write waits in a two entry holding register rather than
stalling the DMA. The equivalence bench replays the same trace into the register file and into the
banked store, compares every wide read, then walks all 512 lines of both:

| equivalence | result |
| --- | --- |
| wide reads compared bit for bit | 1,139 |
| lines compared word for word | 512, of which 480 fully defined |
| bits compared | 30,720 |
| mismatches | 0 |
| writes dropped, split or stalled | 0 |

The macro registers its read, so the fill engine's write strobe, line index and done pulse all
move one cycle later to meet the data. That re-timing is in the datapath, behind `ACTSRAM`, and
the whole network was run with it on — 400 held out images, 50 simulations of eight:

| 400 held out images, store on macro banks | result |
| --- | --- |
| cycles a batch | 3,406, the same as the register file store |
| every layer against the integer reference | exact, 50 of 50 batches |
| accuracy | 98.75 %, 5 wrong of 400, the same images |
| bank conflicts the store had to absorb | 0 |
| writes dropped | 0 |

So the store the datapath ships with would be a register file, and the same store on sixteen
macro banks costs no cycles at all: the fill was already hidden behind compute, so one cycle of
extra fill latency per tile disappears into the shadow. What this is not: there is no memory
compiler here, so the banked store has a synthesizable geometry and no extracted macro area,
access time or power.

---

## Two lines a cycle, and why it saves nothing

The fill engine moves one line a cycle. Phase 13A gives it two: a second read lane on the
activation store, a second write port on the stream buffer, and a pairing rule that keeps the two
lines in different banks so nothing arbitrates. A window of n lines is filled in ceil(n/2) cycles.

| 400 held out images | one line a cycle | two lines a cycle |
| --- | --- | --- |
| fill cycles a batch | 1,139 | 885 |
| of those, two lines at once | 0 | 396 |
| stall cycles a batch | 206 | 206 |
| **cycles a batch** | **3,406** | **3,406** |
| accuracy | 98.75 % | 98.75 % |

The fill is 254 cycles shorter and the network takes exactly the same time. That is the whole
result: the 206 stall cycles are waits on the tile that *produces* the next layer's first window,
so they are dependency waits and not bandwidth waits, and halving a fill cannot touch a wait for
something that has not been computed yet. The build is kept and not shipped — it costs a second
read lane and a second write port to buy nothing.

---

## A loop that keeps the hardware in it

A search over the datapath's own switches, where the oracle is not a model of the design but a
simulation of it: every candidate is built and run on eight held out digits, and the number that
comes back is what the search learns from. Nothing in the loop is cheaper than the thing it
predicts.

| | random proposals | surrogate + expected improvement |
| --- | --- | --- |
| best cycles found, mean of 3 seeds | 3,424 | **3,406** |
| seeds that reached the best build | 2 of 3 | **3 of 3** |
| proposals to reach it | 2.3 | 2.0 |
| surrogate error on held-out builds | 310 cycles | 809 cycles |

The honest reading is that this objective is too coarse for a surrogate to show off: of the 48
legal configurations in the space, 13 tie at 3,406 cycles, so any search stumbles into the best
build within three probes and the surrogate's own held-out error is several hundred cycles, which
means it cannot tell a 3,406 build from a 3,460 one. Both facts are in the report. What the loop
does provide is the thing a search is supposed to provide — the tie set, the legality filter whose
every rule cites the measurement that made it, and a candidate table where each row is a design
that was actually built.

---

## Timing

| block | estimated clock | note |
| --- | --- | --- |
| memory controller | 305.8 MHz | not binding |
| mesh, eight row accumulate chain | 128.1 MHz | the chain was the limit |
| streaming buffers | **122.8 MHz** | binding at the system level |
| mesh, pipelined accumulate | **162.0 MHz** | +7.79 % area |

Pipelining the accumulate chain raises the mesh by 1.26× on the same source (1.37× measured on a
separate mapping run — the mapper is heuristic, so both are published). The system clock stays at
122.8 MHz because the streaming buffers remain the binding path, so the pipelined mesh is built,
verified and left switched off: it costs 54 cycles per batch and buys no end to end time today.
It becomes free the moment the buffers are the thing being widened.

**What these numbers include.** Ideal clock, zero wire delay, no parasitics, no crosstalk, one
typical corner, a dedicated static timing pass driven by a standard cell library. They are
estimates with no geometry behind them, and the routed section below is what happens when geometry
arrives: the controller's 305.8 MHz becomes 100 MHz, and the mesh's 128.1 MHz estimate is replaced
by 103.6 MHz (tt), 45.7 MHz (ss), 154.9 MHz (ff) on a routed N=4 array.

---

## Place and route

The timing section above says plainly that there is no place and route behind it. There is now.
An OpenROAD build, a sky130A PDK and an OpenRCX rule deck were installed outside the repository;
`physical/synth.tcl` maps each block with yosys, `physical/pnr.tcl` runs floorplan, tap cells,
placement, clock tree, global route, an antenna check and repair, a second global route and
detailed route in two processes, and `physical/sta_corner.tcl` extracts parasitics from the routed
geometry and times three process corners. `make pnr` writes `reports/phase16_pnr.json` and
`reports/routed_sta.json`.

**9 of 10 blocks routed**, 23,381 cells, 196,242 µm² of routed area, **0 DRC violations**. The
tenth, `npu_top`, has no geometry to place because its SRAM macros have no LEF or LIB.

| block | cells | area µm² | die µm | closes at (route) | tt / ss / ff MHz |
| --- | --: | --: | --: | --: | --- |
| zero_gate | 145 | 1,459 | 75.58 | 267 | 291.1 / 159.8 / 337.3 |
| deep_acc | 196 | 1,839 | 82.72 | 235 | 256.5 / 116.3 / 412.9 |
| skew_fifo | 177 | 2,893 | 98.44 | 262.7 | 286.0 / 136.2 / 366.2 |
| mac_pe | 607 | 5,060 | 125.31 | 101.9 | 106.2 / 50.9 / 166.4 |
| conv_window | 932 | 13,070 | 189.16 | 195.4 | 225.7 / 108.7 / 289.6 |
| requant_unit | 4,379 | 27,967 | 269.11 | 54.2 | 56.7 / 26.3 / 92.3 |
| dma_ctrl | 2,624 | 31,667 | 283.45 | 100 | 134.3 / 52.2 / 181.0 |
| probe_n2 | 3,388 | 30,941 | 280.34 | 84 | 90.8 / 39.9 / 163.4 |
| systolic_n4 | 10,933 | 81,346 | 444.03 | 93.7 | 103.6 / 45.7 / 154.9 |

The clock is the finding, and now the *corner* is the finding inside the clock. The controller was
estimated at 305.8 MHz pre-layout and closes at **100 MHz** once the wires and the clock tree exist.
The single multiply-accumulate closes at 101.9 MHz. And the slow corner costs a median of **2.15×**
the typical path across the nine blocks (minimum 1.82, maximum 2.58), so the probe's honest summary
is three numbers, not one: 90.8 MHz typical, **39.9 MHz slow**, 163.4 MHz fast.

**The antenna question was asked and it is not zero.** `check_antennas` on the routed probe sees
3,513 nets and reports **5 antenna violations** after routing (`clk_i`, `busy_o`, `cmd[0..2]`). The
repair stage inserted 3 diodes and the count did not reach zero. The five are reported as five. The
first attempt at that stage failed twice — the diode cell had been filtered out of the liberty two
layers away, and the repair ran after detailed routing where no track was free — and both failures
are in `docs/TAPEOUT.md` rather than in a comment nobody reads.

**The power grid exists as an artifact.** `physical/pdn/probe_n2.rails.def.gz` holds 970 tap cells,
`met1` rails and `met4`/`met5` straps, connected and passing `check_power_grid`. The same DEF with
signal routing does not converge in this flow, so it is labelled `route_partial` and no IR drop is
quoted (`reports/pdn_grid.json`).

**Power, with measured activity.** On the routed probe, vectorless power is 1.98 mW and the same
netlist with the probe's own recorded pin activity is **1.81 mW** — a ratio of 1.0 between the two
ways of asking, with sequential logic at 60.1 % of it (`reports/activity_power.json`). This is not
silicon power: it is a timed, routed netlist with a real clock tree and switching counts from a
simulation.

**The netlists are still the RTL.** `physical/gate_equiv.py` puts the behavioural sky130 models of
the standard cells and the RTL in one simulation, drives both with the same random stimulus and
compares every output on every edge: **9 of 9 routed netlists, 9,000 cycles, 0 mismatches**,
the boundary-law probe included. Place and route changed where the logic sits, not what it computes.

**What these numbers are not.** The extracted RC is real geometry through OpenRCX, but the flow is
open source from end to end and nothing here is signoff: no pad ring, no IO, no ESD, no macro LEF,
no IR signoff, no LVS. The two blocks that would need a memory compiler are absent with a reason in
`not_routable`, and the mesh is routed at N=4 rather than N=8 because the N=8 array is killed by
the out of memory killer at about a minute on this machine.

---

## Accuracy

The network has two conv layers of eight 3 by 3 kernels and a 128 to 10 classifier, trained on
the official 3,823 digit training split and tested on the official 1,797 digit test split,
written by people it never saw.

| metric | value |
| --- | --- |
| float32 accuracy | 96.72 % |
| INT8 accuracy, full split | **97.83 %** |
| hardware simulation vs integer reference | identical on all 1,797 digits |
| accuracy on the 400 digit simulation sample | 98.75 % |
| drawn digits, 18 variants | a 1 reads as 1 in 18 of 18 |
| shift +1 px | 95.16 % |
| rotate +8 deg | 95.44 % |
| rotate +16 deg | 87.76 % |
| thinner strokes | 96.44 % |
| sensor noise | 92.38 % |
| different handwriting source, raw | 47.5 % |
| different handwriting source, normalised | **67.8 %** |

An earlier version of this project reported 99.3 % on a random split of a single 1,797 digit
pool, where the same writers appeared on both sides of the split. The official cross writer
split gives 97.83 %, and five fold cross validation inside one writer pool reports 98.0 % for
the same reason. 97.83 % is the figure for handwriting by someone the network has never met.

**This number moved, and the change is the record.** It read 97.33 % for several months, from an
earlier integer reference. `python3 chip/model/net_int_ref.py` was re-run against the current
weights and fixed point parameters on 2026-12-29 and reports 97.83 % on all 1,797 digits, with the
float path and the fixed point path agreeing on 100.00 % of classifications
(`reports/integer_reference.json`). The 400 digit sample is unchanged at 98.75 %. Principle DP-5
says a documented number does not move without a re-measurement, so the re-measurement is here,
with the old value named rather than overwritten in silence.

---

## The mapping engine, measured on the same array

The mesh is 8 by 8, so every mapping below is one the hardware can actually run.

| workload | default mapping | learned policy | gain | joint search |
| --- | --- | --- | --- | --- |
| digits | 3.500 | 2.352 | +32.8 % | 1.962 |
| ResNet18 | 2.732 | 1.931 | +29.3 % | 1.913 |
| MobileNetV2 (held out) | 3.500 | 1.748 | +50.1 % | 1.508 |
| transformer block (held out) | 2.705 | 1.860 | +31.2 % | 1.839 |
| attention only (held out) | 3.500 | 1.773 | +49.3 % | 1.701 |

Mean gain on architectures the policy never trained on: **43.5 %**. The policy lands within
7.8 % of full joint search while taking about 1.3 ms instead of 12.5 s.

Two other experiments, reported because the result is the point:

- **Structured 2:4 pruning** takes the shipped network from 98.75 % to 94.50 % while removing
  49.8 % of the multiplies, and saves **zero cycles** — the mesh has no zero skip and no 2 of 4
  weight muxing. Sparsity is a power mechanism in the model, not a cycle mechanism.
- **Five seed reproducibility** gives a mean gain of 15.95 % against the strongest baseline and
  21.27 % on held out workloads, and shows the unguarded policy emitting an infeasible mapping
  on a held out transformer in 4 of 5 seeds. The validator is what makes the deployed policy
  safe, not the policy alone.

---

## What is not measured, and what it would take

This section used to open with "there is no signoff timing tool, no place and route, no memory
compiler and no extractor on the machine this was built on". Three of those four are now false, so
the list is rewritten rather than softened.

| measured now | tier | where |
| --- | --- | --- |
| placed, clocked and routed geometry for 9 of 10 blocks | route | `reports/phase16_pnr.json` |
| parasitics extracted from the routed geometry with OpenRCX | extract | `reports/routed_sta.json` method |
| clock and critical path at tt, ss and ff with a propagated clock tree | sta | `reports/routed_sta.json` |
| gate level equivalence of every routed netlist against its RTL | gate_sim | `phase16_pnr.json` `gate_equiv_summary` |
| antenna violation count from the flow's own check | route | `phase16_pnr.json` `probe_n2.antenna` |
| power with switching activity recorded from a simulated frame | sta_activity | `reports/activity_power.json` |
| a supply grid that connects and passes `check_power_grid` | route_partial | `reports/pdn_grid.json` |

| still not measured | would need |
| --- | --- |
| IR drop and electromigration | a PDN that routes together with the signals, and a power budget |
| SRAM macro area, access time and power | a memory compiler for 16 banks of 64 bits by 32 lines; three blocks have no geometry without it |
| DRC on a chip level layout, LVS | Magic and Netgen, which need a container this machine cannot run |
| pads, IO, ESD, packaging, yield | a pad library, a package and a decision to spend money |
| anything at all from silicon | money: 4 tiles at €280-320 is the cheapest honest plan |

No die area is claimed anywhere. "Die" in the routed table is the DEF's own die box for a block,
which is a floorplan unit and not a chip. Mapped logic area is what the shipped build costs;
calling either of them chip area is the exact error this section exists to prevent.

---

## Scope: what each figure does and does not cover

Kept in one place, deliberately, so a reader can check any number against its basis.

- **Frequency, slack and critical path** come from three places and are labelled separately: a
  static timing pass over mapped logic with an ideal clock and zero wire delay (pre-layout); the
  router's own estimate on a routed DEF with estimated RC; and the corner pass on the same DEF with
  RC extracted by OpenRCX and a propagated clock tree. All three are static timing, none is signoff,
  and no number in this repository has ever come from silicon.
- **Area** comes in two kinds and they are never mixed. The 0.530 mm² figure is the sum of mapped
  standard cell areas with no placement and no routing: a lower bound on the real thing. The routed
  table's area is post-route cell area inside a floorplan, per block, with the die box beside it.
  Neither is a chip, and no IO is included in either.
- **SRAM macro area, access time and power** are not measured: there is no memory compiler on
  the machine this was built on, and no macro LEF or LIB either, which is why the memory blocks
  have no placeholders in the routed table. Buffer storage is counted in bits; what a foundry
  macro would cost in area and access time is still open.
- **Power** has one measurement and one model, labelled apart. The measurement is the routed
  probe with switching activity recorded from a simulated frame: 1.81 mW, ratio 1.0 against the
  same netlist's default assumption. The mapping engine's energy numbers are modelled from
  published 45 nm switching figures and are labelled analytical for that reason. Neither is
  silicon power.
- **Cycle counts** are register-transfer level, except the equivalence runs, which execute the
  routed gate level netlists for 1,000 cycles each and compare them with the RTL rather than
  counting anything.
- **Starvation levers.** Two ways to remove the 206 cold start cycles are priced (158 and 106
  cycles respectively) and neither is built. The 3,406 figure is with both unbuilt.
- **Bigger arrays.** The RTL weight buffer holds one layer of at most 1024 bytes, so a layer can
  be at most 128 taps deep on 8 lanes. The shipped network fits; ResNet18 and MobileNetV2 do
  not, and their numbers are model only. A 16 by 16 array is 1.5× faster on the digit network
  and 57.5 % of those cycles belong to layers whose weights cannot be streamed by that buffer —
  bigger arrays do not help a network that cannot be fed.
