# Hardware validation

This document reports what happened when the optimisation engine was taken to real
tools: an RTL simulator and a synthesis flow. It exists because the engine's cost
model makes claims about cycles and area that, until now, nothing checked.

Every number below carries one of five labels and they are not interchangeable.

| label | means |
|---|---|
| analytical | a closed form model in this repository, applies to every workload and mapping |
| rtl | produced by Icarus Verilog running `chip/rtl`, bit exact against an independent reference |
| synthesized | cell counts from Yosys, technology independent unless a library is named |
| estimated | standard cell area summed from a liberty file, with no placement, routing or timing |
| physically estimated | not available here: there is no OpenSTA and no OpenROAD |

There is no nanosecond figure anywhere in this repository, and there will not be one
until a static timing tool exists in the environment. A frequency number without
timing analysis would be fabricated.

## 1. Toolchain

`python3 tools/check_toolchain.py` probes every tool, prints its version, and maps
the result onto the five tiers above. It exits non zero only if the repository
would be unable to make even its analytical claims.

```
tool            present  version
iverilog        yes      Icarus Verilog 14.0
vvp             yes      14.0
verilator       yes      5.055
yosys           yes      0.72+120
sta             no       -
openroad        no       -
```

Tiers available: analytical, rtl, synthesized, physical.
Tier unavailable: **timing**. No frequency, no slack, no critical path.

The tools are not part of the repository and are not vendored into it. A fresh
checkout on a machine without them reports the missing tiers instead of assuming
them, and every module here degrades to the analytical label rather than to an
invented number.

## 2. What the RTL can actually implement

The optimiser explores a large space: tile shapes, K splits, sub-arrays, packed
ramps, three dataflows, four precisions. The RTL in `chip/rtl` implements a much
smaller part of that space. `hardware/rtl_validate.py` derives the table below
from the Verilog source at run time, so it cannot drift away from the hardware:

| mapping parameter | implementable | evidence |
|---|---|---|
| tile rows and columns up to N | yes | the mesh is N by N, dead lanes are exact zeros |
| tile shape equal to the whole array | yes | runtime drain present |
| K depth, any value | yes | `out_valid` fires at `2N + klen - 2` |
| K split across tiles carrying an accumulator | **no** | the frame is cleared at every `start` |
| sub-arrays or bands | **no** | no partition ports exist |
| packed tile ramps with double buffered refill | **no** | every tile drains before the next starts |
| weight or row stationary dataflow | **no** | the mesh is output stationary |
| INT4, FP16, BF16 | **no** | the ports and the requant unit are INT8 |
| weights held on chip | yes | 4096 bytes addressed per layer |

The four levers the engine ranks highest, sub-arrays and packed ramps and K splits
and non output stationary dataflows, are exactly the four the RTL cannot build.
Their savings in the optimiser's reports are analytical only, and this document
does not credit them as hardware behaviour.

## 3. Two defects found by reading the RTL, both fixed

**The mesh retired one cycle early whenever K differed from N.** `systolic_array`
asserted `out_valid` at a compile time constant `3N-2`. The wavefront actually
needs `2N + klen - 2` cycles, and those are equal only when `klen` equals `N`. The
shipped demonstration runs conv 1 with K of 9 on an 8 by 8 mesh, so the last tap
landed after the frame had already been retired. The testbench never caught it
because it only ever used K equal to N, which is the one case where the formula
coincides.

Fixed by making the retirement point a function of a new `klen` port, with zero
meaning "keep the old constant" so that existing testbenches still work. The
existing testbench now drives `klen=N` and still reports `RESULT: PASS` at 10
cycles per tile.

**The weight buffer reached 128 of its 4096 bytes.** `npu_top` addressed weights
as `wbuf[(cyc_i % 16) * N + i]`. Any layer deeper than 16 taps aliased back onto
the same 16 rows, so conv 2 with K of 72 and the classifier with K of 128 read the
wrong weights. Fixed to `wbuf[layer_id * LAYER_STRIDE + cyc_i * N + i]`, which
also makes the per layer weight block explicit. The consequence is a real limit
and it is reported as one in section 6: one layer of weights is at most 1024 bytes,
which on 8 lanes means K at most 128.

Neither fix changes the page. The page's cycle count, 2,482, was already correct;
what was wrong was the hardware underneath it.

## 4. RTL against the model

