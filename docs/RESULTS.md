# Tessera: the measured numbers

Every figure below names its own basis. Nothing here is copied forward from a presentation: each
row is produced by running the machine and can be regenerated with the commands in
[VERIFY.md](VERIFY.md).

**Bases.** `simulation` — cycle-accurate simulation of the shipped design. `integer reference` —
an independent pure integer model written separately from the hardware, used to prove the
hardware right. `synthesis estimate` — mapped standard cells, no placement, no routing.
`timing estimate` — a static timing pass over mapped logic, one typical corner. `analytical` — a
cost model, valid for ranking, not for quoting as measurement.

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
| clock | **122.8 MHz** | timing estimate |
| time per digit | **3.47 µs** | timing estimate |
| digits per second | **288,432** | timing estimate |
| area | **0.530 mm²** | synthesis estimate |
| streaming buffer storage | 24,576 bits | synthesis estimate |
| accuracy, 400 held out digits | **98.75 %** | simulation, bit exact against the integer reference |
| accuracy, full 1,797 digit split | **97.33 %** | integer reference |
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
typical corner, a dedicated static timing pass driven by a standard cell library. There is no
place and route behind them and no signoff, so they are estimates: expect the real silicon to be
slower. Every frequency in this repository carries that sentence.

---

## Place and route

The timing section above says plainly that there is no place and route behind it. There is now.
An OpenROAD and a sky130A PDK were installed outside the repository, `physical/synth.tcl` maps each
block with yosys, `physical/pnr.tcl` runs floorplan, placement, clock tree, global route and
detailed route in two processes, and `make pnr` writes `reports/phase16_pnr.json`. Seven blocks
placed, clocked and routed; every route has **zero TritonRoute violations**.

| block | cells | area µm² | HPWL µm | critical path | closes at | power mW |
| --- | --- | --- | --- | --- | --- | --- |
| zero_gate | 145 | 1,459 | 1,961 | 3.75 ns | **267 MHz** | 0.52 |
| deep_acc | 196 | 1,839 | 2,753 | 4.26 ns | 235 MHz | 0.61 |
| skew_fifo | 177 | 2,893 | 4,284 | 3.81 ns | 263 MHz | 1.13 |
| mac_pe | 607 | 5,060 | 9,076 | 9.81 ns | 102 MHz | 2.06 |
| conv_window | 932 | 13,070 | 24,802 | 5.12 ns | 195 MHz | 4.67 |
| requant_unit | 4,379 | 27,967 | 68,919 | 18.46 ns | 54 MHz | 14.6 |
| dma_ctrl | 2,624 | 31,667 | 61,067 | 10.00 ns | **100 MHz** | 10.4 |

The clock is the finding. The controller was estimated at 305.8 MHz pre-layout and closes at
**100.0 MHz** once the wires and the clock tree exist: same source, same library, three times
slower, because the estimate had no wire delay and no clock tree. The single multiply-accumulate
that the whole array is built from closes at 102 MHz, which is also about where the analytical
122.8 MHz system clock lands once anything is real. Three of the seven blocks meet the 5 ns target
they were run at and four do not; each row's "closes at" is the reciprocal of its routed critical
path, which is the period that block needs, not a target it was given.

**What these numbers are.** Post-route static timing with global-route RC estimates — this
OpenROAD build has no OpenRCX, so the parasitics are estimated, not extracted, and nothing here is
signoff. Power is vectorless OpenSTA with default activity: the clock tree is real, the switching
is assumed. There is no power distribution network and no tap cells, so the DEFs are signal
routing results and not tapeout candidates. The memory blocks are absent: no macro LEF, no LIB, no
compiler. `systolic_array` synthesises to 43,351 cells, reports 265 congested global-route GCells
and is killed by the out of memory killer before detailed routing, so the mesh has no routed
number at all and its 128.1 MHz stays an estimate.

