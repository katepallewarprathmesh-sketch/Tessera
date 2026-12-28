# Master plan: from a research repository to a product worth a billion

This is the commercial plan for Genesis, written by someone who has to defend the numbers.
It contains no market forecast dressed as fact. It contains the product decision, the
buyer, the wedge, the moat, the unit economics measured on this machine, the phases with
gates that can fail, and the honest arithmetic between where this is today and where a
billion dollars comes from.

---

## 1. The product decision

**What it is, in one sentence:**

> Genesis is the evidence layer for neural accelerator design: you state a workload and
> constraints, it generates candidate datapaths as real RTL, proves each one correct
> against a reference, maps and routes the survivors, and hands back a ranked set where
> every number is re-derivable from a signed bundle — or the bundle fails.

**What it is not:**

- not a chip company
- not a synthesis tool (it uses one, and names it)
- not a latency predictor, a cost model, or a "design copilot"
- not a general-purpose RTL generator: the search space is typed, closed, and each
  structure must have an emitter and a bench

**Why this is the version worth building.** Every accelerator team already has a design
space explorer. What they do not have is a way for the number that comes out of it to
survive contact with a review: which tool, which corner, which library, which run, and can
anyone else reproduce it. Genesis's first product is not "a better design" — it is **a
claim you can sign**. That is a smaller promise, a faster sale, and it makes the second
product (the search) credible later.

## 2. The buyer, and what they are actually buying

| buyer | their pain | what they buy from us |
|---|---|---|
| NPU/edge-AI startup, 20–200 people | the accelerator is fixed early; every model change is a re-implementation argue | per-workload datapath variants, generated, with proof each is equivalent to the reference |
| accelerator team inside a larger silicon company | DSE numbers cannot be reproduced by the reviewer, so design reviews stall | the ledger: bundles that re-derive themselves, run in CI |
| IP licensing and design services | every customer wants a variant; each variant is a hand edit | a variant factory: description in, verified RTL and PPA out |
| research and academic funding bodies | published speedups are not reproducible | signed evidence trees for a paper's artifact review |

The common thread: **nobody pays for search. They pay for defensible certainty.**

## 3. Why now

1. **The tools to do this are finally free and good enough.** An open PDK, an open placer
   and router, an open mapper and simulator. Two years ago this pipeline needed a
   seven-figure licence; the whole thing runs on this 2 GB box today.
2. **Specialisation is the market's direction.** General accelerators are the incumbent
   (the TPU-class argument); the money is moving to per-workload datapaths, and each one
   is a design project nobody has time for.
3. **AI-generated RTL has poisoned the trust well.** Teams are being sold generated
   hardware that has never been equivalence-checked. The counter-position — "we generate,
   and we prove, and here is the proof" — is worth more now than it was two years ago.

## 4. The moat, ranked by how long it lasts

1. **The gate** (months to copy, then years to match): a candidate cannot enter a
   population without elaborating and passing a bench it did not write. This is culture
   plus code, and the code is the easy half.
2. **The ledger** (a year): bundles that re-derive their own claims, tied to tool versions,
   library hashes and the bench hash, with a re-run mode for third parties. The format and
   the habits become the procurement requirement.
3. **The benchmark truth table** (compounding): every candidate ever measured, kept,
   including failures, on a fixed corner and library. This is the asset a competitor cannot
   buy — it is the only map of this search space with real numbers under it.
4. **The negative results** (compounding, invisible): we know which structural ideas do
   not pay, because we built them and measured them. That is why our search converges
   faster than a new entrant's.

## 5. Unit economics, measured, not modelled

From this repository's own runs on a two-core, 2 GB machine:

| step | cost | note |
| --- | --- | --- |
| elaborate + bench one candidate | 0.4 s | the repository's self-checking bench, 200 tiles |
| map one 8×8 candidate to the library | 10–25 s | 42k cells, 5 ns target |
| route one 4k-cell block | 2–4 min | the existing place and route flow |
| one Generation-1 sweep (5 candidates, 1 control) | 110 s | `make genesis` |

So a thousand evaluated candidates is roughly 3–7 CPU-hours: **cents**. Compute is not the
constraint and never will be the price. What costs money is (a) the reference model per
workload, (b) the benches, (c) the person who decides which candidates are worth routing.
Price therefore tracks *decisions supported*, not CPU:

- **Genesis Verify** — hosted ledger + CI: **$1.5k/seat/year**, minimum 5 seats.
- **Genesis Search** — fleet evaluation of your descriptions, per workload: **$120k/year**
  for a single-workload programme, **$400k+/year** for multi-workload with physical sign-off.
- **Design-partner engagement** — 12 weeks, one workload, one target, physical result:
  **$250k–$600k**.

Margins are software-like (compute is a rounding error); the cost line is engineering
time, which is why the gate and the ledger matter: they are what let a small team serve
many customers without hand-holding every result.

## 6. The path to a billion, stated as arithmetic

A $1B valuation at 10–12× ARR needs **$85–100M ARR**. There is no shortcut to that in this
market; it is a five-to-seven-year build. The checkpoints:

| year | ARR | what must be true |
| --- | --- | --- |
| 1 | $1.2M | 6 design partners × $200k, one workload each, results verified by the customer's own review |
| 2 | $6M | 30 customers; verify-in-CI is the default for at least one large org; first repeat purchase |
| 3 | $20M | multi-workload programmes; physical sign-off delivered on customer silicon targets; a partner cites a tape-out decision made with a Genesis bundle |
| 5 | $100M | the ledger format is what design reviews quote; search is bought as a subscription, not a project |

Everything above the first line is a plan, not a measurement. The only honest statement
about it: **if the technical gates in §7 do not pass, the ARR line never starts.**

## 7. Phases with gates that can fail

