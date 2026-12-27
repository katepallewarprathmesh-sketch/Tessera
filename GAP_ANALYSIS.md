# Gap analysis

A section by section audit of the brief against what this repository now
contains, written to be read by someone who wants to find the holes rather than
the summary. Every row says what is real, what is modelled, and what is missing.

Run order: `python3 tests/test_all.py` then
`python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency`.

---

## 1. Status against the brief

| brief section | status | where |
| --- | --- | --- |
| A adaptive MAC allocation | implemented | `hardware/cycle_simulator.py`, `optimizer/mac_optimizer.py` |
| B learned sparsity aware execution | measured accuracy, zero cycle claim | `experiments/sparsity_2_4.py`, see gap 7 |
| C predictive data reuse | implemented as residency policy | `Policy.resident`, `hardware/memory_model.py` |
| D self learning execution policy | implemented, with one negative result | `models/policy_network.py`, `training/train_agent.py` |
| GNN workload encoder | implemented in numpy with checked gradients | `models/graph_encoder.py` |
| RL policy | clipped surrogate written out directly, no PPO library | `models/policy_network.py` |
| hardware simulator | implemented, tied to the shipped RTL numbers | `hardware/cycle_simulator.py` |
| multi objective and Pareto | implemented | `training/reward_function.py`, `optimizer/mapping_optimizer.py` |
| cross layer discovery | implemented | `optimizer/cross_layer_optimizer.py` |
| configurable array, dataflow, tile, precision | implemented in the model | `hardware/cycle_simulator.py` |
| four system comparison | implemented | `optimizer/baselines.py`, `training/train_agent.py` |
| benchmark suite | implemented as shape tables | `benchmarks/` |
| ONNX parsing | implemented and round trip tested | `models/workload_parser.py` |
| mapping generation and validation | implemented | `compiler/` |
| RTL validation of new mappings | **done for every implementable parameter** | `hardware/rtl_validate.py`, `HARDWARE.md` |
| measured silicon results | **not applicable**, no hardware | none |
| synthesis, cell counts, area | done, no timing | `hardware/synth.py`, `reports/synthesis.json` |
| hardware aware array choice | done, with the feed limit priced in | `hardware/ppa.py` |
| five seed reproducibility | done, with an honest zero spread explained | `experiments/reproducibility.py` |

---

## 2. The simulator is tied to one real thing

`fixed_cost` on the digit workload reproduces the numbers the Tessera page
computes live: 2,482 cycles, 104,704 multiplies, and the per layer split of 828,
1,376 and 278. That check is the first one in `tests/test_all.py`. Everything
else in the project is priced relative to a mapping that is now anchored to
something that runs.

What this does not give you: cycle accuracy for any configuration that has not
been built. The model is a wavefront closed form, not an RTL simulation. In the
closed form a tile costs `tm + tk + tn - 2`, which is correct for an
output stationary array with single pass K, and which was checked against the
RTL for exactly one configuration.

## 3. Dependency gaps, and what replaced them

| brief asked for | available here | what was done |
| --- | --- | --- |
| PyTorch | not installed, 2 GB | numpy, gradients derived by hand |
| PyTorch Geometric | not installed | two round message passing in `models/graph_encoder.py` |
| Stable-Baselines3 PPO | not installed | clipped surrogate in `models/policy_network.py` |
| ONNX | installed during this work | real parser, and an exporter so the path is testable |
| iverilog, verilator, yosys | **not installed in this sandbox** | nothing, this is the largest gap, see 5 |
| scikit-learn | installed | real Gaussian process for the Bayesian baseline |

The hand written gradients are not trusted on faith: `gradient_check_policy`
compares them to finite differences and the test fails if the worst relative
error exceeds 1e-4. It currently reads 2.1e-06. This matters because a sign error
in that path produces a policy that trains on noise and still prints plausible
numbers.

## 4. Data gaps

- Benchmarks are shape tables derived from the published architectures, not
  downloaded checkpoints. For cost this is sufficient, because cost depends only
  on M, K and N. For accuracy it is not sufficient, and nothing here claims to
  have evaluated a ResNet.
- ResNet18 is validated: 1,814 MMAC computed against a published 1.82 GMAC.
- MobileNetV2 is **not** validated: 209 MMAC computed against a commonly quoted
  300 MMAC. The block table used is the published inverted residual table, so the
  derivation is auditable, but one of the two numbers is wrong and this document
  does not pretend to know which.
- No weights anywhere except the digit network, so "accuracy preserved" cannot be
  tested on the large workloads at all.

## 5. RTL and silicon gaps, the big ones

- The only array with RTL is 8 by 8 INT8 (`chip/rtl/npu_top.v`). The 16 by 16 and
  32 by 32 rows in `optimizer/mac_optimizer.py` are priced, and the table says
  `rtl: no` next to them. They are studies, not designs.