**The netlists are still the RTL.** `physical/gate_equiv.py` puts the behavioural sky130 models
of the standard cells and the RTL in one simulation, drives both with the same random stimulus and
compares every output on every edge: 8 of 8 routed netlists, 8,000 cycles, zero mismatches,
the boundary-law probe included. Place and route changed where the logic sits, not what it
computes.

---

## Accuracy

The network has two conv layers of eight 3 by 3 kernels and a 128 to 10 classifier, trained on
the official 3,823 digit training split and tested on the official 1,797 digit test split,
written by people it never saw.

| metric | value |
| --- | --- |
| float32 accuracy | 96.72 % |
| INT8 accuracy, full split | **97.33 %** |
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
split gives 97.33 %, and five fold cross validation inside one writer pool reports 98.0 % for
the same reason. 97.33 % is the figure for handwriting by someone the network has never met.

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

There is no signoff timing tool, no place and route, no memory compiler and no extractor on the
machine this was built on. Rather than scale an estimate and call it silicon, the gap is written
down, and every number that does exist carries the tier that produced it:

| number | tier | what it is |
| --- | --- | --- |
| 0.530 mm² | synth | standard cell area from a sky130 liberty; logic and flops, not a die |
| 122.8 / 128.1 / 305.8 MHz | sta | one mapping of the same source; the second mapping gives 109.5 / 121.7 / 262.6 |
| macro geometry | synth | 16 banks, 64 bits wide, 32 lines deep; bits counted, area not known |
| 3,406 cycles, 98.75 % | rtl_sim | the claim with no asterisk: a simulation compared to the integer reference |

| not measured | would need |
| --- | --- |
| post-route clock and critical path | OpenROAD or OpenSTA on a placed and routed design |
| dynamic and static power | a timed netlist with switching activity, or silicon |
| macro area, access time, power | a memory compiler for 16 banks of 64 bits by 32 lines |
| DRC and LVS | KLayout or magic, and netgen, on a layout that does not exist |
| clock tree, IR drop, packaging, yield | a full physical design flow |

No die area is claimed anywhere. Mapped logic area is what exists, and calling it chip area is the
exact error this milestone exists to prevent.

---

## Scope: what each figure does and does not cover

Kept in one place, deliberately, so a reader can check any number against its basis.

- **Frequency, slack and critical path** come from two different places and are labelled
  separately. The pre-layout figures are a static timing pass over mapped logic with ideal clock
  and zero wire delay; the post-route figures in the place and route section come from the same
  kind of pass over a routed design with an estimated global-route RC and a real clock tree. Both
  are static timing, neither is signoff, and no number in this repository has ever been extracted
  from silicon.
- **Area** is the sum of mapped standard cell areas with no placement, no routing and no IO. It
  is a lower bound on the real thing.
- **SRAM macro area, access time and power** are not measured: there is no memory compiler on
  the machine this was built on, and no macro LEF or LIB either, which is why the memory blocks
  have no placeholders in the routed table. Buffer storage is counted in bits; what a foundry
  macro would cost in area and access time is still open.
- **Power** is not measured anywhere. The energy numbers in the mapping engine are modelled
  from published 45 nm switching figures, and they are labelled analytical for that reason.
- **Gate level** cycle counts do not exist; every cycle count here is register-transfer level.
- **Starvation levers.** Two ways to remove the 206 cold start cycles are priced (158 and 106
  cycles respectively) and neither is built. The 3,406 figure is with both unbuilt.
- **Bigger arrays.** The RTL weight buffer holds one layer of at most 1024 bytes, so a layer can
  be at most 128 taps deep on 8 lanes. The shipped network fits; ResNet18 and MobileNetV2 do
  not, and their numbers are model only. A 16 by 16 array is 1.5× faster on the digit network
  and 57.5 % of those cycles belong to layers whose weights cannot be streamed by that buffer —
  bigger arrays do not help a network that cannot be fed.