**P0 — evidence-grade lab. DONE.** Generated Gen 0 reproduces the hand written baseline:
passes the unmodified bench with 0 mismatches, and costs 42,192 cells against the hand
written 42,320 through the same mapper. Ledger implemented: a bundle re-derives its claims
from the artifacts and fails when a claim or a log is edited (both asserted in the test
suite). Command: `make genesis-verify`.

**P1 — the cycle axis. GATE G1 FIRED AT GENERATION 3.**
Schedule-changing and structure-changing mutations, each with its own latency contract and
a latency that is *counted* in simulation rather than declared. **Gate G1:** any candidate
with *both* fewer cells and lower latency at equal correctness, on the same corner.

Where it stands after two generations:

| generation | candidates | outcome |
|---|---|---|
| 1 | 5 + a hand-written control | null: every behaviour-preserving rewrite cost more cells at the same latency |
| 2 | 20 (broadcast A, broadcast B, registered product, cut delay chains, and every composition) | **still null as an improvement**: the best is 42,184 cells against the baseline's 42,192 — 8 cells, 0.02 %, at identical latency |
| 3 | 5 (one multiplier per pair of elements, and the readout register on top of it) | **the criterion fires, the front gains a trade**: `g3_share2_gen0_mesh8x8` `057e22888134` is 37,012 cells (−12.3 %) at 46 cycles (2.09×) and 331,418 µm² (+1.4 %). 32 multipliers become 16; the three structures sharing forces — elastic input buffer, per-element accumulation window, phase mux — are emitted and mapped, not assumed away |

### Gate G1: fired, and what it decided

G1 asked for one candidate with **both** fewer cells and lower latency, against a
hand-written baseline, decided by an unmodified bench, on three generations. Three
generations and thirty-two candidates produced none. The sharing rewrite is the clearest
evidence that the answer is structural rather than a matter of search effort: it is the only
move in the typed space that changes the count by thousands, and what it buys (12.3 % of the
standard cells) it pays for with 2.09× the latency and 1.4 % more area. The multipliers were
never most of the array; the operand registers, the accumulators and the wires are.

So the search stops being the product, as the criterion says. What is sold from here:

* **the evidence layer** — a candidate, its emitted RTL, its bench log, its mapped netlist,
  and a signature that fails when any of them moves. It decided this in three generations
  instead of three tape-outs, and it did it with two real defects found on the way (below).
* **the front** — measured trades a customer can choose from. A machine 12.3 % smaller at
  2.09× the latency is the wrong machine for a latency-bound accelerator and the right one
  where multipliers and standard cells are the scarce resource.
* **the audit** — the same flow aimed at somebody else's design, which is item 6 below.

Two defects were found and fixed in the evidence layer while G1 was being decided, both of
which would have made a signed bundle say something false:

1. **`verify` hashed leftovers.** It compared a bundle against whatever sat in `build/`
   rather than re-deriving the RTL from the description in the bundle, so nine bundles
   verified against files the current emitter no longer produces. Verification now re-derives
   the RTL and the description and compares those, and hashes tool output only where it sits.
   All thirty-two bundles were re-signed from freshly re-derived artifacts and now verify.
2. **Two ids predated the omission rule.** `6c73b908da5c` and `b4fab49f7c05` were ids of
   machines that now hash as `d85a6738d250` and `eaac1fa3c8a7`; their records could not be
   reproduced from their own contents. They were retired, and the machines live on under the
   current ids with fuller evidence.

The eight-cell result is a tie and is reported as a tie. What generation 2 did establish is
where the area actually is and is not: hoisting one operand hop out of the element *costs*
180 cells, hoisting both saves 8, registering the product costs 1,367 and a cycle, and
cutting the delay chains to the depth each lane is read at costs 1,089 because the mapper had
already deleted the storage nobody read. Every one of those is a fact about this interface at
this corner, and none of them is a win.

**Kill criterion:** three generations and no such candidate ⇒ stop selling "better
architecture" and sell the audit and variant-factory only. Generation 3 is the last one
before that fires, so it is spent on the only structure that could plausibly move both axes:
`mult_share2` — one multiplier serving two columns on alternate cycles. It halves the
largest structure in the array, and the reason it is not already measured is that the
Generation 0 bench presents one tap per cycle, so a half-rate fabric needs an elastic input
buffer whose own cost has to be counted in the same number, not assumed away.

**P2 — third-party reproducible.** One command that a customer runs on their own machine
and gets bit-identical numbers, plus a hosted ledger that verifies on push. **Gate G2:** a
customer's CI rejects a build because their RTL edit stopped being equivalent to their
reference — i.e. the gate fires outside our building.

**P3 — morphable fabric with counted switching cost.** The mode-switching design in
`internal/GENESIS_PLAN.md` §8. **Gate G3:** end-to-end per-layer mode selection beats the
fixed mesh *after* subtracting switching cycles and energy, on the 400-image workload.

**P4 — physical sign-off.** Placed, routed and timing-closed results on a sub-array that
fits a modest machine (the 43k-cell mesh does not fit this one; that is published), then
correlation against a partner's own flow. **Gate G4:** our mapped ranking predicts their
routed ranking on at least three of four candidates. If it does not, we do not sell
physical claims.

**P5 — model co-evolution.** Only after P1–P4: a model-side population with its own
integer reference, exchanging measured constraints. **Gate G5:** a co-evolved
model/hardware pair that hits the baseline's accuracy within tolerance at measurably lower
energy per inference, verified end to end.

## 8. What we deliberately refuse to do

1. **No predictive model anywhere in the critical path.** It is tempting (1000× faster)
   and it would destroy the one thing being sold.
2. **No claims about silicon we have not implemented.** Mapped logic is mapped logic.
3. **No hiding failures.** Failed candidates stay in the catalogue with their ids; the
   first published generation is a null result and stays published.
