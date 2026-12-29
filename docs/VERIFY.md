# Tessera: how to reproduce every number

Nothing in this repository asks you to trust a table. Every figure in
[RESULTS.md](RESULTS.md) comes out of a command on this page, and most of those commands are
deterministic: the same run gives the same counters.

```bash
git clone <this repo> tessera && cd tessera
pip install -r requirements.txt                       # numpy, onnx, scikit-learn
export PATH=$HOME/.cache/eda/oss-cad-suite/bin:$PATH   # the open source EDA toolchain
python3 tools/check_toolchain.py                      # what this machine can do
make tests                                            # the whole suite, ~30 s
```

`check_toolchain.py` prints which tiers are available. Tier 1 (the integer reference, the cost
models and the pages) needs only Python. Tier 2 adds simulation. Tier 3 adds synthesis and
timing. Every check that needs a tier it does not have says so and skips, rather than guessing.

---

## The 30 second version

| you want to know | run | what you get |
| --- | --- | --- |
| does the arithmetic work | `python3 tests/test_all.py` | 21 checks: bit exactness, cycle counts, area, the pages |
| what does a digit cost | `make netbanked` | whole network on the shipped memory build |
| is it really bit exact | `make netsram` | 400 held out digits, three layer boundaries, no tolerance |

---

## The evidence, in the order it was built

Each row is one question and the command that answers it. Runtimes are on a four core laptop.

| question | command | runtime | result |
| --- | --- | --- | --- |
| Does one tile compute the right answer? | `make sim` | 1 min | 12 tile configurations, from K of 1 to 128, bit exact |
| Does the whole network? | `make net` | 4 min | conv1, conv2 and the logits identical to the reference |
| Which memory can actually be built? | `make p7` | ~20 min | six architectures, 400 digits each, one bit exact winner |
| Does the cost model agree with the machine? | `make p7-cal` | 2 min | model against simulation, stage by stage |
| What does the memory logic cost? | `make p7-synth` | ~10 min | cells and area of the new buffers |
| Are the two buffer builds equivalent? | `make memequiv` | 2 s | 235 lane reads, 0 errors, 11 conflicts and 34 out of bounds agreed; see "The defect that was open" |
| How fast is it? | `make p9` | ~10 min | static timing on both mappings |
| Where does the idle time come from? | `make p10` | 3 min | 206 cycles, located to two tiles |
| What is the best build overall? | `make p11` | 5 min | one Pareto point: 3,406 cycles, 0.530 mm² |
| Can the mesh be pipelined? | `make p12` | ~15 min | 162.0 MHz estimate, 1.26×, and the system stays at 122.8 |
| Is the repository reproducible? | `make p71` | 1 min | 12 checks: fresh clone, determinism, authorship |
| Can the activation store be a memory? | `make p14` | 2 s | 1,139 line reads, 416 line writes, 0 mismatches over 512 lines |
| What does banking cost the store? | `make actstore` | 1 s | 2 cycles in a batch where a write loses its bank |
| Does the network still work on it? | `make p14net` | 4 min | 400 images, 3,406 cycles, 98.75 %, bit exact, 0 dropped writes |
| What does a wider fill buy? | `make p13` | 8 min | 254 fewer fill cycles, 0 fewer cycles, 206 stalls either way |
| Does a surrogate earn its keep? | `make hil` | 3 min | 3 of 3 seeds reach 3,406 cycles, and 13 of 48 builds tie there |
| What is physical, and what is not? | `make p15` | 1 s | the measured list, and the five things no tool here can produce |
| Did it place, route and time? | `make pnr` | ~40 min | 7 blocks routed, 0 DRC, 55 to 267 MHz measured, and one block killed by the OOM killer |

`make repro` runs `p71`, `p10` and `p11` together and takes about ten minutes; that is the quick
evidence run when you want to see the machine's own numbers without sitting through everything.

---

## Accuracy and the pages

| question | command | runtime |
| --- | --- | --- |
| does the network hold up on digits it never saw | `python3 chip/model/crossval.py` | ~15 min |
| how far does it fall outside its training distribution | `python3 chip/model/eval_mnist.py` | 2 min, needs the MNIST files |
| does the browser agree with the reference | `python3 chip/tools/check_page.py` | 2 min, 1,797 digits |
| rebuild the demo page from its template | `python3 chip/model/build_page.py` | instant |
| check the five public pages before a deploy | `make site` / `make sitebrowser` | 7 s / 45 s |

`chip/model/npu_model.js` carries the weights and the held out digits, so the harness runs with
no downloads. The optional MNIST set is described in `chip/data/GET_DATA.md`.

---

## The mapping engine

```bash
python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency
python3 optimizer/memory_policy7.py     # the memory search and its feasibility masks
```

The engine prices a mapping analytically, improves it four ways, distils the search into a
policy, and a compiler validates what comes out. Reproducibility of the learned half is checked
over five seeds by `experiments/reproducibility.py`: 21 runs, four workloads, 40 imitation episodes
each, written to `reports/reproducibility_seeds.json`. The re-run reproduces the published table
exactly — 1.1159, 1.2088, 1.3137, 1.0681, zero spread over seeds, 15.95 % mean gain over the
strongest named baseline and 21.27 % on the held-out pair, every emitted design legal, and the same
seed twice identical.

Two things that cost time and are worth writing down:

- **It has its own report file.** It used to write `reports/reproducibility.json`, which is the
  repository's own reproducibility report; running one silently replaced the other. It now writes
  `reports/reproducibility_seeds.json`, and `tests/test_all.py` checks the file exists.
- **Run it two at a time, not six.** The driver defaults to six workers, and this box is two cores
  with 2 GB. Six heavy runs at once left each one with a third of a core, the machine paged with no
  swap and stopped answering for half an hour; the same work two at a time, with
  `REUSE_ARTIFACTS=1` to reuse finished runs, is about ten minutes. `systolic_array` in the place
  and route flow fails for the same reason, and both are reasons to size the job to the box rather
  than to the core count the code assumes.