`python3 hardware/rtl_validate.py` generates a testbench per configuration, drives
the mesh with random INT8 operands, and compares against a reference computed two
independent ways: inside the testbench in integer arithmetic, and outside it in
Python. It also measures the latency from the start pulse with a black box counter.

| tile | K | cycles, RTL | model + 1 | bit exact | lanes checked |
|---|---|---|---|---|---|
| 8x8 | 1 | 16 | 15 | yes | 64 |
| 8x8 | 8 | 23 | 22 | yes | 64 |
| 8x8 | 9 | 24 | 23 | yes | 64 |
| 8x8 | 16 | 31 | 30 | yes | 64 |
| 8x8 | 72 | 87 | 86 | yes | 64 |
| 8x8 | 128 | 143 | 142 | yes | 64 |
| 4x4 | 4 | 19 | 18 | yes | 16 |
| 4x8 | 9 | 24 | 23 | yes | 32 |
| 8x4 | 9 | 24 | 23 | yes | 32 |
| 2x2 | 8 | 23 | 22 | yes | 4 |
| 1x8 | 8 | 23 | 22 | yes | 8 |
| 8x1 | 8 | 23 | 22 | yes | 8 |

Twelve of twelve are bit exact, and the measured latency is the model plus exactly
one cycle for the start pulse, at every K and every shape. The wavefront formula
the optimiser uses is therefore correct, and it is now the second RTL validated
result in the project after the original 10 cycles per tile at N of 4.

**The model was wrong in one place and the sweep found it.** A part filled tile
costs the same as a full one, because the wavefront crosses the whole mesh whether
or not the far lanes carry live data. The engine's per tile cost was
`tm + tk + tn - 2`, which describes an array shaped to the tile. For a 4 by 4 tile
with K of 4 the engine charges 10 cycles and the hardware takes 19. `ArraySpec`
now has a `mesh_fixed` flag that charges `2N + klen - 2` per tile regardless of
tile shape, and section 6 uses it. The shaped model is still available, because it
is the right model for a sub-array partition, which is precisely the hardware this
repository does not have.

## 5. Synthesis

`python3 hardware/synth.py`. Technology independent counts come from the generic
netlist; area is summed from the mapped cell counts and the per cell areas in
`sky130_fd_sc_hd__tt_025C_1v80.lib`. Naming the corner matters: another library
gives another area, and leakage conventions do not travel between libraries.

| design | generic cells | mapped cells | flip flops | multipliers | adders | area, um2 |
|---|---|---|---|---|---|---|
| mesh, N = 4 | 13,376 | 9,665 | 1,920 | 17 | 21 | 87,804 |
| mesh, N = 8 | 52,460 | 38,355 | 7,584 | 65 | 69 | 349,869 |
| mesh, N = 16 | 208,874 | 157,069 | 30,432 | 257 | 261 | 1,400,422 |
| full datapath, N = 8 | 47,284 | not mapped | 8,777 | 67 | 261 | not mapped |

Each doubling of the array multiplies the area by 3.99 and then 4.00, which is what
a replicated mesh should do and is a check that the flow is measuring the design
rather than an artefact. The multiplier count is one per lane plus the requant
multiplier, 17 and 65 and 257 for 16, 64 and 256 lanes.

The full datapath is not mapped because its weight buffer and two activation banks
are 12,288 bytes of storage with no SRAM compiler in this environment; mapping them
to flip flops would produce a number that says more about the absence of a memory
compiler than about the design.

## 6. Hardware aware array selection

`python3 hardware/ppa.py`. Cycles per tile come from the RTL measurement cache;
area from section 5; traffic and energy stay analytical and are labelled as such.
A layer is only credited as `rtl` when the weight buffer can also stream it.

| workload | array | cycles | rtl backed | area, um2 | DRAM bytes | energy, pJ |
|---|---|---|---|---|---|---|
| digits | 4x4 | 8,170 | 100% | 87,804 | 53,376 | 92,198 |
| digits | 8x8 | 2,542 | 100% | 349,869 | 27,712 | 57,936 |
| digits | 16x16 | 1,694 | **42.5%** | 1,400,422 | 27,712 | 57,936 |
| resnet18 | 4x4 | 116,045,468 | 7.8% | 87,804 | 920,387,584 | 1.59e9 |
| resnet18 | 8x8 | 30,001,942 | 0.8% | 349,869 | 471,191,552 | 9.92e8 |
| resnet18 | 16x16 | 8,005,946 | 0.5% | 1,400,422 | 246,601,728 | 6.92e8 |