4. **No unbounded generation.** The space is typed. A structure without an emitter is
   refused, not attempted.
5. **No "AI invented a chip" narrative.** The product is the evidence, the variants, and
   the time saved on re-implementation.

## 9. Risks, honestly

| risk | severity | mitigation |
| --- | --- | --- |
| the cycle axis finds nothing (G1 fails) | high | the kill criterion is written above; fall back to audit + variant factory, which is still a sellable product |
| open-source equivalents (Chipyard, Timeloop, SCALE-Sim) are free | high | they search models; we hand over signed evidence. Different product, same buyer — and we integrate rather than compete |
| a 2 % area win does not move a tape-out decision | high | sell variants and audit, where the value is weeks of engineering, not percent |
| physical correlation is weaker than the map | medium | G4 exists to find that out before we sell it; publish either way |
| the ledger is dismissed as bureaucracy | medium | the tamper demo (edit one claim, verification fails) is the pitch, not a feature list |
| one-person bus factor | medium | everything reproducible by `make`; the ledger exists precisely so the claims outlive their author |

## 10. Next fourteen days, concretely

1. ~~`genesis/emit_bench.py`~~ — **done**, `genesis/emit_bench.py` plus
   `make genesis-contracts` and `reports/genesis/contracts.json`. A bench per port contract,
   emitted from the description, with the golden model inside, parameterised over the array
   size at elaboration and `klen` at run time, in SystemVerilog (benches are not mapped, so
   the mapper is not the constraint there). A contract with no bench is refused before any
   RTL exists: `Fabric.port` is validated against `PORT_CONTRACTS` and the emitter has to
   agree with the schema, asserted in the suite.

   Two things it found on its first run, both of which the fixed bench structurally could not
   say: the 22-cycle claim for the 8 by 8 mesh is now **counted on an 8 by 8 array** at every
   `klen` from 2 to 16 with 0 data mismatches, and the half-rate array from generation 3 has
   an **operating range of `klen <= 2N - 2`** — its elastic buffer is N deep while the port
   delivers taps twice as fast as the fabric consumes them, so it is correct to 14 taps at
   8 by 8 and wrong at 15 and 16, with the cycle count right in every configuration. Both
   are published (page, `docs/VERIFY.md`, `contracts.json`), not filed.
1b. ~~**Generation 4: a half-rate input contract**~~ — **done**, `experiments/genesis_g4.py`
   and `reports/genesis/generation4.json`. The driver holds each tap for two cycles, the
   elastic buffer and its `klen <= 2N - 2` limit leave the hardware, and the candidate is
   decided by the bench generated for its own contract:

   `g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8 af8c2f2b6df4` — **33,965 cells (-19.5 %),
   291,675 um2 (-10.8 %), 46 cycles**, pass on the generated bench with the latency counted.
   At the same latency as generation 3 it is 3,047 cells and 39,743 um2 smaller, and it is
   the first generated candidate in the catalogue that is smaller in both cells and mapped
   area than the hand-written baseline. Gate G1 stays fired: it is not faster.

1c. ~~**Generation 5: a streaming output contract**~~ — **done**, `experiments/genesis_g5.py`
   and `reports/genesis/generation5.json`. One start pulse, then taps that never stop: every
   element accumulates on every step over its own window and captures its finished sum into a
   result register at its own boundary, so the drain phase leaves the schedule and a tile costs
   the tap period:

   `g5_stream_g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8 316f535afc90` at `klen_build` 16 —
   **41,198 cells, 32 cycles per 16 taps = 2.00 cycles/tap**, pass on the generated bench with
   the interval counted and equal to the declared period. Against generation 4 (5.75
   cycles/tap) that is **2.88× the throughput for 7,233 more cells and 70,327 um2 more area**;
   against the baseline (2.75 cycles/tap) it is **1.38× the throughput at 994 fewer cells** and
   35,092 um2 more area. The first candidate in the catalogue that is both smaller in cells and
   faster than the design it came from, and not smaller in area — both halves published.

   Two rules it had to add: the tile length is a build-time parameter (`Fabric.klen_build`),
   because a wrapped counter against a runtime divisor is a divider in every element's control
   path; and `klen_build >= 2N` is enforced, because one output pulse per period needs the
   2N - 2 step skew spread plus a step of slack before it can carry a consistent tile — at
   `klen_build = 15` on an 8 by 8 fabric every tile arrived on time and was wrong.

1d. ~~**Generation 6: the contract where the port is not the bottleneck**~~ — **done**,
   `experiments/genesis_g6.py` and `reports/genesis/generation6.json`. Generation 5 left one
   number worth reading twice: a streaming tile costs *the port and nothing else*. On the half
   rate fabric that is two cycles per tap, so no queue, no deeper buffer and no cleverer
   readout can go faster — the published plan for this generation was an output queue, and the
   measurement says it would have bought latency and no throughput. So the same contract was
   built on the fabric that consumes a tap every cycle:

   `g5_stream_gen0_mesh8x8 ac544bb1d606` at `klen_build` 16 — **51,816 cells, 16 cycles per 16
   taps = 1.00 cycles/tap**, pass on the generated bench with the interval counted and equal to
   the declared period. That is **2.00× generation 5's throughput and 2.75× the baseline's** for
   **+9,624 cells** against the baseline. It is the fastest candidate in the catalogue and it is
   not the smallest: the front now has both ends published, and this is the fast one.

   What it needed in the emitter: the full rate element already has a seed input (`clear` loads
   the product instead of adding it), so streaming on that fabric is array control only — every
   element accumulates every cycle, its window starts at its own skew `i+j`, and the array
   captures each element's finished sum on the edge that seeds the next window. The half rate
   array needed a pair module for this; the full rate one needed no new element at all.

