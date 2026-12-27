# Phase status

What each phase asked for, what exists, and — as importantly — what does not.

| phase | objective | priority | status | evidence |
|---|---|---|---|---|
| 7 | memory and compute integrated, measured | — | **done** | `PHASE7.md`, `reports/phase7_rtl.json` |
| 7.1 | reproducibility and commit hygiene | immediate | **done** | `reports/reproducibility.json` |
| 8 | SRAM compatible implementation | very high | **done for the streaming buffers; not for the activation store** | `PHASE8_SRAM.md`, `reports/phase8_rtl.json` |
| 9 | timing closure | very high | **done, with a stated limit: no OpenSTA, so this is this project's own Liberty pass, not signoff** | `PHASE9_TIMING.md`, `reports/phase9_timing.json` |
| 10 | reduce DMA starvation | high | **located and priced; not implemented** | `PHASE10_STARVATION.md`, `reports/phase10_starvation.json` |
| 11 | joint PPA aware optimisation | high | **done** | `PHASE11_PPA.md`, `reports/phase11_ppa.json` |
| — | website sync for phases 7 to 11 | immediate | **done, and verified in production** | `SITE.md`, `silicon.html`, `tools/check_site.py` |
| 12 | pipeline the systolic mesh | very high | **done: 1.26x on the mesh, no end to end gain because the buffer is the binding block; left off by default** | `PHASE12_PIPELINE.md`, `reports/phase12_pipeline.json` |
| 13 | DMA starvation, lever B (two lines per cycle) | high | **scoped: the weight stream can widen now, the activation stream is blocked on `act_mem`'s read width, so 14 comes first** | `PHASE10_STARVATION.md`, phase 13 scoping |
| 14 | SRAM compatible activation store | high | **next: it is now the precondition for 13, not just a port count problem** | `PHASE8_SRAM.md` says why it is not done |
| 15 | physical PPA validation | very high | **planned** | `PHASE11_PPA.md` says what is missing |

## Phase 7.1 — reproducibility and commits

`hardware/reproducibility.py` re-runs instead of asserting: every commit is authored and
committed by the repository owner; no agent identity anywhere in the history; the working
tree is clean; a **fresh clone of the committed tree passes the whole test suite**; the same
simulation run twice produces identical counters; and the headline numbers in the reports are
compared against the published table, so a silently changed result fails a check rather than
reaching a reader.

## Phase 8 — SRAM compatibility

The streaming buffers are now memory: `sram_1r1w.v` is a single port macro with registered
data and a byte write mask, `bank_buf_sram.v` builds the buffer from 32 of them with no
storage flops, and `bank_buf_any.v` lets the network choose. Proven equivalent lane by lane
(`tb_sram_equiv.v`, 235 lane reads, 0 errors) and cycle by cycle in the network (3,406
cycles, bit exact, every counter identical over 400 images).

Measured: buffer logic **1.586 mm² → 0.098 mm²**, storage moved from 17,098 flops into 32
macro instances.

Still not SRAM compatible: `act_mem.v`, the activation store, keeps eight write ports and
eight read ports. The plan and its cost are in `PHASE8_SRAM.md`; it was not done because it
changes the requantiser's write schedule that every measured cycle count depends on.

## Phase 9 — timing

There is no OpenSTA here and Yosys's `sta` takes no liberty argument, so this phase builds
`hardware/sta.py`: a Liberty driven arrival time pass with setup and hold checks, validated
four ways (table reproduction, monotonicity in load and slew, exact slack scaling with clock
period, a hand-computed ten inverter chain).

Results: mesh 128.1 MHz, macro buffer 122.8 MHz, prefetcher 305.8 MHz. One closure
iteration was needed — the buffer's priority-chain arbitration was the worst path at 84 MHz
and is now a pairwise prefix tree at 122.8 MHz, with the equivalence bench still green.

**This is not signoff.** Ideal clock, zero wire delay, one corner. Every frequency is an
optimistic upper bound and the document says so.

## Phase 10 — starvation

Measured, not assumed: **all 206 starvation cycles are two tiles** — conv2's first tile, 75
cycles, and dense's first tile, 131 cycles. Every other tile is fully hidden. In both cases
the wait is exactly the time to move the opening window at one line a cycle.

Two levers are priced from that measurement and **neither is implemented**:

| lever | starvation after | batch | gain | cost |
|---|---|---|---|---|
| A: release the weight stream of a layer opening tile early | 158 | 3,358 | 1.4 % | one more weight buffer copy, 8,192 bits |
| B: fill two lines a cycle per stream | 106 | 3,306 | 2.9 % | a 128-bit store read port, touches four modules |
| A and B | 82 | 3,282 | 3.6 % | both |

The ceiling for the whole phase is 6.0 %. Nothing in any report reflects these numbers as
achieved.

## Phase 11 — joint PPA

One configuration is Pareto optimal on cycles against area: **ping pong with resident
weights, built from macros** — 3,406 cycles, 0.530 mm² of logic, 24,576 bits of buffer
storage, 3.47 µs an image at the measured 122.8 MHz. The register-file row is faster and
cannot be built; the 8-bank row is identical and wrong. Power is not in the table because
nothing about it is measured.

## The next four things, in order

1. **Pipeline the mesh.** Its accumulate chain sets the clock at 128 MHz. One register
   halfway through the rows costs 54 cycles of latency and buys something like 1.8× clock,
   which is worth far more than any remaining memory work.
2. **Lever B for starvation**, 2.9 %, plus it halves every fill in every configuration.
3. **Make `act_mem` SRAM compatible**, so the whole memory system is memory.
4. **A memory compiler**, so the 24,576 bits have an area, an access time and a power number
   instead of a placeholder.