---

## What the checks are allowed to skip

A check that cannot run says so in words and continues; it never passes by default. Concretely:

- no simulation toolchain → the cycle checks report the missing tier and skip
- no synthesis toolchain → area checks skip
- no standard cell library → timing skips
- no MNIST files → the out of distribution check skips and says which files are missing

So a green run on a machine without the toolchain means "everything that could be checked
passed", and the printed tier list at the top tells you what that covered.

---

## What place and route needs, and where it lives

`make pnr` is not reproducible from a fresh clone alone: it needs two tools that are not in this
repository and are not installed by `requirements.txt`.

```sh
micromamba create -p ~/.cache/mamba/envs/pnr -c litex-hub -c conda-forge openroad open_pdks.sky130a
export PATH=~/.cache/mamba/envs/pnr/bin:$PATH
make pnr
```

`experiments/phase16_pnr.py` finds the tools itself, and `TESSERA_OPENROAD`, `TESSERA_PDK` and
`TESSERA_YOSYS` override the search. Every stage's log, DEF and DRC report is left in
`~/.cache/pnr/<block>/`, and `make pnr-plans` redraws `docs/plan_<block>.svg` from the routed DEFs.

Three targets read that geometry back rather than trusting the flow's own verdict:

```sh
make routed-sta        # tt / ss / ff on the routed DEF, RC extracted by OpenRCX -> reports/routed_sta.json
make activity-power    # power from the probe's recorded pin activity            -> reports/activity_power.json
make pdn-grid          # tap cells, rails, straps, check_power_grid              -> reports/pdn_grid.json
```

The corner pass needs the OpenRCX rule file from the PDK
(`libs.tech/openlane/rules.openrcx.sky130A.nom.spef_extractor`); without it OpenROAD falls back to
estimated parasitics and the report says so instead of reporting a corner it did not extract.

Two things had to be learned the hard way and are worth knowing before touching the flow:

- **The flow runs as two processes, not one.** Detailed routing inherits the placement and clock
  tree memory already held by the process, and on a 2 GB machine the OOM killer ends the run
  (`exit 137`) on every block, including a 145 cell one. `MODE=place` writes a DEF, `MODE=route`
  reads it back.
- **abc may not map logic into the `lpflow` cells.** They are in the sky130 library, they are
  cheap in area, and `lpflow_isobufsrc_1` used as an ordinary buffer carries a floating `SLEEP`
  pin and a four nanosecond delay. That single cell is what made a 2,500 cell controller report a
  23 ns critical path. `physical/filter_liberty.py` builds a library without them, and the same
  filtered library is given to both synthesis and timing.

## Genesis: can the RTL be generated instead of written

`make genesis` turns an architecture *description* into SystemVerilog, verifies it with the
Generation 0 bench **unmodified**, and measures it. The point of the section is what it
proves and what it does not:

| asked | answer |
| --- | --- |
| does the description produce the existing machine | yes: generated Gen 0 passes the hand written bench, 200 tiles, 12,800 MACs, 0 mismatches |
| is it the same machine, or a mapping accident | 42,192 cells generated against 42,320 for the hand written RTL through the same mapper — 0.3 % apart |
| did the search find anything better | **no**: every behaviour-preserving rewrite cost more cells at the same latency, and the Pareto front is the baseline alone |
| what happens to a candidate that fails | recorded with its mismatch count and given no cell count: correctness gates the expensive stage |
| can a mutation hide a generator bug | yes, and one did: circular-buffer delay lines fail with 2,730 mismatches and are listed as deferred |

`make genesis-g2` runs generation 2: every structural mutation in the description is
applied to every parent that can take it, and each child is generated, verified, measured
and recorded — twenty candidates across two fabric sizes. The report is built from the
records on disk, so `--report-only` rebuilds it without measuring anything and cannot drift
from the catalogue.

`make genesis-g3` runs generation 3: one multiplier shared by two elements, which is the
only rewrite in the typed space that changes the cell count by thousands. It passes the
unmodified bench with 0 mismatches at the counted 46 cycles and is **37,012 cells against
42,192 — 12.3 % smaller — at 2.09× the latency and 1.4 % more area**. What the sharing forces
is emitted, not assumed: an elastic input buffer per lane with an empty flag (`tap_valid`,
`rd_step`), a per-element accumulation window (a global window adds the drain tail twice —
2,770 mismatches, measured before it was understood), and the phase mux in front of the
multiplier. Gate G1 asked for one candidate with fewer cells *and* lower latency; three
generations and thirty-two candidates produced none, so the criterion fired and the result is
published as the trade it is.

Reports: `reports/genesis/generation1.json`, `generation2.json` and `generation3.json`, one
record per candidate under `reports/genesis/candidates/<digest>.json`, and the reasoning in
`internal/GENESIS_PLAN.md`. Each report rebuilds from the records with `--report-only`, and
each experiment pins the rewrites it offered, so a later generation cannot silently enlarge
an older report. No number here comes from a model — cells and area are mapped,
and each is labelled.

**Latency is counted, not declared.** Every candidate is simulated twice: once against the
unmodified self-checking bench, which proves the data, and once against a timing driver that
counts the cycles from the start pulse to the result. The count must equal what the
description's latency rule says, at the bench's size; `reports/genesis/candidates/*.json`
records both and marks agreement. That is what stops a candidate buying a pipeline stage and
keeping the baseline's number.

### A bench per interface, and the second opinion

The reference bench decides every candidate, and it drives one size and one `klen`. That is
correct for a reference and it leaves a real gap: the latency a report prints is
`2N + klen - 2` evaluated at the size the candidate claims, while the only number ever
counted in simulation came from a 4 by 4 array. `klen` is a port, a term in the rule and
something a customer sets, and it had never been anything but N.