1e. ~~**Generation 7: the readout that stops paying for the capture array**~~ — **done**,
   `experiments/genesis_g7.py` and `reports/genesis/generation7.json`. Generation 6 bought its
   throughput with registers: every element held an accumulator and a capture register, because
   the whole tile had to be standing on the output bus at one cycle. It does not have to be.
   Which element is finished on a given step is a property of the schedule, not of the data:
   element (i, j) closes its window on step i+j, so the bus can read the accumulator on that
   step and walk the array one anti-diagonal per cycle. 2N-1 steps fit inside the period the
   contract already requires, so the contract does not move.

   `g7_burst_g5_stream_gen0_mesh8x8 f965ce4f8320` at `klen_build` 16 — **45,293 cells, 16
   cycles per 16 taps = 1.00 cycles/tap**, pass on the generated bench with the interval counted
   and equal to the declared period, 8 tiles, 0 mismatches. Against generation 6 at the same
   tile length that is **the same interval, 6,523 fewer cells and 64,208 um2 less area**, for
   **2,048 deleted capture registers**. Against the baseline it is **2.75x the throughput and
   3,101 cells more**, which is the tightest that gap has been. The ladder was measured at
   `klen_build` 16, 24 and 32: 45,293, 45,185 and 45,085 cells, all passing at their own
   periods, because a burst that does not fit inside its own tile is a bug that a single tile
   length would hide.

   What it needed in the emitter: a comparator per element against the wrapped tile counter,
   a 32 bit AND into the bus instead of a register read, and a widened `out_valid` that marks a
   2N-1 cycle burst instead of a single pulse. The first period is still suppressed: it is the
   fill, and it carries no whole tile.

1f. ~~**Generation 8: the port, widened**~~ — **done**, `experiments/genesis_g8.py` and
   `reports/genesis/generation8.json`. Generation 7 sits exactly on the port's own rate: one
   tap a cycle is what the reference contract hands over, so no schedule and no readout can go
   faster than the wire feeding it. The only lever left on the fast end is to hand over more
   than one tap at a time. Two taps arrive each cycle, so every element forms two products and
   adds the pair into the accumulator its window already had: the window is still klen taps,
   and it is klen/2 cycles long. The tile, its period in steps, the burst readout and every
   refusal are unchanged.

   `g8_wide_g7_burst_g5_stream_gen0_mesh8x8 d82a0cd85242` at `klen_build` 32 — **78,371
   cells, 16 cycles per 32 taps = 0.50 cycles/tap**, pass on the generated bench with the
   interval counted and equal to the declared period, 8 tiles, 0 mismatches. That is **2.00x
   generation 7's throughput for 1.73x its cells**: 33,078 more cells for twice the taps, or
   **0.87 cells per cell of throughput**, where two of generation 7 side by side would be
   exactly 2.00 and would move the front nowhere. Against the baseline it is **5.50x the
   throughput for 1.86x the cells**. At the same tap count the interval halves, 32 cycles to
   16, and the ladder was measured at `klen_build` 32, 48 and 64: 78,371, 78,544 and 78,424
   cells, all passing at their own periods.

1g. ~~**Generation 9: the storage that was not there to reclaim**~~ — **done**,
   `experiments/genesis_g9.py` and `reports/genesis/generation9.json`. Generation 8 left one
   hope published: the wide port buys throughput with arithmetic and leaves the buffers alone,
   so if generation 2's cut skew chains composed with the streaming contracts, the fast end
   would get cheaper without getting slower. The composition is built on both streaming
   fabrics and at two tile lengths each, and the answer is that the storage is already gone. A
   lane reads one stage of its chain, the other N-1 stages have no reader, and the mapper
   deleted them before the cut ladder was written. The four candidates change the cell count by
   **53 fewer to 620 more**, with the interval untouched, and the worst of them is the wide
   fabric at `klen_build` 32: 78,991 cells against its parent's 78,371.

   The reason to have expected it is on the same report: the same rewrite cost **1,089 cells
   more** on the plain fabric in generation 2 (`e6ca9b45257c` against `d85a6738d250`), which is
   what a rewrite looks like when there is nothing left to delete. Both halves are published,
   the four measurements and the four-generation-old precedent.

   What the report puts in its place is where the cells actually are, from two measurements
   rather than a model: the wide front costs **33,286 more cells than the narrow one for 64
   more multiplier paths**, which is **520 cells per element**. Everything else in the array,
   the control, the accumulators, the readout and its comparators, is paid for once, which is
   exactly why the wide port's cost per unit of throughput is under one.

   **Generation 10, next:** size. Throughput and storage are both measured, so the remaining
   axis is how much array it takes to deliver a tap per half cycle. A smaller fabric with more
   taps a cycle holds the same MACs in fewer elements, which changes the skew depth, the
   control and the number of multiplier paths at once, and the measurement decides whether the
   front bends or whether 520 cells per element is simply the price of arithmetic. Item 1h is that
   measurement, and it answers both: 520 was the middle of a measured range, and the axis does not
   end where the arithmetic does, it ends at the output port.
