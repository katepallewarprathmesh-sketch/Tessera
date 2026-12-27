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

Three things are deliberately not claimed. Energy is modelled from 45 nm switching
figures, not extracted. Nothing in this engine has been through RTL simulation or
synthesis, because the toolchain is not installed here. And sparsity is a power
mechanism in the model, not a cycle mechanism, so it is not credited with speed.
`GAP_ANALYSIS.md` lists every such hole including the ones that weaken the story.

## What is in the box

| | |
|---|---|
| **index.html** | the demo. Live animating datapath, drawing pad, live evaluation lab |
| **design.html** | the deep dive. One tile, one wavefront at a time, with the RTL explained |
| **chip/model/** | the trainer, the quantiser, the exported weights, the cross check and the OOD eval |
| **chip/rtl/** | eight Verilog modules for the v2 datapath |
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
| inference | 54 tiles, **2,482 cycles**, 104,704 multiplies, **65.9 %** utilisation |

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
A layer takes 3N - 2 = 22 cycles instead of 64, and the three layers plus drains fit in 2,482
cycles. 44,925 of the multiplies are skipped because an operand was zero, which is 43 % of the work
the naive schedule would do.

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
- The Verilog is written and parse checked but has not been through a simulator or synthesis, since
  the build environment has no iverilog. Cycle counts come from the model, not from a gate level
  run.

## Licence

Apache 2.0, see LICENSE.
