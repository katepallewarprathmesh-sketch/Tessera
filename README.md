# Tessera

**A two layer convolutional network running in INT8 on an 8 by 8 systolic array you can watch, tile
by tile, in the browser.**

Tessera is not a diagram of an accelerator. It is the accelerator: 54 multiplier tiles, a skew
network, a zero gate and a requantiser, all modelled cycle by cycle, running a real trained digit
classifier on real handwritten digits. You can draw a digit and watch it flow through the silicon.

Live: **https://tessera-psk12.vercel.app** (production) and **https://tessera-git-main-psk12.vercel.app** (always the tip of `main`)

> Deployment Protection: if the URL asks you to log in to Vercel, turn off Vercel Authentication under Project Settings, Deployment Protection. The site is static, there is nothing to protect.

---

## The optimisation engine

The repository also contains a workload adaptive optimisation engine: a hardware
cost model, four ways to search it, a graph neural network policy that learns to
reproduce the search, and a compiler that emits and validates the result.

    python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency
    python3 tests/test_all.py

| directory | what it holds |
| --- | --- |
| **hardware/** | the cycle, memory and energy models every number comes from |
| **models/** | workload IR, ONNX import and export, the GNN encoder, the policy |
| **optimizer/** | analytical tiling, dataflow choice, joint search, baselines, cross layer |
| **environment/** | the episode interface the policy and the baselines share |
| **training/** | reward, distillation, guarded policy gradient, dataset generation |
| **compiler/** | mapping and schedule emission, and a validator that refuses illegal ones |
| **benchmarks/** | the digit network plus ResNet18, MobileNetV2, Transformer and GEMM shapes |

Results from the shipped run, on the 8 by 8 array the RTL actually implements:

| workload | today's mapping | learned policy | gain | joint search |
| --- | --- | --- | --- | --- |
| digits | 3.500 | 2.352 | +32.8 percent | 1.962 |
| ResNet18 | 2.732 | 1.931 | +29.3 percent | 1.913 |
| MobileNetV2 (held out) | 3.500 | 1.748 | +50.1 percent | 1.508 |
| Transformer block (held out) | 2.705 | 1.860 | +31.2 percent | 1.839 |
| attention only (held out) | 3.500 | 1.773 | +49.3 percent | 1.701 |

Mean improvement on architectures the policy never trained on is 43.5 percent,
and it comes within 7.8 percent of the full joint search while costing about
1.3 ms instead of 12.5 s.

Two things are still deliberately not claimed. Energy is modelled from 45 nm
switching figures, not extracted. And sparsity is a power mechanism in the model,
not a cycle mechanism, so it is not credited with speed, which the pruning
experiment below confirms with a number rather than an assertion.

The engine now goes further than the model: the mappings that can run on the RTL
are pushed through a simulator and a synthesis flow, and everything that cannot is
labelled analytical rather than dressed up as measured. See the next section and
`HARDWARE.md`.

## Hardware validation

The optimiser explores far more than the hardware implements, so the first job was
to establish which is which, from the Verilog rather than from hope.

| mapping parameter | implementable |
| --- | --- |
| tile shape and K depth, on the whole mesh | yes |
| K split across tiles carrying an accumulator | no |
| sub arrays or bands | no |
| packed tile ramps with double buffering | no |
| weight or row stationary dataflow | no |
| INT4, FP16, BF16 | no |

Twelve tile configurations, from K of 1 to K of 128 and from a 1 by 8 tile to a
full 8 by 8, are **bit exact against an independent integer reference**, and the
measured latency is the wavefront formula plus exactly one cycle for the start
pulse. Two RTL defects were found on the way and fixed: the mesh retired one cycle
early whenever K differed from N, which lost the last tap of conv 1, and the weight
buffer could only reach 128 of its 4096 bytes.

Synthesis, mapped onto `sky130_fd_sc_hd__tt_025C_1v80`, with no placement, no
routing and no timing:

| design | cells | flip flops | multipliers | area, um2 |
| --- | --- | --- | --- | --- |
| mesh, 4 by 4 | 9,665 | 1,920 | 17 | 87,804 |
| mesh, 8 by 8 | 38,355 | 7,584 | 65 | 349,869 |
| mesh, 16 by 16 | 157,069 | 30,432 | 257 | 1,400,422 |

The most useful result is a negative one. The 16 by 16 array is 1.5x faster than
the 8 by 8 on the digit network, and 57.5 percent of those cycles belong to layers
whose weights cannot be streamed by the buffer that exists. On ResNet18 the RTL
backed share falls to half a percent. Bigger arrays do not help networks that
cannot be fed, and the analytical model alone could not see that.

    python3 tools/check_toolchain.py     # which tiers this machine supports
    python3 hardware/rtl_validate.py     # tiles, bit exact, cycle counts
    python3 hardware/synth.py            # cells and area, no frequency
    python3 hardware/ppa.py              # array choice from measured cycles
    python3 hardware/phase7_rtl.py       # six memory architectures, 400 images each
    python3 hardware/phase7_calibrate.py # model against measured, stage by stage
    python3 hardware/phase7_synth.py     # cells and area of the new memory logic
    python3 optimizer/memory_policy7.py  # the memory search and its feasibility masks

### Phase 7: the memory system, integrated

The array now fetches its operands from two banked streaming buffers filled by a DMA
that runs one tile ahead, and the whole network has been re-measured over 400 held out
images. Everything below is RTL simulation; nothing is inferred from a model.

| configuration | cycles | bit exact | accuracy |
| --- | --- | --- | --- |
| register file, 8 read + 8 write ports — **not buildable** | 3,082 | yes | 98.75 % |
| banked, one buffer per stream | 5,082 | yes | 98.75 % |
| banked, one buffer, weights left resident | 4,195 | yes | 98.75 % |
| banked, ping pong (the conventional build) | 3,406 | yes | 98.75 % |
| **banked, ping pong, weights resident (the policy's choice)** | **3,406** | yes | 98.75 % |
| banked, ping pong, 8 banks | 3,406 | **no** | **53.25 %** |

Three results worth the words. **A realisable memory system costs 10.5 %**, 324 cycles,
against an ideal sixteen port store that cannot be built — every one of those cycles is
a counted stall at a layer boundary. **Weight residency is a free 17.5 %** on the build
that has no slack, because every tile of a layer reads the same weight block and it only
has to cross the interface once. And **eight banks is not slower, it is wrong**: conv2's
eight lanes land on lines 0,1,2,3,6,7,8,9, which modulo eight banks is two collisions a
fetch, and in this design a collision returns stale data rather than stalling. Same
cycle count, same counters, 45 percentage points of accuracy gone. The policy now
refuses that configuration before it is built.

There is still **no frequency and no power**: Yosys's built in `sta` accepts no liberty
argument, reports every mapped sky130 cell as unrecognised, and finds no timing paths,
and there is no OpenSTA here. No cycle count in this repository has ever been turned
into a time.

`MEMORY_ARCHITECTURE.md` is the design, `PHASE7.md` is the measurements and the eight
bugs behind them, `OPTIMIZATION_RESULTS.md` is the configuration comparison and the
masked out candidates.

### Phases 7.1 to 11: memory that is memory, and a clock

| phase | what was done | result |
| --- | --- | --- |
| 7.1 | reproducibility: a fresh clone must pass the suite, the same run must give the same counters, every commit authored by the owner | 12 checks, all pass |
| 8 | the streaming buffers rebuilt from single port SRAM macros with no storage flops | buffer logic **1.586 mm² → 0.098 mm²**, network still **3,406 cycles, bit exact**, equivalence proven lane by lane |
| 9 | no OpenSTA here, so a Liberty driven timing pass was written and validated four ways | mesh **128 MHz**, memory **123 MHz**, one closure iteration on the buffer's arbitration (84 → 123 MHz) |
| 10 | the 206 starvation cycles located per tile | **all of it is two tiles**: conv2's first, 75 cycles; dense's first, 131. Two levers priced, neither implemented |
| 11 | joint PPA on measured columns | one Pareto winner: macro build, ping pong, resident weights — 3,406 cycles, 0.530 mm², 3.47 µs an image |

The honest limits are in the phase documents and repeated here because they matter: the
frequency is **not signoff** (ideal clock, no wire delay, one corner), the memory has **no
macro area or access time** because there is no memory compiler on this machine, **power is
not measured anywhere**, and of the two starvation levers **neither is built**. `ROADMAP.md`
is the status table with the next four things in order.

Two experiments sit alongside it. **Structured 2:4 pruning** takes the shipped
digit model from 98.75 to 94.50 percent on the held out split while removing 49.8
percent of the multiplies, and saves **zero cycles**, because the mesh has no zero
skip and no 2 of 4 weight muxing. **Five seed reproducibility** reports a mean gain
of 15.95 percent against the strongest baseline, 21.27 percent on held out
workloads, and shows the learned policy emitting an infeasible mapping on the held
out transformer in 4 of 5 seeds unless the validator catches it.

`GAP_ANALYSIS.md` lists every remaining hole including the ones that weaken the
story, and `HARDWARE.md` states what is measured, what is modelled and what is
missing.

## What is in the box

| | |
|---|---|
| **index.html** | the demo. Live animating datapath, drawing pad, live evaluation lab |
| **design.html** | the deep dive. One tile, one wavefront at a time, with the RTL explained |
| **chip/model/** | the trainer, the quantiser, the exported weights, the cross check and the OOD eval |
| **chip/rtl/** | ten Verilog modules for the v2 datapath, including the banked streaming buffers and the tile prefetcher |
| **chip/tb/** | testbench for the array |

Both pages are single self contained HTML files with no external requests. Every number on them is
computed live by the model running in the page, not typed in by hand.

## The network

    input 8x8 (INT8, 0..16)  ->  conv 3x3, 8 kernels, ReLU  ->  conv 3x3x8, 8 kernels, ReLU  ->  dense 128 -> 10

Trained on 1,500 handwritten digits, evaluated on 297 that were never trained on. Weights, biases and
the two activation scales are all integer.

Trained on the official training file (3,823 digits), tested on the official test file (1,797 digits,
written by different people, zero shared rows).

| metric | value |
|---|---|
| float32 accuracy | 96.72 % on 1,797 held out digits |
| INT8 accuracy | **97.33 %** on 1,797 held out scans, trained on the scans plus 9,000 drawn glyphs |
| browser engine vs Python | same answer and confidence on **all 1,797**, verified by `chip/tools/check_page.py` |
| drawn digits | a 1 reads as 1 in **18 of 18** variants and brush weights, 28 of 30 glyphs overall |
| stamping | identical output whether a stroke is sampled 4 times or 120 |
| shift +1 px | 95.16 % |
| rotate +8 deg | 95.44 % |
| rotate +16 deg | 87.76 % |
| thinner strokes | 96.44 % |
| sensor noise | 92.38 % |
| MNIST, out of distribution | 47.5 % raw, **67.8 %** after normalisation |
| inference | 54 tiles, 104,704 multiplies, **3,082 cycles measured in RTL** (2,482 modelled), **53.1 %** utilisation |
| RTL against the reference | 400 held out images, conv 1, conv 2 and the logits **bit exact**, 98.75 % — the same as the model |

**Read this before quoting a number.** An earlier version of this project reported 99.3 %. That was
trained and tested on a random split of a single 1,797 digit pool, so the same writers appeared on
both sides, and 3,823 real digits from the same source sat unused. Using the official cross writer
split gives **97.33 %**. The older figure was optimism, not skill. Five fold cross validation inside
one writer pool reports 98.0 % for the same reason. 97.33 % is the number to trust for handwriting by
someone the model has never met, and it is what the site now shows.

## Why drawing a 1 used to give you a 7

It was never a recognition bug. The training scans are size normalised, centred on their centre of
mass, then averaged down to 8 by 8 with 16 grey levels. The old pad drew hard pixels wherever the
pointer happened to be, so a quick vertical stroke sat off centre, got clipped, and read as a 7.

The pad now reproduces the training pipeline exactly:

1. soft round stamps accumulate into a 32 by 32 floating point ink field,
2. the ink is cropped to its bounding box, scaled to fill the frame, centred on its centre of mass,
3. the result is averaged in 4 by 4 blocks into 8 by 8 at 16 grey levels.

A small tile next to the pad shows the 8 by 8 the chip actually receives, so you can see the
normalisation happen. All ten digits read correctly with thin, medium and thick brushes, and that
check is part of the regression harness.

## The hardware

Each tile holds a weight and passes the activation to its right neighbour and the partial sum down.
A layer takes 3N - 2 = 22 cycles instead of 64, and the analytical model puts the three layers plus
drains at 2,482 cycles. The network as actually built in RTL takes **3,082**: the difference is
requantisation, which the model did not have. `CYCLE_REPORT.md` reconciles the two, cycle by cycle,
and does not pretend the smaller number is the real one.

| version | cycles | utilisation |
|---|---|---|
| v1 peak picker | 3,168 | 22 % |
| **v2 output stationary mesh** | **2,482** | **65.9 %** |

## Verify it yourself

```bash
cd chip
make check          # bit exact cross check against the Python reference
python3 tools/check_page.py   # the full verification: 1,797 digits, strips, drawing
python3 model/crossval.py     # 5 fold cross validation inside one writer pool (~15 min)
python3 model/eval_mnist.py   # out of distribution check, needs the MNIST data
python3 model/build_page.py   # regenerate index.html from the template
```

`chip/model/npu_model.js` carries the weights and the 297 held out digits, so the harness runs with
no downloads. See `chip/data/GET_DATA.md` for the optional MNIST set.

## Honest limitations

- 1,500 training digits is small. Cross validation spread is 2.3 points, which is sampling noise,
  not a modelling error. More data is the fix, not a bigger network: a second conv layer without
  augmentation overfit to 96.97 %.
- It degrades outside its distribution. On MNIST, a different handwriting source, it scores 47.5 %
  raw. Most of that gap is preprocessing: cropping, scaling and centring first lifts it to 67.8 %.
- 1,797 held out digits is a better test than 297, but it is still one dataset. Digits 4, 7 and 9 are
  the weakest classes (91.7 %, 93.9 %, 92.8 %) and 4 read as 9 is the single most common mistake.
- The Verilog has now been simulated and synthesised, but only a tile at a time. Twelve tile
  configurations are bit exact in Icarus Verilog and the wavefront latency is confirmed to the
  cycle. The whole network, conv 1 then conv 2 then the classifier, has still never run on
  `npu_top` in sequence, and there are no gate level cycle counts.
- There is no static timing tool on the machine this was built on, so no frequency, no slack and
  no critical path is reported anywhere. Area is a sum of standard cell areas with no placement
  or routing, which makes it a lower bound.
- The weight buffer holds one layer of at most 1024 bytes, so on 8 lanes a layer can be at most
  128 taps deep. Conv 1, conv 2 and the classifier all fit; ResNet18 and MobileNetV2 do not, and
  their hardware numbers are model only.
- Four of the optimiser's levers, sub arrays, packed tile ramps, K splits and non output stationary
  dataflows, are priced by the model and cannot be built from this RTL.

## Licence

Apache 2.0, see LICENSE.

## The website

Three pages: `index.html` (the demo and drawing pad), `design.html` (the chip deep dive) and
`silicon.html` (the hardware after phase 11 — architecture, results dashboard, phase timeline,
limits and roadmap). `index.html` is built from `chip/model/npu-1.template.html`; edit the
template and run `python3 chip/model/build_page.py`. `make site` checks links, the verified
numbers, the honesty labels and the Vercel build command; `make sitebrowser` does the same
through a real headless Chromium. `SITE.md` has the details.

## Workspace

The project is expected to fit in a 128 MB, 10,000 file workspace. `make space` measures
it the way the snapshot does and exits non-zero when it is over budget; `WORKSPACE.md`
records what was removed to get there and why each removal was safe. Current: **9.2 MB,
208 files**.