1h. ~~**Generation 10: the size sweep, and the port that ends it**~~ — **done**,
   `experiments/genesis_g10.py` and `reports/genesis/generation10.json`. Nine generations moved the
   structure of an eight by eight array; not one of them asked whether eight is the right number of
   elements. The sweep holds the arithmetic still (`klen = M / N squared`, so every candidate holds
   `M` MACs per tile) and changes only how much array it is spread over. The axis is well posed
   because a streaming fabric's rate is exactly `N squared x taps per cycle` MACs a cycle and the
   cost is mapped, so `cells per unit of rate` compares sizes without a model.

   The sweep does not reach sixteen by sixteen, and where it stops is the result. A streaming
   fabric hands a tile out one anti-diagonal a cycle, so its readout bus is busy `2N - 1` of every
   `klen / taps` cycles; two of those fit and one does not. With `M = N squared x klen` that becomes
   a bound on the size itself, `M >= 2 N cubed` for the burst contract and `M >= 4 N cubed` for the
   wide one, and it is measured rather than asserted: the description layer was asked at five sizes
   and two contracts, `M / N cubed` came back 2.0 and 4.0 at every one of them, and sixteen illegal
   points are recorded with the validator's own refusal beside them. At the shipped network's
   **4,096 MACs per image** the cap is eight by eight. A sixteen by sixteen wide fabric is legal
   only at a tile of **16,384 MACs, four times the whole network's arithmetic for one image**.

   Inside the boundary the front is fourteen candidates and **thirteen mapped**: the sixteen by
   sixteen wide fabric passes its bench and then dies inside `abc` in the one gigabyte this machine
   has, so it is recorded as **not measured**, which is what it is.

   | array | contract | rate, MACs/cycle | cells | cells per element |
   | --- | --- | --- | --- | --- |
   | 2x2 | burst | 4 | 2,794 | 698.5 |
   | 4x4 | burst | 16 | 11,200 | 700.0 |
   | 8x8 | burst | 64 | 45,320 | 708.1 |
   | 16x16 | burst | 256 | 181,970 | 710.8 |
   | 2x2 | wide | 8 | 4,668 | 1,179.3 |
   | 4x4 | wide | 32 | 19,311 | 1,206.9 |
   | 8x8 | wide | 128 | 78,543 | 1,233.2 |
   | 16x16 | wide | 512 | not measured | not measured |

   Cost per element rises with the array: **+1.9 % from 2x2 to 16x16** on the burst contract and
   **+4.6 % from 2x2 to 8x8** on the wide one, because the skew chains, the control and the readout
   spread all grow with N while the elements grow as `N squared`. So the front bends **upward** as
   the array grows: a smaller fabric is a little cheaper per element and proportionally slower, and
   **no candidate reaches the wide point's rate for fewer cells**, which is the kill criterion and
   it is met. The size axis buys rate and pays for it in area efficiency; it never pays back.

   The same sweep re-derives generation 9's headline number at three sizes instead of one: the wide
   port's second operand path costs **481.5, 508.0 and 525.1 cells per element** at 2x2, 4x4 and
   8x8, so the 520 quoted from the single generation 8 pair was the middle of a measured range and
   the conclusion drawn from it stands.

   It also found a bug in its own instrument, which is worth more than a clean report. The burst
   bench capped its drain at a fixed 4,000 cycles, so it decided a 256 tap candidate correctly and
   reported a 1,024 tap one as **seven tiles of eight**. The cap is now derived from the candidate's
   own tile; the four affected candidates went from FAIL to PASS at the interval their description
   promised, and the fix is in `genesis/emit_bench.py` for every contract, not just the ones this
   generation built.
2. ~~`mult_share2` mutation~~ — **done**, `reports/genesis/generation3.json`, five
   candidates. It passes the unmodified bench with 0 mismatches at the counted 46 cycles and
   is 12.3 % smaller, 2.09× slower and 1.4 % larger in area. This was the last generation
   before the G1 kill criterion fired, and it fired.
3. ~~`experiments/genesis_g2.py`~~ — **done**, `reports/genesis/generation2.json`, twenty
   candidates, verdict computed from the records rather than typed by hand.
4. Route the smallest candidate that fits this box end to end, 0 violations, and put the
   routed clock in the same table as the mapped cells so the two tiers are visible side by side.
5. Three external workloads through the same flow (a keyword spotter, a small detector
   head, one transformer block), each with its own integer reference.
6. Sell the thing that already works: a signed evidence bundle for somebody else's
   accelerator variant. That does not wait on G1.

Deliverable of the fortnight: **either a candidate that beats the baseline on a measured
axis, or a documented generation proving the search space as currently typed cannot** —
the second of those is now delivered, with the numbers and the ids. The next fork is
explicit: the mesh cannot be beaten by rewrites that keep the port contract, so either the
port contract becomes negotiable (item 1, `emit_bench.py`, which is why it is first) or the
product is the evidence layer and the front of trades.

---

## 11. Novelty after generation 9: six threads, and which one goes first

The words *novelty, optimization, AI, chip, sparse, spike* run four different questions together:
what the field would call new, what the loop can be trusted to decide, what the workloads are, and
what the silicon actually is. Each gets a claim, a measurement that decides it, a price and a kill
criterion below. The rule does not change: a claim that no bench decided is not a claim.

### 11.1 What is already novel, and what is only engineering

Defensible in public, all measured here:

- **The evidence layer.** A bundle re-derives its own RTL from the description, hashes the bench
  that decided it, and fails when either moves. Provenance is typed (simulated, synthesised,
  timing-analysed, modelled) and cannot be silently mixed.
- **The legality gate.** A candidate that cannot be built is refused by the schema, before an
  emitter sees it. The 8-bank stale collision and the infeasible transformer mappings in 4 of 5
  seeds are the motivating evidence, and both are in the reports.
- **The published negatives.** Two rewrites measured and retired: multiplier sharing (12.3 % fewer
  cells, 2.09x slower) and cut skew chains (53 fewer to 620 more cells, four fabrics). A catalogue
  that keeps its failures is worth more than one that does not.
- **The frontier itself.** 2.75 cycles/tap at 42,192 cells to 0.50 cycles/tap at 78,371, every point
  decided by a generated bench, with the capture array deleted and the readout walked out of the
  accumulators one anti-diagonal at a time.

Not novel, and should not be sold as such: the int8 systolic mesh, the skew ladders, requantisation,
double buffering, hardware-in-the-loop NAS (`internal/TESSERA_X_PLAN.md` section 4 puts the field
against it), structured pruning, spiking networks. The contribution is provenance and legality, not
the loop and not the paradigm.