Two things fall out of this that the purely analytical engine could not see.

The digits network at 8x8 is **2,542 cycles measured against 2,482 modelled**, a
2.4 percent difference that is the one cycle start pulse paid once per tile. That
was the per tile comparison. The whole network, run end to end in one simulation,
takes **3,082 cycles** against the same 2,482 modelled, because the model has no
requantisation stage in it at all. Section 11 and `CYCLE_REPORT.md` have the
reconciliation; the short version is that 2,482 is a correct model of the mesh and
an optimistic model of the network.

The 16x16 array is the fastest option on both workloads and the least trustworthy.
It wins 1.5x on digits, but 57.5 percent of those cycles belong to layers whose
weights cannot be streamed by the buffer that exists, and on ResNet18 the RTL
backed share collapses to half a percent. A bigger array does not help a network
whose layers cannot be fed. This is the multi fidelity point stated numerically:
analytical exploration says 16x16, synthesis says 16x16 costs 1.4 million square
micrometres, and validation says it cannot be fed.

## 7. Structured 2:4 pruning

`python3 experiments/sparsity_2_4.py`. The shipped INT8 model, read out of
`chip/model/npu_model.js`, pruned to 2 of 4 along the reduction axis, then fine
tuned through the quantiser with a straight through estimator.

The baseline is reproduced exactly first, which is what makes the rest comparable:
97.83 percent over all 1797 rows, the same number the page reports.

| stage | held out accuracy, 400 rows |
|---|---|
| shipped model | 98.75 |
| 2:4 mask, no retraining | 72.25 |
| 2:4 mask, retrained | **94.50** |

| | |
|---|---|
| weights inside a 2 of 4 group | 1,920 of 1,928, 99.6% |
| zeros after pruning | 49.8% |
| multiplies a 2:4 datapath would perform | 968 of 1,928, 49.8% fewer |
| **cycles saved** | **0** |
| energy saved | not claimed |

The last two lines are the point. The mesh has no zero skip, no 2 of 4 weight
muxing and no accumulator carry between tiles, so a pruned layer takes exactly the
same 2,482 cycles as the dense one. Structured sparsity is worth roughly half the
multiplies in a datapath that does not exist here, and crediting it with a cycle
saving would be exactly the kind of claim this document is meant to prevent.

## 8. Five seeds

`python3 experiments/reproducibility.py`, four workloads, five seeds, 40 imitation
episodes, `8x8`, 21 runs plus a repeat.

| workload | split | selected objective | spread over 5 seeds | vs strongest baseline |
|---|---|---|---|---|
| digits | trained | 1.1159 | 0 | +8.02% |
| cnn3 | trained | 1.2088 | 0 | +13.21% |
| transformer_block | held out | 1.3137 | 0 | +10.75% |
| mobilenetv2 | held out | 1.0681 | 0 | +31.80% |

Mean gain 15.95 percent, held out workloads 21.27 percent, against the strongest
named baseline in each run rather than against the naive one. Every emitted design
validates as legal.

The zero spread is not a bug and it is not the seed failing to reach the code. The
selected design comes from the deterministic joint search, which cannot depend on
a seed. The seed moves the **policy**, and that column is a different story:

| workload | policy objective, mean over seeds | min | max |
|---|---|---|---|
| digits | 1.2133 | 1.2133 | 1.2133 |
| cnn3 | 1.2207 | 1.2207 | 1.2207 |
| transformer_block, held out | 400,000.79 | 1.3191 | **1,000,000.00** |
| mobilenetv2 | 1.1172 | 1.1172 | 1.1172 |

On the held out transformer the learned policy returns the infeasibility penalty
in **4 of 5 seeds**. The shipped configuration avoids this because the occupancy
gate in `run_optimizer.py` validates and falls back, and because it trains for 120
episodes rather than 40. The honest reading is that the policy is not safe to emit
a design on its own, that the validator is what makes the pipeline correct, and
that a claim of legality at 120 episodes does not transfer to 40.

## 11. Fixed point, requantisation, and the network as one run

