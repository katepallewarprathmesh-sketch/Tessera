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

**P1 — the cycle axis. NEXT.** Schedule-changing mutations (`mult_share2`,
`cluster_acc`, `pipe_pe`) with a per-candidate generated bench. **Gate G1:** any candidate
with *both* fewer cells and lower latency at equal correctness, on the same corner.
**Kill criterion:** three generations and no such candidate ⇒ stop selling "better
architecture" and sell the audit and variant-factory only. This is the single most
important gate in the plan and it is deliberately falsifiable.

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

1. `genesis/emit_bench.py` — per-candidate bench with the golden model inside, latency
   contract emitted with the design. *(blocking everything in P1)*
2. `mult_share2` mutation — half the multipliers, twice the tap stream; measure both sides.
3. `experiments/genesis_g2.py` — generation 2 report; diff against generation 1 line for line.
4. Route the smallest candidate that fits this box end to end, 0 violations, and put the
   routed clock in the same table as the mapped cells so the two tiers are visible side by side.
5. Three external workloads through the same flow (a keyword spotter, a small detector
   head, one transformer block), each with its own integer reference.

Deliverable of the fortnight: **either a candidate that beats the baseline on a measured
axis, or a documented generation proving the search space as currently typed cannot** —
both are worth money, and only one of them was true for Generation 1.