The consequence: novelty has to arrive as a *structural* claim this machine's evidence bar can make.
Two candidates exist, and the data says which goes first.

### 11.2 Sparse: the claim, and why it goes first

Measured already, in `reports/sparsity.json`: structured 2:4 pruning takes the shipped network from
98.75 % to 94.50 % and removes 49.8 % of the multiplies, and saves **zero cycles**, because the mesh
has no 2-of-4 muxing and no zero skip. The existing zero gate clock-gated 41,801 of 104,704
multiplies (39.9 %) and is not instantiated; it is a power mechanism and is credited with nothing.

The structural claim to test is not "sparsity makes it faster". It is:

> **2:4 is what makes multiplier sharing free in time.** Generation 3 built one multiplier per pair of
> columns and measured the trade: 12.3 % fewer cells, 2.09x slower, because a shared multiplier must
> serve both columns in two phases. Under 2:4 the two surviving weights of a group of four occupy
> those two phases exactly, so the sharing costs no cycles and the area win stays.

That is testable with machinery that already exists, and it turns a modelling claim
(`chip/opt/OPT.md` has "about a third of the baseline cycles" labelled unproven) into a measured one.

What it needs, in order:

1. Typed fields: `sparsity: none | 2of4`, a metadata width (2 bits per group of four), and the
   accumulator carry for a window that spans two groups.
2. An element that selects two of four weight slots on alternate phases, in front of the shared
   multiplier, with the select driven by the metadata rather than by a counter.
3. A bench with a sparse golden model: the same tile, the surviving weights supplied with their
   positions, zeros elsewhere, so a wrong select is a mismatch and not a slower pass.
4. The accuracy loop: accuracy-aware pruning plus straight-through fine tuning on the same 400 held
   out images the shipped model reports.

Gates, all three required:

- retrained accuracy **>= 97.0 %** on the same split (94.50 % unretrained is the starting number);
- cycles at equal accuracy **within 1.05x** of the dense streaming fabric, because the claim is area,
  not speed;
- cells **at least 15 % below** the dense wide fabric at the same tile length.

Price: two generations, gen 11 (datapath, metadata, bench) and gen 12 (accuracy loop and the full
network end to end), about three weeks. Kill: if the retrained accuracy sits under 97 %, or the
muxing eats the multiplier saving to within 5 % of dense cells, sparse is published as a model result
and stops there.

### 11.3 Spike: the bet not taken yet, and the three day probe that decides it

Attractive because it is the one direction where 0.50 cycles/tap is not the floor: work becomes
proportional to events rather than to positions.

It cannot go first. There is no accuracy evidence in this repository for a spiking network, no
integer reference for LIF dynamics, and the evidence bar here is bit-exactness against an independent
integer reference. A spike datapath built before that reference exists would be the first claim on
this project made without a bench, which is the one thing the project refuses.

So the first step was a probe, three days, answering one question with numbers. **It has now been
run**, on the product's own workload rather than on an invented one: `experiments/spike_probe.py`,
`reports/spike_probe.json`.

One correction first. An earlier note here proposed borrowing the block Gibbs sweep from
`docs/EXTERNAL_EXTROPIC.md` as the probe's workload. That was wrong. A gate about this machine has
to be measured on the work this machine does, and a sampling workload is somebody else's. The Gibbs
numbers are retained as calibration, in tier B below, and nothing more.

**What was measured, on the shipped network, over the same four hundred held out digits the hardware
page reports (98.75 %, bit exact against the integer reference).** The three operands the network
feeds a MAC array carry 43 % zeros: 48.9 % in the first convolution, 38.6 % in the second, 48.9 % in
the classifier. Skipping them would take an image from **4,096 multiplies to 2,328, a factor of
1.76**, which clears the 1.5x gate on arithmetic.

It does not clear it on bits, and bits decide it. A dense tap carries eight bits; an event has to
carry a coordinate as well, fourteen bits for a 36 position tile. At 57 % non zero the event stream
is **3,845 bits against 3,840, a wash**. The mask entropy floor, which no real encoder reaches, is
2,199 bits, or 1.75x. To clear 1.5x with a coordinate per event the operands would need **62 %
zeros**, and they have 43 %.

**Verdict: the direction is retired on this workload**, in the same shape as the storage and sharing
results, with the number recorded rather than the adjective. What would reopen it: a sparse contract
that funds a run length decoder rather than a coordinate per event, or a network whose activations
reach 62 % zeros at the same accuracy. Tier B, for calibration, shows what a workload built for
events looks like: the Gibbs sweeps of the neighbouring machine touch three to twenty four times
fewer field updates than a dense sweep, which is the kind of ratio an event datapath needs to be
worth the decoder.

The gate it was held to, stated once so the retirement is auditable: 1.5x on the work at equal
accuracy, measured on the product's workload, with the probe staying in the repository as the reason
either way. If a reopen condition is ever met, the event contract reuses what exists, because a spike
is a tap whose payload is a coordinate, the streaming tile machinery already delivers taps, and the
burst readout would not change.

### 11.4 Optimization: make the loop's claim as hard as the hardware's

The policy's numbers are already good: 43.5 % mean gain on held out workloads, within 7.8 % of full
joint search, about 1.3 ms against 12.5 s, and the validator is load bearing because the unguarded
policy emitted infeasible mappings on a held out transformer in 4 of 5 seeds. What has never been
published is the head to head that makes it a claim rather than a demonstration:

- Freeze a 48 candidate Genesis space (mutations x tile lengths x port contracts), and score only
  from signed bundles, so every evaluation is a measured circuit and not a cost model.