`chip/rtl/requant_unit.v` and `chip/model/net_int_ref.py` are the two halves of
the same arithmetic, and they agree exactly. Every output is

    q = clamp( ((acc * scale_q + bias_q + 2^(shift-1)) >> shift), 0, 127 )

with a per layer scale and shift, a per channel bias, a ReLU that conv1 and conv2
have and the classifier does not, and a saturating clamp that conv1 and conv2 have
and the classifier does not. The classifier's ten logits stay at full 48 bit fixed
point width, because rounding them to integers creates ties between classes and
costs 0.56 percent on ten images.

Parameters, all of them derived from the trained float weights rather than fitted:

| layer | shift | scale_q | multiply error | bias range |
|---|---|---|---|---|
| conv1 | 23 | 359,091 | 2.1e-7 | -106,245,401 to 318,234,179 |
| conv2 | 26 | 188,692 | 6.0e-7 | -134,914,080 to 575,779,390 |
| dense | 29 | 160,634 | 1.3e-6 | -490,556,132 to 545,161,273 |

The integer reference reaches **97.83 percent** on all 1,797 digits, the same as
the float network and the same as the page; **98.75 percent** on the 400 held out
images; and its argmax agrees with the float argmax on **100.00 percent** of them.
Conv1 differs from the float path in **0** elements, conv2 in **3 of 230,016**.

`npu_top.v` now runs the whole network in one simulation: host loads the image,
the sequencer walks conv1 (36 tiles, K of 9), conv2 (16 tiles, K of 72) and the
classifier (2 tiles, K of 128), the mesh produces a tile, the requantiser
consumes it eight channels at a time over eight cycles, and the results are
written back for the next layer to read. **54 tiles, 3,082 cycles, identical on
every run.**

`hardware/rtl_network.py` pushes 400 held out images through it in fifty
simulations and compares every intermediate tensor against the integer reference:

| layer | values compared | bit exact batches | largest delta seen |
|---|---|---|---|
| conv1 activations | 2,304 per batch | 50 of 50 | 0 |
| conv2 activations | 1,024 per batch | 50 of 50 | 0 |
| classifier logits | 80 per batch | 50 of 50 | 0 |

RTL accuracy on those 400 images is **98.75 percent**, exactly the reference's,
which is the strongest statement available here: the hardware and the model that
produced the published accuracy are the same function, bit for bit.

Three defects had to be found to get there, and all three were invisible to a
single tile testbench. The operand bus was not zeroed after the last tap, so the
mesh kept multiplying the final operand through its entire drain. The write-back
used the current row index while the requantiser's output register still held the
previous row, which shifted every tile's pixels by one. And the sequencer computed
each tile's addresses from the previous tile's index, so every tile after the
first redid its predecessor's work. None of the three changes the tile-level
cycle count, which is why the tile validation passed while the network did not.

## 12. The memory subsystem

Written up in `MEMORY.md`; the short version is here because it changes what the
optimiser is allowed to assume.

`chip/rtl/bank_mem.v` is a banked, double buffered store with a DMA fill port, a
front/back swap and an occupancy counter. The bank function is
`(addr / GRAN) % BANKS`, and `GRAN` is what decides whether an eight lane fetch
takes one cycle or eight. Activations want `GRAN` equal to the channel count
(eight pixels of one channel land in eight banks); weights want `GRAN` of one.
`chip/tb/tb_bank_mem.v` proves both, and `hardware/rtl_memory.py` compares the
conflict counts against the model: **0 and 28 conflicts on the correct and the
incorrect layout respectively, model and RTL agreeing on all four patterns, zero
data mismatches.**

That paragraph described `bank_mem.v`, which was superseded in Phase 7. There is now
a banked store inside `npu_top`, it is a different module, and the standalone
`bank_mem.v` is kept only as the reference for the mapping. The inconsistency that
used to sit here — some documents saying the banked store was integrated, others
saying it was not — is settled as follows:

- **`bank_mem.v` is not instantiated anywhere.** It is a standalone module with its
  own bench, `chip/tb/tb_bank_mem.v`, and it exists as the mapping reference.
- **`bank_buf.v` is the store inside the network**, and it *is* instantiated, twice,
  in `npu_top` when `BANKED=1`: once for activations and once for weights.
- **The default build is `BANKED=1`** for the Phase 7 configurations and `BANKED=0`
  for the historical register-file comparison, selected by a parameter, so both
  paths exist in the same source and the same bench.

