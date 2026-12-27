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
| B learned sparsity aware execution | partial, model only | `training/reward_function.py`, see gap 7 |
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
| RTL validation of new mappings | **missing**, see gap 5 | none |
| measured silicon results | **not applicable**, no hardware | none |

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

## 10. What I would do next, in order

1. Install Yosys and Icarus in a persistent place, push the chosen mappings
   through RTL for the 8 by 8 array, and turn the largest remaining gap (5) into a
   measured tier. Without this, every claim stays analytical.
2. Implement accuracy aware structured pruning and retrain the digit network, so
   lever B has a real number with the accuracy cost attached.
3. Validate the MobileNetV2 shape table against a real ONNX export, since one of
   the two totals is currently wrong.
4. Run the policy across five seeds and report mean and spread.
5. Tighten the reference wording so no table mixes two different baselines.