- Three budgets (16, 48, all), five seeds, four searchers: random, the existing GP with expected
  improvement, the analytical model, and the learned policy.
- Publish medians, feasibility violations and wall clock, including if the policy loses.

Gate: the policy beats GP-EI's median at budget 48 and never emits an infeasible candidate. If it
does not, the report says so and the product is the search, not the policy. Price: one week, no new
RTL, and it is the cheapest thread here and the easiest for a buyer to check.

First pass delivered, and it is a partial one: see 11.9. The learner exists, is bounded as asked,
and loses to GP-EI on the cheapest question and to nothing in particular on the cost per tap one.
The budgets here are 16, 48 and all; the replay that ran used twelve known designs and eight picks.
Re-running at 16 and 48, with the analytical model as a fourth searcher, is what closes the gate.

### 11.5 AI workloads: the arena, not another benchmark suite

The mapping results on ResNet18, MobileNetV2, a transformer block and attention are published, but
the accuracy claims are one workload: 400 digits at 98.75 %. The next step is three real ones through
the same flow, each with its own integer reference and its own held out split (a keyword spotter, a
small detector head, one transformer block), and for each of them the question only this project can
answer: **which candidate in the catalogue wins for this workload**, with the bundle to prove it.

That is what makes a front commercial: the variant space is per workload, and a customer buys the
variant, not the mesh. Price: two weeks, mostly reference models. Gate: every workload number
carries a tier and a bundle or it is not published.

### 11.6 Chip: the last tier is physical, and the pins

0.530 mm2 of mapped logic, 122.8 MHz from a static timing pass written for this project, seven blocks
routed with zero DRC. Missing: a routed die, macro characterisation, RCX, LVS. Two concrete moves:

- **Route the smallest Genesis candidate that fits the box end to end** and put the routed clock in
  the same table as the mapped cells. That is the difference between mapped and chip, and the sparse
  datapath does not ship until it survives it.
- **Pins.** The streaming readout puts N squared accumulators on the bus, 2,048 wires on an 8 by 8.
  A serialising contract (one diagonal every k cycles) trades cycles for pins, and it is measurable
  in the existing machinery as one more port contract. For a real part it is not optional: the port
  list decides the package.

### 11.7 The order, with kill criteria

| when | what | claim it would publish | kill criterion |
| --- | --- | --- | --- |
| done | gen 10, the size sweep | whether the front bends at constant MACs in less array | **answered and met**: no candidate reaches the wide point's rate for fewer cells, cost per element rises +1.9 % (burst, 2x2 to 16x16) and +4.6 % (wide, 2x2 to 8x8) with size, and the readout bus caps the array at `M >= 2 N cubed` (burst) or `4 N cubed` (wide), so the product's 4,096 MACs allow 8x8 |
| week 1 | the search head to head | policy against a GP at equal budget, scored from bundles | policy loses the median at 48 evaluations |
| weeks 2 to 3 | three workloads | per workload winners from the catalogue | a workload with no bundle does not count |
| weeks 2 to 4 | gen 11, sparse datapath | 2:4 as the thing that makes sharing free in time | muxing eats the multiplier saving |
| weeks 4 to 6 | gen 12, the accuracy loop | 2:4 at >= 97 % on the same 400 images | under 97 % after retraining |
| week 6 | route the sparse candidate | routed clock and cells for the sparse block | does not close timing |
| done | the spike probe | events against cycles at equal accuracy, model only | **retired**: 1.76x on multiplies but 1.00x on bits at a coordinate per event, and 62 % zeros would be needed to clear the gate |

### 11.10 The neighbour: thermodynamic sampling, and why it does not change the order

Extropic's thermodynamic sampling units are the closest thing to a competing architecture this plan
has to answer, so they were measured rather than admired: `docs/EXTERNAL_EXTROPIC.md` and
`reports/extropic_probe.json`. Their machine samples from energy-based models with p-bits and
chromatic Gibbs sampling; their headline is about 10,000x less energy per sample, and that figure is
a system-level projection on binarized Fashion-MNIST with a simulated cell array, not a measured
production result. The open-source simulator reproduces exact enumeration to 0.014 on a four spin
model, which is what makes it worth quoting.

A Gibbs sweep costs `2|E|` multiply-accumulates and has depth equal to the number of colour classes.
On an eight by eight four-neighbour lattice that is two colour steps for them and 3.5 cycles on our
front, so the two architectures are depth-comparable on sparse graphs. What separates them is the
cost of one coupling update: 520 cells for our multiplier path against a few transistors for a p-bit,
which is a device argument and not one an architecture can answer. One Z1 design target is 27,440 of
our fronts in coupling updates per second, or about 1.24 billion cells, and neither 2:4 sparsity nor
the wide port changes the exponent.

Decision: **no pivot, no claim.** Three consequences only. The spike probe's gate stays on the
product's own workload, where it has now been measured and failed on bits (11.3), and the Gibbs
sweeps are kept as calibration for what an event rate has to look like. A one-day replication note
publishes a
validated sampler, measured autocorrelation, and operations per effective sample, because that is
the artifact nobody on that side of the fence has published. And the one structural opportunity gets
one probe after sparse ships: on a complete graph their sweep is 64 sequential steps while ours is 63
cycles, so the dense half of a hybrid is where a deterministic array is genuinely strong. Kill the
hybrid if it needs more sweeps to the same mixing criterion than the pure local graph, or if the
dense part is under a tenth of the total cost.

### 11.8 What would make this plan wrong

- If 2:4 retraining cannot hold 97 %, sparse is a model result and the product is the evidence layer
  plus the front, which is what generations 5 to 9 already are.
- If the routed sparse block does not close at a constant period, the area win is real and unusable,
  and the honest answer becomes "fewer multipliers at the same clock, not more throughput".
