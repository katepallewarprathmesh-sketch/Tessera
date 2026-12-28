<div align="center">

# ⬢ Tessera

### A computer that reads handwriting one wavefront at a time

**An INT8 systolic accelerator, built from the pixel up, and every number measured**

[![tests](https://github.com/katepallewarprathmesh-sketch/Tessera/actions/workflows/tests.yml/badge.svg)](https://github.com/katepallewarprathmesh-sketch/Tessera/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-models%20%2B%20harness-3776ab)
![RTL](https://img.shields.io/badge/RTL-Verilog%20datapath-1f6feb)
![Simulated](https://img.shields.io/badge/Simulated-400%20held%20out%20digits-brightgreen)
![License](https://img.shields.io/badge/License-Apache%202.0-green)

**[Watch it work](https://tessera-psk12.vercel.app)** · draw a digit, follow what happens to it

</div>

---

## 🤔 What is this?

Tessera is a complete inference machine, not a drawing of one.

Sixty-four multipliers in an 8 by 8 grid. Two kilobytes of activation memory. A trained
convolutional network running through both, cycle by cycle, in your browser.

It answers one question properly: what does a digit cost, when the memory has to be memory you
could actually build?

**3,406 cycles** for eight digits. **98.75 %** correct on four hundred it never saw. Not one bit
of difference against a reference written separately from the hardware.

---

## 🎬 The journey of one digit

**1. It arrives.** Eight by eight pixels, one byte each, already integer. Floating point does not
survive past this line, and that is the whole promise: what the browser shows is what the silicon
computes.

**2. It lands.** The activation store hands eight values to eight lanes in a single cycle — sixteen
SRAM banks, one line a cycle in and one line a cycle out, verified bit exact against the register
file it replaced. Around it a controller is already a tile ahead, pulling weights and pixels in
before anyone asks.

**3. It flows.** The frame is poured in diagonally. By the time row three meets column three the
grid is full and sixty-four multiplies happen at once. A 3 by 3 convolution costs 22 cycles
instead of 576, the way a loom works rather than the way a core does.

**4. It stays.** Every cell owns one accumulator, one output pixel, and the partial sums never
leave the grid. When the last tap goes through, the answers are simply already there.

**5. It shrinks.** The requantiser hands those 32 bit sums back as bytes: dequantise, bias, ReLU,
rescale, saturate. Eight lanes, one stage, 432 cycles for the whole network.

**6. It repeats.** Two convolutions, ten logits, an argmax, a digit.

**3,406 cycles a batch of eight. 426 cycles a digit. 3.47 microseconds.**

---

## 📊 Results at a glance

| | What Tessera measures |
|:---:|---|
| 🔲 | **3,406 cycles** per batch of eight digits, **426** a digit, from simulation of the whole network |
| 🎯 | **98.75 %** on 400 held out digits, and **97.33 %** on the full 1,797 digit official split |
| ✅ | **Zero differences** against an independent integer reference, at all three layer boundaries |
| ⏱️ | **122.8 MHz** estimated clock, **3.47 µs** a digit, **288,432 digits** a second |
| 📐 | **0.530 mm²** of mapped logic, no IO, no placement, no routing |
| 🧱 | **24,576 bits** of streaming buffer, sixteen banks, double buffered, weights resident |
| ⚡ | **162.0 MHz** for the pipelined mesh, **1.26×** measured against the unpipelined one |
| 🧠 | **43.5 %** mean gain from the learned mapping engine on architectures it never trained on |

<sub>Cycle counts, accuracy and bit exactness come from simulation. Clock and area are estimates from mapped logic, labelled as estimates everywhere they appear. <a href="docs/RESULTS.md">Full dashboard</a> · <a href="docs/VERIFY.md">how to reproduce every row</a>.</sub>

---

## 🧱 The part nobody shows you

Every accelerator story stops at the mesh. The mesh is the easy part.

A grid that wants eight operands and eight results every cycle is a memory problem. The elegant
answer is a register file with sixteen ports. It is also a lie: two kilobytes of flip flops with
sixteen ports is 2.049 mm², more than the entire machine, and nothing a foundry would take.

So the store gets banked and the access pattern gets used instead. Eight lanes want eight
consecutive words. That is one line of one bank, so one 64 bit read serves all eight, and no lane
ever reads and writes the same bank in the same cycle.

The bill is 324 cycles. **3,406 buildable, against 3,082 for a store that cannot exist.**

That gap is the most interesting number in the repository, because it is what it costs to be real.

| | |
|---|---|
| 🧮 | **324 cycles** is the price of a memory a memory compiler would recognise |
| 📉 | **3.9×** the area saved, 2.049 mm² down to 0.530 mm² |
| ♻️ | **17.5 %** free from keeping weights resident on the build with no slack |
| 🧊 | **206 cycles** of cold start left, all of it in two tiles, which is phase 13 |

---

## 🔍 Three experiments that told the truth

| Experiment | What happened |
|---|---|
| 🔢 **Model against machine** | The cost model said 2,482 cycles. The machine said 3,406. Both numbers are here, with the accounting that connects them: 60 for a start pulse the model never billed, 540 for requantisation and hand-off, 324 for buildable memory. The simulated number is the one quoted. |
| 🧨 **Eight banks instead of sixteen** | Not slower, wrong. Conv2's lanes collide two at a time, and a collision returns stale data rather than stalling. Same cycles, same counters, **45 percentage points** of accuracy gone. The search now rejects that configuration before it is built. |
| ✂️ **2:4 structured pruning** | Removes **49.8 %** of the multiplies, drops accuracy from 98.75 to 94.50, saves **zero cycles**. Sparsity is a power mechanism in this design, not a cycle mechanism, and the experiment that says so is in the repository. |

---

## 🗺️ How it works

```mermaid
flowchart LR
    A["🖼️ 8 x 8 pixel frame<br/>int8"] --> B["🗄️ Activation store<br/>2 KB"]
    B --> C["🚚 Banked stream buffers<br/>16 banks, 24,576 bits"]
    C --> D["⬛ 8 x 8 mesh<br/>64 cells, int8 to int32"]
    D --> E["✂️ Requantiser<br/>8 lanes, int32 to int8"]
    E -->|"next layer"| B
    E --> F["🎯 Classifier<br/>argmax, one digit"]
```

**One cell does three things.** It forwards what arrives from the west one hop east, forwards what
arrives from the north one hop south, and adds their product to its accumulator. Sixty-four of
those on one clock is the entire machine.

---

## ⚡ The engine behind the schedule

The network is mapped by an engine, not typed in: a hardware cost model, four ways to search it,
a graph neural network that learns the search in about 1.3 ms instead of 12.5 seconds, and a
compiler that refuses illegal schedules.

| Workload | Default mapping | Learned policy | Gain |
|:--|--:|--:|--:|
| Digits | 3.500 | 2.352 | **+32.8 %** |
| ResNet18 | 2.732 | 1.931 | **+29.3 %** |
| MobileNetV2 (held out) | 3.500 | 1.748 | **+50.1 %** |
| Transformer block (held out) | 2.705 | 1.860 | **+31.2 %** |
| Attention only (held out) | 3.500 | 1.773 | **+49.3 %** |

Mean gain on architectures the policy never trained on: **43.5 %**, within 7.8 % of a full joint
search.

---

## 🚀 Try it

**You need:** Python 3.11+ and the free [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases).

```sh
git clone https://github.com/katepallewarprathmesh-sketch/Tessera.git
cd Tessera
pip install -r requirements.txt
export PATH="$HOME/.cache/eda/oss-cad-suite/bin:$PATH"

python3 tools/check_toolchain.py   # what this machine supports
make tests                         # the whole suite, about 30 seconds
make netbanked                     # the whole network on the shipped memory build
make p11                           # the joint area and timing point
```

Every target prints what it measured and writes it to `reports/`, so two runs can be compared
instead of remembered. `make help` lists them all.

<sub>A check that cannot run on your machine says so and moves on. Without the toolchain the suite still runs, and it tells you which tiers it skipped.</sub>

---

## 🗂️ Project map

```text
Tessera/
├── chip/rtl/       the datapath: mesh, memory system, controller, requantiser
├── chip/model/     trainer, quantiser, integer reference, weights, page builder
├── hardware/       cost models, simulation harnesses, synthesis, timing, PPA
├── optimizer/      tiling, dataflow choice, joint search, baselines
├── models/         workload IR, ONNX interchange, the policy network
├── training/       reward, distillation, dataset generation
├── compiler/       schedule emission, with a validator that refuses illegal ones
├── benchmarks/     the digit network plus ResNet18, MobileNetV2, Transformer
├── reports/        the JSON every run writes: cycles, cells, timing, area, accuracy
├── docs/           architecture, results, verification
├── *.html          the five public pages, single files, no external requests
└── sitekit/theme.py  the one design language those pages are written in
```

📚 **Go deeper:** [Architecture](docs/ARCHITECTURE.md) · [Results](docs/RESULTS.md) · [Verify it](docs/VERIFY.md) · [Live pages](https://tessera-psk12.vercel.app)

---

## 🚧 What comes next

- **Phase 13:** two lines per cycle, to halve the 206 cycles of cold start
- **Phase 15:** signoff, from a memory compiler and a placed and routed design

Everything above that line is built, simulated, synthesised, timed and checked. Everything below
it is the next two phases, written down where anyone can hold them to it.

---

<div align="center">

**Built by [Prathmesh Katepallewar](https://github.com/katepallewarprathmesh-sketch)**

⭐ *If Tessera helped you understand accelerators, give it a star*

</div>