- Icarus Verilog and Yosys are not present in this environment, so no mapping
  produced here has been pushed back through RTL simulation. The RTL that exists
  was validated earlier in the project against the same 2,482 cycle figure, which
  is why that number is load bearing.
- No timing. There is no OpenSTA or OpenROAD, so no frequency, and therefore no
  time in nanoseconds anywhere in this project. Only cycles.
- Energy is modelled from 45 nm switching figures scaled by width. It is not
  extracted, not synthesised, and not measured. Every energy number printed says
  so in the report header. The three node synthesis work from earlier in the
  project gives area and leakage at 130, 45 and 7 nm for the baseline netlist, and
  those numbers are not used to price the new mappings because the new mappings
  have no netlist.

## 6. What the cross layer optimisation actually proves

It reduces traffic by 10 percent on ResNet18 at 16 by 16, and 18.6 percent on the
same workload at 8 by 8, by keeping intermediate tensors on chip. The fusion is
legal in the model when the producer tile and consumer tile fit the 32 KB
scratchpad together. There is no fused RTL, so this is a scheduling result and a
buffer sizing result, not a demonstration that a fused datapath works. The
validator refuses a plan whose fused edges are not adjacent in the schedule,
which is the one structural failure that would silently corrupt data.

## 7. Sparsity is the weakest of the four levers

- The model has no sparse execution mode. Zero valued multiplies cost the same
  cycles as any other, because the wavefront length is set by operand travel.
- The existing zero gate in the RTL (41,801 of 104,704 multiplies clock gated,
  39.9 percent) is a power mechanism and is not credited with any cycle saving
  here. Crediting it would be the easiest way to make this section look better and
  it would be wrong.
- Structured 2 of 4 needs pruning and retraining. The exported weights are dense
  (0.0 to 0.9 percent zeros), so there is nothing to exploit today. The ceiling if
  2 of 4 held accuracy is about a third of the baseline cycles, and that number is
  in `chip/opt/OPT.md` labelled unproven, because it is.
- Accuracy aware pruning is not implemented at all. That is the single largest
  missing capability relative to lever B in the brief.

## 8. The learned policy: one negative result and one positive one

Negative, and reported rather than hidden: the clipped policy gradient update
never improved on the distilled policy at the budgets tried. In every experiment
the update either did nothing (the policy was saturated after imitation, so the
ratio was 1.000) or degraded it sharply, at first by a large margin. The cause
found was the value target: with the infeasibility penalty at 1e6, a regression
head trained on `-objective` receives targets of order 1e5 and corrupts the
encoder the policy shares. After clipping the target the degradation stopped, but
so did all the learning. `train()` therefore keeps a fine tuning update only if it
improves the mean objective on a validation slice of the training set, and
reports how many updates were accepted and rejected. On the shipped run the
accepted count is zero, and the policy that ships is the imitation stage.

Positive: imitation of the joint cross layer optimiser produces a policy that
reaches a mean of 43.5 percent better than the mapping that exists today on three
architectures it never saw, and comes within 7.8 percent of the full joint search
while costing 1.3 ms against 12.5 s. That is the honest version of "learned
mapping": it is a distilled optimiser, not a system that discovered tiling from
scratch.

## 9. Smaller honesty items

- The single seed policy is what gets shipped. There is no variance study across
  seeds, so the 43.5 percent figure has no error bar.
- The preference between "today's mapping" and the analytical tiling as the
  reference is decided by feasibility: on a 32 KB scratchpad the shipped fixed
  mapping cannot hold a reduction of 3,072, so the transformer rows score against
  the analytical baseline instead. The report says which reference was used but
  the tables mix the two, and a reader can be misled by a gain of 100 percent if
  they do not notice. That wording should be tightened before any publication.
- Greedy evaluation is used at test time and sampling during training. The gap
  between them is not measured.
- `models/workload_parser.from_onnx` requires the onnx package. It raises a clear
  error if missing rather than degrading, which is acceptable for a tool but not
  for a library.
- No CI. The tests are a script you run.

## 9b. What the hardware validation changed

The upgrade is written up in full in `HARDWARE.md`. The short version, because it
revises several claims made earlier in this document:

**Two RTL defects were found and fixed.** The mesh retired at a constant `3N-2`,
which is only correct when K equals N, so conv 1 with K of 9 lost its last tap. The
weight buffer was addressed `(cyc_i % 16) * N + i` and reached 128 of its 4096
bytes, so any layer deeper than 16 taps read the wrong weights. Neither was caught
by the existing testbench, which only ever used K equal to N.

**The wavefront formula is now RTL validated.** Twelve configurations, every one
bit exact, latency equal to the model plus one cycle for the start pulse.

**The per tile cost model was wrong for part filled tiles.** The engine charged
`tm + tk + tn - 2`, which assumes an array shaped to the tile. The hardware takes
`2N + klen - 2` because the wavefront crosses the whole mesh either way: a 4 by 4
tile with K of 4 costs 19 cycles, not 10. `ArraySpec.mesh_fixed` now models this.