`genesis/emit_bench.py` closes that gap without touching the reference bench. Given a
description and a *port contract* it emits a self-checking bench in SystemVerilog with the
golden model inside it, parameterised over the array size at elaboration and over `klen` at
run time. A contract with no bench emitter is refused before any RTL exists, because an
interface nothing can decide is not a candidate — `Fabric.port` is validated against
`PORT_CONTRACTS`, and `emit_bench.CONTRACTS` has to agree with it (asserted).

`make genesis-contracts` writes `reports/genesis/contracts.json`: six candidates, forty-eight
configurations, the emitted RTL instantiated at the size each candidate claims.

| candidate | size | clean up to klen | latency disagreements |
| --- | --- | --- | --- |
| `gen0_mesh8x8` | 8 by 8 | 16 | 0 |
| `g2_bcasta_g1_bcastb_gen0_mesh8x8` | 8 by 8 | 16 | 0 |
| `g2_ladder_gen0_mesh8x8` | 8 by 8 | 16 | 0 |
| `g2_pipe_gen0_mesh8x8` | 8 by 8 | 16 | 0 |
| `g3_share2_gen0_mesh8x8` | 8 by 8 | **14** | 0 |
| `g3_share2_g1_outreg_gen0_mesh8x8` | 8 by 8 | **14** | 0 |

Two things came out of it that the reference bench could not have said:

1. **The 22-cycle claim is now counted on an 8 by 8 array**, at every `klen` from 2 to 16,
   with 0 data mismatches. Before this the only counted 8 by 8 number was the 4 by 4 bench's
   10 cycles for a 4 by 4 array.
2. **The half-rate array has an operating limit of `klen <= 2N - 2`**, and it is not the
   latency rule that fails — every configuration counts the declared cycles — it is the data.
   The elastic input buffer is N deep while the port delivers one tap per cycle and the
   fabric consumes one per step, so above `2N - 2` the writer overtakes the reader. At N = 8
   that is `klen <= 14`; the two half-rate candidates are wrong at 15 and 16 and correct
   below. Every workload in this repository uses 8-tap tiles, so the shipped use case is
   inside the range — but the range is now published, measured, and in the report rather than
   implied by a pin list.

Nothing here overrules the reference bench: `replaces_the_reference_bench` is `false` in the
report, and a candidate's pass or fail is still the unmodified bench's word. This is the
second opinion, and it is the one that can be asked a different question — which is what a
new interface needs before it can be a candidate at all.

### Generation 4: the contract instead of the silicon

Generation 3's half rate fabric paid for its interface with an elastic input buffer per lane.
Generation 4 rewrites the *contract* instead: the driver holds each tap for two cycles, so one
register per lane replaces the buffer, the write and read pointers, the mask and the empty
flag — and the `klen <= 2N - 2` input limit that came with the buffer goes with it.

`make genesis-g4` writes `reports/genesis/generation4.json` from three parents:

| candidate | interface | decided by | cells | latency | mapped area |
| --- | --- | --- | --- | --- | --- |
| `gen0_mesh8x8` (baseline) | one tap per cycle | reference bench | 42,192 | 22 | 326,910 µm² |
| `g3_share2_gen0_mesh8x8` | buffered, one per cycle | reference bench | 37,012 | 46 | 331,418 µm² |
| `g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8` | one tap every two cycles | generated bench | **33,965** | 46 | **291,675 µm²** |
| `g4_halfrate_g3_share2_gen0_mesh8x8` | one tap every two cycles | generated bench | 34,086 | 46 | 291,432 µm² |

At the same 46 cycles the contract change is worth 3,047 cells and 39,743 µm² over generation 3;
against the baseline the best of them is 19.5 % fewer cells and 10.8 % less mapped area, which
makes it the first generated candidate that is smaller in both cells and area than the design it
came from. It is still 2.09x the latency, so gate 1 stays fired — the price of halving the
multipliers is now paid in protocol rather than in storage, which is a different product decision
rather than a better one.

Three rules this generation had to add, all of them asserted in the suite:

- **A candidate with its own contract is decided by its own bench.** The reference bench presents
  a tap every cycle and hard-codes its size, so it cannot decide a half rate interface at all.
  Those candidates are decided by the bench generated for them; the record carries
  `bench_kind: generated` and the bench's hash, and the bundle carries the bench file as an
  artifact, because a pass whose bench is not in the bundle is a pass nobody can re-derive.
- **A declared input limit is checked in both directions.** `Fabric.klen_limit(n)` declares
  `2N - 2` for the buffered half rate fabric and nothing for the others; the contract sweep
  measures it and reports `clean_inside`, `wrong_outside` and `measured_max_clean`, which for
  generation 3's candidates all read true, 2N - 2 and 2N - 2. A declaration that measurement
  contradicts is a bug in the declaration, and the fourth generation is what happens when the
  declaration is removed instead.
- **The contract is part of the description.** `Fabric.port` is validated against
  `PORT_CONTRACTS`, and the half rate contract is refused on a full rate fabric: a slower
  interface that buys nothing is not a candidate.

Generation 5 rewrites the *output* contract, and it is the first generation that deletes a
phase rather than rearranging one. Today a tile is a window: fill, accumulate, drain, and only
the last step of that schedule carries a result. In the streaming contract one start pulse is
followed by taps that never stop; every element accumulates on every step with its own window,
and at its own boundary it captures the finished sum into a result register and seeds the next
window with the product that just arrived. Nothing is cleared between tiles, so a tile costs
the tap period instead of the full latency.

`make genesis-g5` writes `reports/genesis/generation5.json` from three parents. Every
candidate is decided by the bench generated for the streaming contract, which drives eight
tiles back-to-back and checks each tile against a golden model at its own output pulse:

| candidate | taps per tile | interval | cycles/tap | cells | mapped area |
| --- | --- | --- | --- | --- | --- |
| `gen0_mesh8x8` (baseline, reference bench) | 8 | 22 | 2.75 | 42,192 | 326,910 µm² |
| `g4_halfrate_g3_share2_g2_ladder_gen0_mesh8x8` (generation 4) | 8 | 46 | 5.75 | 33,965 | 291,675 µm² |
| `g5_stream_…_ladder` at `klen_build` 16 | 16 | 32 | **2.00** | 41,198 | 362,002 µm² |
| `g5_stream_…_ladder` at `klen_build` 24 | 24 | 48 | **2.00** | 41,504 | 363,292 µm² |
| `g5_stream_…_ladder` at `klen_build` 32 | 32 | 64 | **2.00** | 40,572 | 363,032 µm² |

The counted interval equals the declared period on every candidate, and the interval is
`2 x klen_build` exactly: the array now runs at the port's full bandwidth, one tap every two
cycles, with nothing spent on filling or draining. Measured against the same work:

- **versus generation 4, 2.88x the throughput** (5.75 -> 2.00 cycles/tap) for **+7,233 cells
  and +70,327 µm²**. The capture registers are the cost: two per pair, and they are the reason
  this generation is a trade rather than a free win.
- **versus the baseline, 1.38x the throughput** (2.75 -> 2.00 cycles/tap) at **994 fewer
  cells** — and **+35,092 µm² more area**. So this is the first candidate that is both smaller
  in cells and faster than the design it came from *on the throughput axis*, and it is not
  smaller in area. Both halves of that sentence are in the report.

Rules this generation adds, all asserted in the suite:

- **The tile length is build time.** `Fabric.klen_build` is part of the description, because the
  tile counter wraps and a wrap against a runtime divisor would be a divider in every element's
  control path. A streaming fabric has one tile length and cannot be swept: the generated bench
  drives that length and checks the data at every pulse.
- **A period shorter than the skew spread is refused.** The elements finish one tile's sum
  spread over `2N - 2` steps, and a single output pulse per period needs that spread plus one
  step of slack. `klen_build < 2N` raises, with the reason, instead of emitting an array that
  hands out a mixture of two tiles — which is what `klen_build = 15` on an 8 by 8 fabric did
  while it was being built: 8 tiles arrived at the counted period and every one of them was
  wrong.