- If the buyer's workload is dense and small, the fast end is irrelevant and the small end is the
  product: generation 4's 41,198 cell candidate at 2.00 cycles/tap, and the plan should say so before
  a customer discovers it.
- If a p-bit array reaches production with a characterised sub-picojoule coupling update while a
  dense int8 front is still the only thing this project has measured, then deterministic inference at
  the edge is the business and generative sampling is somebody else's, and the honest positioning is
  the evidence layer plus the small end rather than a race nobody here can run.

### 11.9 The self learner: what was asked, what came back

The ask was a learner that trains to some point and no further, because excessive training makes a
model worse. That is now built (`genesis/learner.py`, `experiments/self_learner.py`,
`reports/self_learner.json`, the self learner section of `genesis.html`) and it is built so that the
worry cannot bite: every fit keeps the parameters of its best validation epoch and discards the rest,
and the validation fold is cut by row so it is the newest lineages, which is the question the loop
actually asks.

**Training length, three seeds per capacity, fold error in decades of cells.** At one epoch the model
knows nothing (4.46 and 4.71 against a floor of 0.004 and 0.156). At twenty epochs the larger model is
4x its floor and the smaller one 325x. From a hundred epochs to four hundred the
larger model's fit tightens nearly four times while its fold error does not move, ending 1.06x its
best (smaller model 1.03x). The guard stopped early in six of six
runs, at a median of 82 and 186 epochs across the two capacities. Both failure directions are therefore
priced, and both are bounded, and the guard is what bounds them.

**The model's quality.** 24 structural features, no measurement among them; cycles per tap computed
exactly from the fields and never learned. Twelve of fifty eight comparable designs held out: median
error 0.9 %, worst 17.2 %.

**The race, sixteen seeds, twelve known designs and eight picks, every arm on the same pool and warm
start.** Share of seeds that found the best design: on cells, random 43.8 %, GP-EI 93.8 %, the model
exploiting only 93.8 %, the model exploring 62.5 %, unguarded 93.8 %, a fixed 200 epoch budget 87.5 %.
On cells times cycles per tap: 43.8 %, 43.8 %, 31.2 %, 50.0 %, 68.8 %, 75.0 %. Paired by warm start,
no difference between the model and GP-EI is separated from zero at 95 % on either question, and the
exploration bonus costs four seeds out of sixteen on the first one. That is published rather than
tuned away.

**What the loop paid for.** 150 legal unseen designs at a cycle per tap or better; the six proposed
were generated, simulated against their own contract's bench and mapped. Median error 1.6 %, worst
3.7 %, rank correlation 0.77 with the mapper, and it did not pick the best of its own six. Its best
find is `5580be47d4d0`: burst readout, 64 tap tile, 45,167 cells at 1.00 cycles/tap, the second
cheapest fast design on record, 82 cells behind generation 7. The six proposals sit on five
different parents, so they are not a controlled tile length sweep and the report does not read them
as one.

**Two defects it found, both fixed and both tested.**
1. The streaming bench had inherited its interval line from the burst bench in generation 7 and read
   a variable only the burst bench declares, so every freshly generated streaming bench failed to
   build. Nothing noticed because nothing had generated one since generation 6. Reverting the one word
   restores all eight stored streaming benches byte for byte; `tests/test_all.py` now asserts that and
   that the emitter still writes the line the stored bundles were signed with.
2. The predicted target was unstandardised, so an unseen design saturated the output layer and came
   back at five cells where the mapper said 45,000. Standardising the target puts the same class of
   prediction within 3.7 %. The failure is on the record because it is the reason the model ranks and
   does not claim.

**Learning from data against learning from mistakes.** Two claims, measured apart
(`experiments/learn_from_mistakes.py`, `reports/self_learner_mistakes.json`). The walk forward puts
the 64 comparable designs in the order they were measured, starts with the oldest 24 and delivers the
rest in blocks of six, refitting before each block and scoring the block it has not seen. Learning
from data is the whole of the gain: median error over a block falls 10.9 % to 1.1 %, and a shuffled
control falls 2.3 % to 0.3 %, so the gain is the number of measurements rather than the trajectory.
Fitting once and never updating is separated-bad: +0.0066 decades mean absolute error over 320
predictions, 190 of 320 designs worse.

Learning from mistakes does not pay yet, and three mechanisms were built to give it a chance: signed
per-region bias shrunk towards the corpus (minimum eight residuals before a region speaks), spread
calibration against the errors the model actually made (minimum twelve), a refusal line taken from the
corpus's past error quantiles and applied only to the riskiest designs of a batch, and hard example
mining through the bootstrap (the rows it was wrong about are sampled more often). Pooled over eight
shuffled orders: mining +0.0002 decades with the interval through zero and 137 designs better against
135 worse, which is inert; the correction layer +0.0003 separated by its sign on an error too small to
matter. What the ledger does earn: in measurement order it cuts designs off by more than a quarter
from five to three of forty, and its refusal answers seven in ten at the same accuracy as ten in ten.

The reason is in the corpus, not the mechanism: at 64 designs the residuals are thin and already near
unbiased once the target is standardised, the error is decided by family membership rather than by a
systematic offset, and a median over six residuals is noise. The gate: revisit when the catalogue
passes a few hundred measurements, where a residual model has something to fit. Until then, one
measurement is worth about thirty times one read of the residuals, and that is the number to act on.

**The gates that remain, unchanged in kind.** Replay at the plan's budgets (16, 48, all) with the
analytical model as a fourth searcher. A corpus with spacing: the median nearest neighbour distance
inside the catalogue is zero, because its designs arrive in near identical families, so every new
design is an extrapolation and the loop can only propose one field away from something measured. Until
the corpus has real spacing, the refusal in the learner's own distance report is the honest output,
and a learner that proposed into that gap would be guessing with a table of numbers behind it.