**Four of the four levers the engine ranks highest are not implementable.** Sub
arrays, packed ramps, K splits and non output stationary dataflows have no RTL.
Their savings remain analytical and are now labelled as such in every report.

**The bigger array is not the better design.** 16x16 is 1.5x faster on digits, but
57.5 percent of those cycles belong to layers whose weights cannot be streamed by a
1024 byte per layer buffer, and on ResNet18 the RTL backed share is 0.5 percent.
Synthesis puts 16x16 at 1.4 million square micrometres against 87,804 for 4x4.

**Structured 2:4 pruning costs 4.25 accuracy points and saves no cycles.** 94.50
against 98.75 on the held out split, with 49.8 percent fewer multiplies in a
datapath that does not exist. That is the honest state of lever B.

**The policy was not safe on unseen workloads, and now is.** Five seeds, 40
episodes, and on the held out transformer it returned the infeasibility penalty in
4 of 5 seeds. The cause was representational rather than a matter of tuning: the
action space contains schedules the hardware cannot run and nothing told the policy
which ones they were. `optimizer/safe_policy.py` masks the illegal actions out of
the distribution, re-validates the finished mapping, and falls back to a legal
coordinate descent if validation fails. Over five seeds, four scratchpad sizes and
all eight workloads (`experiments/policy_reliability.py`):

| runtime | feasible at 32 KB | feasible at 2 KB |
|---|---|---|
| policy only | 95.0 % | 82.9 % |
| masked | **100 %** | **100 %** |
| masked + validator | **100 %** | **100 %** |

The validator took zero fallbacks in 155 runs, so the mask is doing the work and
the validator is defence in depth. On the held out workloads at 2 KB the masked
policy is feasible on 15 of 15 runs where the unmasked one manages 9 of 15.

**At 2 KB one layer of cnn3 has no legal mapping at all.** Not "a bad one": 1728
actions evaluated, none fits. That is reported as an unbuildable layer rather than
papered over with a substituted action, because a workload that cannot be built is
a different fact from a workload that was optimised badly.

**The whole network is now bit exact in RTL.** Input to conv 1 to conv 2 to the
classifier, one simulation, 400 held out images, every intermediate tensor
compared against the integer reference: zero differences anywhere, 98.75 percent,
identical to the model. That closes the largest functional gap this document had.

---

## 10. What I would do next, in order

0. **Pipeline the mesh.** Its accumulate chain through eight rows of PEs sets the clock at
   128 MHz, which the Phase 9 pass now measures. One register halfway costs 54 cycles of
   latency on 3,406 and would roughly halve the path. This is the largest remaining lever
   and it is now first on the list, ahead of everything about memory.
0b. **A memory compiler.** The buffers are macro instances with no extracted area, access
   time or power. The logic around them is measured; the memory itself is a placeholder.
0c. **Power, anywhere.** Nothing in this repository measures it.
0d. **Two starvation levers, priced and not built.** 1.4 % and 2.9 %, see
   `PHASE10_STARVATION.md`. No report claims them.
1. Get a static timing tool into the environment. **Partly worked around in Phase 9** with
   `hardware/sta.py`, which is validated but has no wire delay and no signoff corners. Everything else on this list is
   smaller. Without OpenSTA there is no frequency, no slack and no critical path,
   and the three array sizes can only be compared on cycles and area.
2. ~~Wire the banked store into `npu_top`.~~ **Closed in Phase 7, and it did not go
   the way this document predicted.** The store is in the datapath: `bank_buf.v`,
   instantiated twice, measured over 400 held out images at 3,406 cycles against
   3,082 for the unbuildable register file. The model's prediction that it would cost
   no cycles was wrong by 324 cycles, and its assumption that eight banks would do was
   wrong by 45 percentage points of accuracy. See `PHASE7.md`.
3. Validate the MobileNetV2 shape table against a real ONNX export, since one of
   the two totals is currently wrong.
4. ~~Re-synthesise the new blocks.~~ **Partly closed in Phase 7.** `bank_buf` and
   `dma_ctrl` are synthesised to sky130 HD (`reports/phase7_synthesis.json`), but
   `bank_buf`'s storage is built as flip flops because Yosys infers no memory for a
   byte selected read, so the buffer area is an upper bound; `requant_unit` and
   `act_mem` still have no area of their own. The table in `HARDWARE.md` still
   describes the older RTL for those two.
5. Tighten the reference wording so no table mixes two different baselines.

Items that were on this list and are now closed: the whole network running in one
simulation with every layer bit exact against the integer reference, a memory
subsystem whose model is checked against its hardware, feasible action selection
on unseen workloads, RTL validation of the chosen mappings (section 4 of `HARDWARE.md`, twelve tiles bit exact), structured pruning
with retraining and an accuracy cost attached (section 7), five seeds with mean and
spread (section 8), and synthesis with a named library (section 5).