- **The contract's number is the interval, not the latency.** A streaming array is never asked
  how long one tile takes, only how often tiles come out, so `latency_rule()` says so and the
  record's latency axis is the interval. The fill is still reported underneath it (`fill only:
  the first finished tile appeared at 64 cycles`) so nothing is hidden, and the previous
  generations' numbers were not renamed to make the comparison look better — they are quoted
  at their own klen, and the throughput column is where the comparison happens.

Generation 6 asks what that contract is worth where the port is not the bottleneck. Generation
5's own numbers answer it: a streaming tile costs the tap period and nothing else, so on the half
rate fabric two cycles per tap is a floor no queue, buffer or smarter readout can beat. The plan
for this generation was an output queue; the measurement retired it and the report says so, rather
than quietly re-planning. The same contract was built on the fabric that consumes a tap per cycle:

`make genesis-g6` writes `reports/genesis/generation6.json` from two full rate parents, four
candidates, every one decided by the bench generated for the streaming contract:

| candidate | taps per tile | interval | cycles/tap | cells | mapped area |
| --- | --- | --- | --- | --- | --- |
| `gen0_mesh8x8` (baseline, reference bench) | 8 | 22 | 2.75 | 42,192 | 326,910 µm² |
| `g5_stream_…_ladder` (generation 5, half rate) | 16 | 32 | 2.00 | 41,198 | 362,002 µm² |
| **`g5_stream_gen0_mesh8x8` at `klen_build` 16** | 16 | 16 | **1.00** | 51,816 | 403,311 µm² |
| the same at 24 / 32 | 24 / 32 | 24 / 32 | **1.00** | 51,878 / 51,745 | ~405,000 µm² |

Measured against the same work: **2.00× generation 5's throughput and 2.75× the baseline's**,
for **9,624 more cells** than the baseline (+76,401 µm²). This is the first candidate in the
catalogue that is faster than the design it came from *and* clearly bigger than it — the other
end of the front from generation 4's smallest-in-both — and both ends are published on the same
page. The counted interval equals the declared period on every candidate, and the declared
period is `klen`, not `2 x klen`: the contract did not change, the port did.

What this generation added:

- **The output contract is no longer a half rate contract.** `Fabric.port` validation now accepts
  `stream_out` on any wavefront fabric, and `latency_rule()` returns the tile period for the
  fabric it is on — `klen` at one tap a cycle, `2 x klen` on the half rate one. The interval is a
  property of the port, which is why the same mutation is worth twice as much here.
- **A second streaming emitter path, with the same bench.** The full rate element already has a
  seed input (`clear` loads the product instead of adding it), so the transform is array control
  only: every element accumulates every cycle, its window starts at its own skew `i+j`, the
  array captures each finished sum on the edge that seeds the next window, and the readout
  pulses once per period. The half rate path is untouched, and `d85a6738d250`'s three artifacts
  still re-derive byte for byte — asserted in the suite.
- **The `klen_build >= 2N` floor survives the port change.** The skew spread is `2N - 2` steps
  whichever port the fabric speaks, and the readout still needs one cycle of slack after the last
  capture before the first element of the next tile overwrites it.

Generation 7 stops paying for the capture that generation 6 needed. Which element closes its
window on which step is a property of the schedule, not of the data: element `(i, j)` closes on
step `i + j`, because that is where its skew puts the last product of its window. So the bus does
not need one result register per element; it needs a comparator per element against the wrapped
tile counter, and a walk along the array one anti-diagonal per cycle. The walk is `2N - 1` cycles
and the contract already requires `klen >= 2N`, so it fits inside the tile it belongs to:

`make genesis-g7` writes `reports/genesis/generation7.json` from three parents, three candidates,
every one decided by the bench generated for the burst contract:

| candidate | taps per tile | interval | cycles/tap | cells | mapped area |
| --- | --- | --- | --- | --- | --- |
| `gen0_mesh8x8` (baseline, reference bench) | 8 | 22 | 2.75 | 42,192 | 326,910 µm² |
| `g5_stream_gen0_mesh8x8` (generation 6, capture array) | 16 | 16 | 1.00 | 51,816 | 403,311 µm² |
| **`g7_burst_…` at `klen_build` 16** | 16 | 16 | **1.00** | **45,293** | **339,103 µm²** |
| the same at 24 / 32 | 24 / 32 | 24 / 32 | **1.00** | 45,185 / 45,085 | ~339,600 µm² |

Measured against the same work: **the same 16 cycle interval for 6,523 fewer cells and 64,208 µm²
less area**, for **2,048 deleted capture registers**, one accumulator-wide result register per
element. Against the baseline it is **2.75x the throughput for 3,101 more cells** (+12,193 µm²),
which is the tightest that gap has been in the catalogue and still not the smaller design. The
ladder is the point of the ladder: 16, 24 and 32 tap periods all pass at their own period, counted
equal to the declared one, 8 tiles, 0 mismatches, because a burst that does not fit inside its own
tile is a defect a single tile length would hide.

What this generation added:

- **A third port contract, with its own refusals.** `stream_burst` shares the streaming branches
  with `stream_out` (same wavefront, same `mult2` relaxation, same interval rule) and refuses three
  things in the schema before the emitter is reached: a shared-multiplier fabric (`the burst readout
  is emitted for the full rate fabric only`), a fabric with no build time tile length (`needs a
  build time klen`), and a period shorter than `2N` (`needs klen_build >= 2N = 16 on this fabric`).
- **The capture array leaves, the contract stays.** The emitter replaces the per element
  `r <= acc[gs]` capture with `assign d_sel[gs] = (ts == (RC % KLE))`, drives the output bus from
  `acc[IDX]` through that select, and widens `out_valid` from one pulse to a `2N - 1` cycle burst.
  The fill period is still suppressed by the same `tile_seen` flag, so the first tile handed out is
  a whole one.
- **A bench that assembles a tile instead of sampling it.** The generated bench takes one
  anti-diagonal per cycle into a tile buffer and checks all `N x N` elements when the burst closes,
  so the diagonal order is part of what is proved, not an assumption the bench shares with the
  emitter. It counts the interval between burst ends, which is the number the record claims.

Generation 8 widens the port, because generation 7 measured the port as the floor. Two taps
arrive a cycle, so every element forms two products and adds the pair into the accumulator its
window already had: the window is still klen taps, it is klen/2 cycles long, and the burst
readout, the tile and the refusals are unchanged. The bench drives a second operand pair and
sums the pair into the same window, so the tile data is proved as well as the interval:

`make genesis-g8` writes `reports/genesis/generation8.json` from three parents, three
candidates, every one decided by the bench generated for the wide contract:

| candidate | taps per tile | interval | cycles/tap | cells | mapped area |
| --- | --- | --- | --- | --- | --- |
| `gen0_mesh8x8` (baseline, reference bench) | 8 | 22 | 2.75 | 42,192 | 326,910 µm² |
| `g7_burst_…` (generation 7, one tap a cycle) | 16 | 16 | 1.00 | 45,293 | 339,103 µm² |
| **`g8_wide_…` at `klen_build` 32** | 32 | 16 | **0.50** | 78,371 | 570,771 µm² |
| the same at 48 / 64 | 48 / 64 | 24 / 32 | **0.50** | 78,544 / 78,424 | ~570,500 µm² |

Measured against the same work: **2.00x generation 7's throughput for 1.73x its cells**, which
is **0.87 cells per cell of throughput**; two of generation 7 side by side would be exactly
2.00 and would move the front nowhere. Against the baseline it is **5.50x the throughput for
1.86x the cells**. At the same tap count the interval halves, 32 cycles to 16, and every rung
of the ladder passes at its own period with the interval counted equal to the declared one.

What this generation added:

- **A fourth port contract, and a field rather than only a name.** `stream_wide` needs
  `taps_per_cycle = 2`, and `Fabric.taps_per_cycle` is a typed field because it changes the
  array, not only the pin list. It refuses four things before the emitter is reached: the same
  pins at one tap a cycle (`that is the burst contract`), a shared-multiplier fabric, a
  broadcast element with no second operand path, an odd tile length, and a tile period in
  cycles shorter than `2N`.
- **The interval is now klen/2, and the renderer says so.** `latency_at` divides by
  `taps_per_cycle` for the streaming contracts, and `latency_rule()` prints `klen / 2 (tile
  period at two taps per cycle ...)`, so the number on a report is derived from the fields
  rather than typed.
- **The wide element, and nothing else.** `pair = a_in*b_in + a_in2*b_in2` on a 2W+1 bit sum
  into the accumulator the narrow element already had; the operands forward in both streams;
  the second skew ladder is built by the same emitter with the same depth rule as the first.
  Every earlier candidate's artifacts re-derive byte for byte, which the suite asserts.
- **A bench that drives the pair.** The golden model sums both taps of every step into the
  window, so a wide tile is checked against the arithmetic the description claims, not only
  against its timing. The narrow burst bench is untouched, byte for byte, and still signs
  generation 7's bundles.

Generation 9 tests the last cheap hope for the fast end and retires it. Generation 8 bought
throughput with arithmetic and left the buffers alone, so generation 2's cut skew chains looked
like storage nobody had claimed. Composed onto both streaming fabrics, at two tile lengths each,
they save nothing:

`make genesis-g9` writes `reports/genesis/generation9.json` from four parents, four candidates,
every one decided by the bench generated for its contract:

| candidate | taps per tile | interval | cells | against its parent |
| --- | --- | --- | --- | --- |
| `g9_ladder_…` on generation 7 at `klen_build` 16 | 16 | 16 | 45,340 | **+47** |
| the same at 24 | 24 | 24 | 45,418 | **+233** |
| `g9_ladder_…` on generation 8 at `klen_build` 32 | 32 | 16 | 78,991 | **+620** |
| the same at 48 | 48 | 24 | 78,491 | **53 fewer** |

The interval is unchanged on all four, and the cell count moves by tens of cells rather than
thousands: **53 fewer to 620 more**. The reason is that a lane reads exactly one stage of its
chain, so the other N-1 stages have no reader and the mapper had already deleted them. The
report quotes the precedent rather than presenting this as a surprise: the same rewrite cost
**1,089 cells more** on the plain fabric in generation 2, which is what a rewrite looks like
when there is nothing left to delete.

What the generation puts in its place is where the fast end's cells are, computed from two
measurements rather than a model: the wide front costs **33,286 more cells than the narrow one
for 64 more multiplier paths**, or **520 cells per element**. The control, the accumulators, the
readout and its comparators are paid for once, which is why the wide port costs 0.87 cells per
cell of throughput instead of 2.00.

What this generation added:

- **The composition as a mutation with its own refusals.** `ladder_stream` refuses a fabric that
  is already cut (`this candidate already cuts its skew chains`) and a windowed fabric (`this
  rewrite composes with a streaming contract`), so the measurement cannot be made against a
  parent it does not describe.
- **Parents keyed by contract as well as by name and tile length.** Generation 7 and generation
  8 share a lineage and a candidate name, so the lookup carries the contract: a report that
  compared a burst candidate with a wide one would be measuring two ports and calling it one
  rewrite.
- **A negative result on the report with its own numbers.** The four candidates are published
  with the cells beside their parents', so the claim that the rewrite saved nothing is checkable
  rather than asserted.

### The claim ledger

`make genesis-verify` signs every candidate's evidence and then verifies it. A bundle holds
the hash of every artifact — the description, the emitted RTL, the bench log, the mapper log,
the netlist — plus the tool versions, the library hash, the exclusion list hash, the synth
script hash and **the hash of the reference bench itself**, because the bench is part of the
claim rather than context. Verification parses the numbers out of the logs again and compares
them with what the bundle asserts, so:

- editing a claim fails (`claim cells: bundle says 1.0, artifacts say 42192.0`)
- editing an artifact fails (`synth.log: hash ... != recorded ...`)
- moving the library, the bench or the exclusion list fails

All three are asserted in `tests/test_all.py`, not merely described. A fourth is asserted
because it used to fail: **the RTL and the description in a bundle are re-derived from the
description at verification time**, not hashed from whatever sits in `build/`. Until
generation 3 the check hashed the leftovers, so nine bundles verified against files the
current emitter no longer produced — a signature that proves a file exists is not a signature
over a design. Tool output (the logs) is still hashed where it sits, and only re-derived
under `--rerun`. All seventy-seven bundles were re-signed from re-derived artifacts; two ids
that predated the field-omission rule (`6c73b908da5c`, `b4fab49f7c05`) could not be
reproduced from their own records and were retired in favour of `d85a6738d250` and
`eaac1fa3c8a7`, which carry fuller evidence.

The residual gap is stated: log plus hash plus re-sign is a consistent forgery, which is why
`--rerun` rebuilds and re-simulates from the description. The commercial plan is `docs/MASTER_PLAN.md`.

## The defect that was open, and how it closed

`make memequiv` compares the macro-backed buffer against the behavioural one, lane by lane, on the
same stimulus. It failed, the failure was published, and it is now fixed. Both halves are worth
keeping because each one was a real mistake:

- **The bench was stale.** It was written before phase 13A added a second fill port, and it left
  `f2_we`, `f2_line` and `f2_data` floating. Floating inputs read as unknown and that alone made
  comparisons meaningless: tying them off took the count from 235 to 230.
- **The macro build had a real bug.** `bank_buf_sram.v` muxed the byte out of the lane's bank with
  an `always @(*)` block over `bank_rdata`, an unpacked array of nets driven by the macro instances
  inside a `generate`. The block was sensitive to the two index registers, not to the array, so
  when a macro returned data the mux did not re-evaluate and `r_data` stayed unknown for the whole
  run — while every bank read underneath it was correct. The comment above the block already said
  simulators disagree about variable part selects out of arrays; the fix is to make it per-lane
  continuous `assign`s inside a `generate`, where there is no sensitivity list to get wrong.

With both fixed: **235 lane reads compared, 0 errors, 235 cycles**, counters agreeing (11 conflicts,
34 reads outside the window, 35 reads).

The fix does not move any published number. The macro-backed network was re-run at 400 images
afterwards — 3,406 cycles a batch, 98.75 %, bit exact — identical to the behavioural build. The
defect was in the lane mux's sensitivity, and the network's schedule happened to hide it; the
lane-by-lane bench is what did not.

One thing stays open from the same episode: **CI cannot see this class of failure.** The check only
runs where a simulator is on `PATH`, and on the CI runner it skips. The skip is now stated on the
page rather than papered over.

## Known open failures

- **The 8 by 8 tile has no routed number.** It is routed at **N = 4** (`systolic_n4`: 10,933 cells,
  81,346 µm², 103.6 / 45.7 / 154.9 MHz), and the N = 8 array is killed by the out-of-memory killer
  at about a minute on this machine — a hardware limit, stated as one. The routed table quotes
  N = 4 and never presents it as the N = 8 floorplan.
- **Five antenna violations are open on the probe.** `check_antennas` sees 3,513 nets and reports 5
  after repair inserted 3 diodes. Reported as five on the page, in `TAPEOUT.md` and in the report.
- **No IR drop, no LVS, no pads.** The supply grid exists as an artifact and passes
  `check_power_grid`; the same DEF cannot be signal routed by this flow, so no drop is quoted. LVS
  needs Magic and Netgen, which need a container this machine cannot run.
- **Memory macros are still black boxes.** No memory compiler here, so macro area, access times and
  macro power are absent, and the routed figures cover standard-cell logic only.

## The self learner: what is asserted, and where the numbers come from

The learner is a model that ranks designs and never produces one, so the checks are about the two
things that could make it a liar: a training run that keeps the wrong epoch, and a proposal that was
never measured.

| claim | how it is checked |
| --- | --- |
| the features are structural | `len(feature_names()) == 24` and `encode` returns that length for a real fabric; no record file is read |
| the schedule is exact, not learned | `cycles_per_tap` is recomputed from `klen_build` and the contract on every call and is compared to itself |
| the guard keeps the best epoch | a 256 unit network on a curve it can memorise: `best_epoch < len(curve)`, the rolled back parameters score the curve's minimum, and the same network without a guard ends on a worse fold error |
| the learner refuses an empty corpus | six observations raise `ValueError` instead of fitting |
| the comparison is fair | `reports/self_learner.json` carries the searcher list, `seeds >= 8`, and every arm shares the same `pool`, `warm_start` and `budget`; the paired block carries a bootstrap interval per searcher |
| the training length is a curve | both capacities carry at least six checkpoints, the one epoch error is more than ten times the four hundred epoch one, and the guard stops early in at least one seed |
| every proposal was paid for | each design in the real loop has `verify == "pass"`, `measured_cells > 0`, and a bundle file named by its digest |
| the streaming bench still reproduces | `emit_stream_bench` contains `last_pulse - first_pulse` and no `first_end`, and every stored streaming bench equals a fresh emission byte for byte (24 of 24) |

Run it with `make self-learner`, which writes `reports/self_learner.json` and measures six new
designs in about five minutes. `--no-probes` skips the measurement and keeps the replay; `--seeds`
changes the replay width. The measured proposals are ordinary catalogue records, so they are signed
by `python3 -m genesis bundle` like every other design, and seventy-seven bundles then verify.

## The mistake ledger: what a residual is allowed to change

The ledger sits on top of the learner and answers one question, whether a prediction should be
believed. It is deliberately slow to speak, and each of the four rules below is a test rather than
an intention.

| claim | how it is checked |
| --- | --- |
| it says nothing early | six residuals leave `scale = 1.0`, no threshold, and `correct` returns the prediction untouched with no refusal |
| it calibrates once it has evidence | fourteen residuals where the model claimed 0.01 decades and was wrong by 0.04 produce a scale near 4.0 and a refusal line at 0.040 |
| a region cannot own its correction | a region under eight residuals returns the corpus's bias, so a single odd design cannot move a whole contract |
| a batch is never refused whole | three designs with widening spreads refuse one of three: a design must beat the corpus's error line *and* the rest of its own batch |
| weighted refitting is checked | a weight vector that does not match the corpus raises `ValueError` |
| the walk forward is published both ways | `reports/self_learner_mistakes.json` must show fit-once separated-bad, mining not separated, and the correction layer separated by less than a thousandth of a decade, so a change that flips the conclusion fails the suite before the prose can go stale |

`make learn-from-mistakes` walks the catalogue in measurement order and in eight shuffled orders in
about nine seconds, because it reads existing measurements and adds none.

## The neighbour: a sampler, checked before it is quoted

`experiments/extropic_probe.py` (`make extropic-probe`) measures Extropic's open-source block Gibbs
sampler and prices the same sweep on our front. It needs `thrml` and `jax`, which the suite does not,
so the report is committed and the checks read it; where the sampler is installed the validation runs
again.

| claim | how it is checked |
| --- | --- |
| the sampler is correct before it is quoted | four spins, every state enumerated, the worst marginal within 0.05 of the exact one (measured 0.014) |
| a sweep is priced in operations | `macs_per_sweep == 2 * edges` and `cycles_per_sweep == macs / 64` for every graph in the report, with a four-neighbour lattice at two colour classes and a complete graph at sixty four |
| the gap is arithmetic | the announced chip's coupling updates per second recomputed from its own numbers, and the ratio to one of our fronts above a thousand |
| our side of the energy comparison is refused | the report carries no joules for our array, and says the power has never been measured, so the comparison stops at operations |

The prose assessment, the three candidate uses and the kill criteria are in
`docs/EXTERNAL_EXTROPIC.md`; the plan's decision is `docs/MASTER_PLAN.md` 11.10.

## The spike probe: event sparsity, priced in multiplies and in bits

`experiments/spike_probe.py` (`make spike-probe`) runs the shipped int8 network over the same four
hundred held out digits the hardware page reports, through the bit exact integer reference, and
counts what an event datapath could skip.

| claim | how it is checked |
| --- | --- |
| it is the product's workload | 400 held out indices from the page's own split, 98.75 % correct, bit exact, three array operands counted |
| the operands are sparse | every layer's non zero fraction between 0.3 and 0.7, and the multiply ratio above 1.5 (measured 1.76) |
| the bit accounting is the verdict | a coordinate per event lands between 0.9x and 1.05x (measured 1.00), the mask entropy floor above the gate (1.75), and the zeros needed to clear it between 50 % and 70 % (62 %) |
| the neighbour is calibration only | the tier B block carries the Gibbs ratios and says it is not the gate |
| the probe admits its own limit | the report states that activations are not spikes, so the necessary condition is measured and the sufficient one is not |

The verdict, and the correction that produced it, are in `docs/MASTER_PLAN.md` 11.3: the direction is
retired on this workload, and the earlier note proposing to borrow the sampler's workload for the gate
is withdrawn in the same section.

## The plan drawings: minified by not repeating attributes, verified at zero pixels

The nine `docs/plan_*.svg` floor plans are exported one `<rect>` per cell, sixty odd bytes each, and
were 1,528 KB of the tree, most of it `width="2" height="2"` and a `fill` written sixty thousand
times. `tools/svg_minify.py` (`make svg-check`) gives each distinct cell size an `id` in `<defs>` and
replaces runs of consecutive stroke free cells that share a fill and a size with `<use href>` inside
one `<g fill>`. Runs only, so paint order is untouched.

| claim | how it is checked |
| --- | --- |
| the drawing does not change | each file rendered before and after in Chromium and compared pixel by pixel; the first seven at 0 differing pixels, 1528 KB to 888 KB, and all nine now 3,500 KB to 1,940 KB |
| it is not a `path` rewrite | a rectangle and a path of the same coordinates rasterise differently, 1,801 pixels on `plan_zero_gate.svg`, one half pixel per mark, so the smaller path form was rejected rather than accepted as "the same" |
| the fix is not a hint | `shape-rendering="crispEdges"` made the difference larger (3,200 pixels on a synthetic case), so it is not used |
| the tool is idempotent | a second pass finds no plain cells left and returns the file byte for byte; the suite asserts this |
| no drawing grows without notice | every plan is under 1 MB and the nine together under 2.2 MB, both asserted in `tests/test_all.py`; the budget was raised from 400 KB when `plan_systolic_n4.svg` was drawn, because its size is its marks — 10,933 cells at about 60 bytes each — and shrinking the width does not move it (1,524 KB at 640 px, 1,506 KB at 380 px) |
| the film does not strobe on its own cuts | `tools/film_glitch.py` (`make film-glitch`) decodes the encoded film and flags any frame that leaves the brightness trend and returns inside one frame; the five cut flashes it found are gone, and the argument is `docs/research/cut-flash.md` |
| no number on the front page outlives its report | `python3 tools/check_readme.py` (`make readme-check`) recomputes 41 numbers from `reports/` and fails the suite when one disagrees; the brief that decided this is `docs/research/readme-freshness.md` |

## Generation 10: the size sweep, and the bus that ends it

`experiments/genesis_g10.py` (`make genesis-g10`) holds the arithmetic still, `M` MACs per tile, and
sweeps the array: `klen = M / N squared`, so a 2 by 2 at 1,024 taps and a 16 by 16 at 16 taps hold
the same work. The report is `reports/genesis/generation10.json`.

| claim | how it is checked |
| --- | --- |
| a fabric's rate is exactly `N squared x taps per cycle` | every row carries the rate it was priced at, and the mapped cells divided by it, so the comparison across sizes is arithmetic on measurements, not a model |
| the boundary is real and is a cube root | the description layer is asked for the shortest legal tile at 2, 4, 8, 16 and 32, and `M / N cubed` comes back 2.0 (burst) and 4.0 (wide) at every size, with the refusal recorded verbatim at each illegal point |
| the sweep is the product's arithmetic | the constant is 4,096 MACs, the shipped network's count for one image, quoted by `reports/spike_probe.json`; the other constants swept are a quarter and four times that |
| every built candidate is decided by its own bench at its own size | 14 candidates, 14 pass their generated bench, and each carries the interval its description promises (`latency_check` agrees on all 14) |
| the kill criterion is applied, not argued | zero candidates at or above the wide point's rate with fewer cells; the report computes that set rather than stating it |
| a point that could not be mapped is not a win | the 16 by 16 wide fabric passes its bench and dies inside `abc` on this machine's one gigabyte, and is recorded as not measured with the tail of the mapper's own log |
| the instrument is trusted only after it decided a long tile | the burst bench's fixed 4,000 cycle drain cap was replaced by a deadline derived from the candidate's tile; four candidates went from "seven tiles of eight" to pass |

The generation entry and the order table row are in `docs/MASTER_PLAN.md` 1h and 11.7.

The bench fix has one consequence that is checked rather than assumed: every stored candidate with a
generated bench was re-materialised and re-decided with today's emitter, and all 25 still pass, so the
stricter drain deadline did not turn a passing record into a failing one. The suite keeps that honest
from the other side, with its "every stored streaming bench is still what the emitter writes today"
check: an emitter change that is not followed by a re-decision fails the build.

The one artifact that had to be re-signed is the bundle for `ff1489f051f5`: its `bench_gen.sv` and
`sim.log` hashes are of a file that the fix rewrote, so the bundle was re-signed over the new bytes
and `genesis verify` passes on it. A bundle is a claim about the artifacts in `build/`, and when the
artifacts are regenerated by a corrected emitter the claim has to be made again rather than carried
over.

## Where the large artefacts live, and why two of them are gzipped

Two text artefacts are stored gzipped in the working tree rather than plain, following the same
rule the thermal frames and the PDN rails already follow: the bytes are kept, the redundancy in
them is not.

| file | plain | packed | reproduces with |
|---|---|---|---|
| `route.guide.gz` | 675 KB | **85 KB** | `gzip -dc route.guide.gz` — identical, sha256 `dc9807787d69…` |
| `reports/policy.json.gz` | 626 KB | **259 KB** | `gzip -dc reports/policy.json.gz` — identical, still parses as JSON |

`route.guide` is written by the router on every run, so the plain name is in `.gitignore`: a PnR
run in this tree would otherwise re-add 675 KB silently. `reports/policy.json` is the earlier
policy sweep, superseded by `reports/policy_reliability.json`, which is the one the front page
recomputes its two feasibility numbers from; the old file is kept because it is what the earlier
report was produced from, not because anything reads it — `grep` over `tools/`, `tests/`,
`experiments/` and the `Makefile` finds no reader.

Both were verified after packing the only way that matters: decompress and compare bytes, then
run the full suite, which still passes at 258 + 103 checks. Nothing in the repository reads either
path, so the suite passing is a check that the compression broke nothing, not a check that the
files are used.

The one deliberate non-optimisation: `chip/data/optdigits.tra` and `.tes` (808 KB together) could
be gzipped — `numpy.loadtxt` decompresses by filename — but they are the canonical UCI files under
the names every document here cites, and 590 KB is not worth renaming a data provenance.