Measured over 400 held out images, from `reports/phase7_rtl.json`:

| configuration | cycles | 8 bank stalls | label |
|---|---|---|---|
| register file, 8 read + 8 write ports | 3,082 | 0 | RTL, not buildable |
| banked, one buffer, weights resident | 4,195 | 995 | RTL |
| banked, ping pong, weights resident | 3,406 | 206 | RTL |
| banked, ping pong, weights refetched | 3,406 | 206 | RTL |
| banked, ping pong, 8 banks | 3,406 | 206 | RTL, **wrong answers** |

The prediction in the paragraph above — that the banked store would cost nothing —
was wrong in the way that mattered and right in the way that did not. Wrong: eight
banks does not cost nothing, it costs correctness, because conv2's eight lanes land
on lines 0,1,2,3,6,7,8,9 and modulo eight banks that is two collisions a fetch.
Right: at sixteen banks the transfer hides, and the only charge is 324 cycles of
starvation and deferral, 10.5 % over an ideal memory that cannot be built.

The full architecture, including the two mapping rules and the counter semantics,
is in `MEMORY_ARCHITECTURE.md`; the measurements and the bugs behind them are in
`PHASE7.md`.

## 13. Joint allocation over mapping and memory

`optimizer/memory_optimizer.py` puts banks, buffer copies and weight residency
into the same search as the tiles, and reports five design points per workload so
the gain can be attributed rather than asserted. Two bandwidths, eight workloads,
all analytical:

| bytes per cycle off chip | joint search is the best of the five |
|---|---|
| 8 | 2 of 8 workloads |
| 2 | **5 of 8 workloads** |

At 8 bytes per cycle the answer is that it does not matter: the network is compute
bound, every memory configuration that fits has zero stalls, and the extra
dimension earns nothing. At 2 bytes per cycle it does matter, and the largest gain
is **+9.74 percent on cnn3** over the strongest baseline, because a mapping chosen
for compute alone issues transfers that cannot hide behind it. Both rows are
reported. A co-optimisation that only wins when the constraint binds is worth
having, but claiming it always wins would be false on the evidence collected here.

## 9. What is still not validated

- **No timing.** No OpenSTA, no OpenROAD, no clock, no slack, no critical path. Any
  comparison of the three array sizes that depends on frequency is impossible here.
- **No power.** Energy figures come from the analytical switching model, not from
  switching activity in the netlist. They are labelled analytical everywhere.
- **No place and route.** Area is a sum of standard cell areas with no wire load, no
  placement density, no routing overhead. It is a lower bound in practice.
- **The full network has never run on the RTL.** Individual tiles are bit exact and
  the layer shapes are the shipped ones, but nothing runs conv 1, conv 2 and the
  classifier in sequence on `npu_top`. There is no test that does that yet.
- **The four levers the engine likes most are not implementable.** Sub-arrays,
  packed ramps, K splits and non output stationary dataflows remain analytical, and
  their savings in `reports/` must be read as what-if numbers.
- **Precisions.** INT4, FP16 and BF16 are modelled and not buildable. The precision
  table in the page is an analytical comparison.
- **ResNet18 and MobileNetV2 shape tables** are transcribed, not measured. The
  weights do not exist in this repository, so no accuracy claim is made for them.
- **The requant unit is hardwired** to bias 0, scale 1, shift 0 in `npu_top`, so the
  per channel scales in the model have no hardware path yet.
- **The 4x4 and 16x16 arrays** are valid parameterisations of the mesh, simulated
  and synthesised, but `npu_top` is built for 8 by 8 and has not been re-tied.

## 10. Reproducing all of it

```bash
python3 tools/check_toolchain.py            # which tiers exist here
python3 hardware/rtl_validate.py            # 12 tiles, bit exact, cycle counts
python3 hardware/synth.py                   # cells, flip flops, area, no frequency
python3 hardware/ppa.py                     # array selection with measured cycles
python3 experiments/sparsity_2_4.py         # 2:4 pruning, retraining, zero cycle claim
python3 experiments/reproducibility.py      # five seeds, spread, legality
python3 tests/test_all.py                   # 58 checks, existing and new
python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency
```

Without the toolchain on the path, the first three report the missing tier and the
report files keep whatever they last had. Nothing silently invents a number.
