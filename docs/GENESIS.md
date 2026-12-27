# Genesis: generated hardware, measured

Tessera so far is a hand written machine that is measured honestly. Genesis asks the next
question: can the RTL itself be *described*, mutated, regenerated and re-measured, with the
same honesty — so that an architecture search produces real hardware instead of a
prediction about hardware?

The short answer, as of Generation 1: the loop is real and it works, the baseline
regenerates exactly, and **the first generation of structural mutations did not beat it.**
That null result is published below, not buried.

Command: `make genesis` (~110 s). Reports: `reports/genesis/generation1.json`, one signed
record per candidate in `reports/genesis/candidates/<digest>.json`.

---

## What is generated, exactly

A candidate is a description, not a string of Verilog:

- `rows`, `cols`, `dataflow`
- per element: operand width, accumulator width, and structure — `fwd` (register and
  forward both operands, the original element) or `bcast_b` (the weight hop moves from the
  element into per-row delay registers in the array)
- delay lines at the array edge: `shift` (register chains) or `fifo` (circular buffers)
- accumulator organisation and readout: `direct` or `registered` (an output register, with
  `out_valid` one cycle later)
- schedule, with a declared latency rule rather than a borrowed constant

The description has a closed vocabulary. A structure with no emitter is refused before a
file exists, and its id is the hash of its structure, so a report names exactly one
machine.

Every candidate keeps Generation 0's port list, and the emitter ships a shim under the
original module name. That means **the unmodified `tb_systolic_array.v` decides every
candidate** — the same self-checking bench that the hand written mesh passes: it computes
the golden matrix from the stimulus it drives and compares all 3,200 accumulators over 200
tiles. A design that only its own author's bench can pass has proven nothing.

## Generation 1, measured

sky130_fd_sc_hd, tt corner, 5 ns target, filtered liberty, lpflow cells forbidden — the
same mapping conditions as the place and route work. Simulated at 4×4 by the repository's
bench; mapped at 8×8.

| candidate | structure | bench | cells | latency at 8×8 |
|---|---|---|---|---|
| `gen0_mesh8x8` | the transcribed baseline | pass, 200 tiles, 12,800 MACs, 0 mismatches | **42,192** | 22 |
| `g1_bcastb_…` | weight hop moved into the array | pass | 42,426 | 22 |
| `g1_outreg_…` | output register after the accumulators | pass | 44,478 | 23 |
| `g1_bcastb_outreg_…` | both together | pass | 44,461 | 23 |
| `g1_fifo_…` | circular-buffer delay lines | **fail**, 2,730 mismatches | not mapped | — |
| *control* | the hand written RTL, same mapper | — | *42,320* | 22 |

Read it in this order:

1. **The generator reproduces the machine.** Generated Gen 0 passes the hand written bench
   and costs 42,192 cells against 42,320 for the original through the same mapper: 0.3 %
   apart, which is a mapping accident and not a different machine.
2. **Nothing won.** Every behaviour-preserving rewrite cost more cells at identical
   latency, so the Pareto front is the baseline alone.
3. **The gate holds.** The failing candidate is recorded with its mismatch count and never
   received a cell count: correctness gates the expensive stage.
4. **A generator bug is on record.** The circular-buffer delay-line emitter fails the
   bench, and is listed as deferred with that reason so it cannot quietly rejoin a
   population later.

## Why this is not another predictor

There is no surrogate, no latency model, no GNN, no Bayesian wrapper over the existing
cost model. Latency comes from a simulation of the generated RTL; cells and area come from
mapping it onto the standard cell library; each carries its tier and its tool. If a number
was not produced by a tool on this machine, it is not in the report.

That constraint is what makes the negative result worth publishing: the three rewrites
were not *thought* to be worse, they were *mapped* and were worse.

## Where the science goes next

The next generation changes the schedule, which is the only way the cycle axis can move:

- a per-candidate generated bench with the golden model inside it, so a design with a
  different feed schedule and latency contract is still verifiable;
- **one multiplier serving two columns on alternate cycles** — half the multiplier area,
  twice the tap stream, and the report says which side wins;
- **hierarchical accumulation** — 2×2 clusters with local partial-sum buses and a final
  adder per cluster;
- the phase 12 pipeline expressed as a structure rather than a parameter.

Then novelty search over an architecture descriptor (so the search stops rediscovering
one mesh), a runtime-morphable prototype whose mode-switching cost is *subtracted* before
any speedup is claimed, and model/hardware co-evolution where the exchange is a measured
constraint rather than a hint.

The claim being worked towards, and the one being refused:

> sought: an AI-driven, correctness-constrained evolution system that produced hardware
> not described in advance, proved it correct, measured its real cost, and found a design
> better than the hand written baseline under constraints fixed before the search.

> refused: a model predicted a better accelerator configuration.

Full decision record, including the literature positioning and the milestone table, lives
with the research notes (`internal/GENESIS_PLAN.md`); the reproducible parts are here,
in `make genesis`, and in the test suite.
