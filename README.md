<div align="center">

# ⬢ Tessera

### A computer that reads handwriting one wavefront at a time

**An INT8 systolic accelerator, built from the pixel up — mapped, routed, timed at three corners**

[![tests](https://github.com/katepallewarprathmesh-sketch/Tessera/actions/workflows/tests.yml/badge.svg)](https://github.com/katepallewarprathmesh-sketch/Tessera/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-models%20%2B%20harness-3776ab)
![RTL](https://img.shields.io/badge/RTL-Verilog%20datapath-1f6feb)
![Routed](https://img.shields.io/badge/Routed-9%20OpenROAD%20blocks-8957e5)
![Simulated](https://img.shields.io/badge/Simulated-400%20held%20out%20digits-brightgreen)
![License](https://img.shields.io/badge/License-Apache%202.0-green)

**[Watch it work](https://tessera-psk12.vercel.app)** · draw a digit, follow what happens to it

</div>

---

## 🤔 What is this?

Tessera is a complete INT8 inference machine, not a drawing of one. Sixty-four multipliers in an
8 by 8 grid. Two kilobytes of activation memory. A trained convolutional network running through
both, cycle by cycle.

It answers one question properly: **what does a digit cost, when the memory has to be memory you
could actually build, and the wires have to be wires that exist?**

**3,406 cycles** for eight digits. **98.75 %** correct on four hundred it never saw. **0
mismatches** against a reference written separately from the hardware. And, since phase 16, nine
of its blocks have real geometry: placement, a clock tree, routed metal, **0 DRC violations**.

The machine is not the interesting part any more. The interesting part is that every claim below
carries the tier of the run that produced it, and a tool checks that the number on this page is
still the number in the report.

---

## 📊 Results, and the tier of every number

| | what Tessera measures | number | tier |
|:---:|---|--:|---|
| 🔲 | cycles for a batch of eight digits | **3,406 cycles** | simulation of the whole network |
| ⏱️ | cycles for one digit | **426 cycles** | simulation |
| ⌛ | time to read one digit, at the clock the router closed | **5.07 µs** | route + simulation |
| 🎯 | accuracy on **400 held out digits** | **98.75 %** | simulation, bit exact against the integer reference |
| 🎯 | accuracy over the whole 1,797 digit set | **97.83 %** | integer reference, re-run on the current model |
| ✅ | differences against that reference | **0 mismatches** | simulation |
| 📐 | mapped logic area, shipped build | **0.530 mm²** | synthesis |
| 🧱 | streaming buffer, sixteen banks, double buffered | **24,576 bits** | synthesis |
| ⚡ | mesh clock after pipelining | **162.0 MHz** | synthesis + this project's timing pass |
| 🏗️ | blocks with a routed DEF | **9 of 10 blocks** | OpenROAD place, clock tree, route |
| 🏗️ | standard cells across those blocks | **23,381 cells** | route |
| 🏗️ | routed area | **196,242 µm²** | route |
| 🏗️ | design rule violations | **0 DRC violations** | route |
| 🧩 | the probe: cells / area / die side | **3,388 cells**, **30,941 µm²**, **280.34 µm** | route |
| 🕰️ | the probe's clock, router estimate | **84.0 MHz** | route |
| 🕰️ | the probe at three corners, RC extracted from the wires | **90.8 / 39.9 / 163.4 MHz** | routed STA, tt / ss / ff |
| 📉 | what the slow corner costs, median over the nine | **2.15×** | routed STA |
| 📡 | antenna violations left on the routed probe | **5 antenna violations** | route, reported not rounded down |
| 🔌 | power on the routed probe, measured pin activity | **1.81 mW** | STA with activity |
| 🔋 | tap cells in the power grid | **970 tap cells** | route, grid checked |
| 🧾 | netlists that match their RTL, 1,000 cycles each | **9 of 9 routed netlists**, **9,000 cycles** | gate level simulation |
| 🧪 | probe configurations over its command interface | **7 of 7 configurations** | RTL simulation |
| 🗺️ | routing plans, one drawing per block | **9 plans** | rendered from the DEFs |

<sub>Every number above is recomputed from `reports/` by `python3 tools/check_readme.py`, which
`make tests` runs. If a report moves, this page fails a check instead of quietly going stale. The
tool proves the number; the prose still needs a reader. <a href="docs/RESULTS.md">Full dashboard</a> ·
<a href="docs/VERIFY.md">how to reproduce every row</a>.</sub>

---

## 🧱 The part nobody shows you

Every accelerator story stops at the mesh. The mesh is the easy part.

A grid that wants eight operands and eight results every cycle is a memory problem. The elegant
answer is a register file with sixteen ports. It is also a lie: that store is **2.049 mm²** of
flip flops, four times the entire machine, and nothing a foundry would take.

So the store gets banked, and the access pattern gets used instead. Eight lanes want eight
consecutive words, which is one line of one bank, so one 64 bit read serves all eight. Hazards are
resolved by banking so that a lane never reads and writes the same bank in the same cycle.

The bill for being buildable is **324 cycles**: **3,406 cycles** against **3,082 cycles** for a
store that cannot exist. That gap is the most interesting number in the repository, because it is
what it costs to be real.

In phase 16 that store stopped being an argument and became geometry: sixteen macro models, 970
tap cells of supply grid, a routed DEF, extracted parasitics and a fitted clock.

---

## 🔍 Four experiments that told the truth

| Experiment | What happened |
|---|---|
| 🔢 **Model against machine** | The cost model said 2,482 cycles. The machine said 3,406. Both numbers are here, with the accounting that connects them: 60 for a start pulse the model never billed, 540 for requantisation and hand-off, 324 for buildable memory. The simulated number is the one quoted. |
| 🧨 **Eight banks instead of sixteen** | Not slower, wrong. Conv2's lanes collide two at a time, and a collision returns stale data rather than stalling. Same cycles, same counters, **45 percentage points** of accuracy gone. The search now rejects that configuration before it is built. |
| ✂️ **2:4 structured pruning** | Removes **49.8 %** of the multiplies, drops accuracy from 98.75 to 94.50, saves **zero cycles**. Sparsity is a power mechanism here, not a cycle mechanism. |
| 📡 **The antenna rule** | The routed probe reported clean. Then the flow was asked the fab's own question — are any of these 3,513 nets long enough, compared with the gate they touch, to charge up during plasma etch? **5 antenna violations** across `clk_i`, `busy_o` and `cmd[0..2]`. Three diodes were inserted automatically; five nets still need a fix. The report says five, not zero. |

An experiment that is allowed to come back negative is worth more than a claim: the two lanes a
cycle fill was built, measured **254 fill cycles** and **0 net cycles** saved, and shipped as a
measurement rather than as a feature — the **206 stall cycles** it cannot touch are dependency
waits, not bandwidth waits.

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
those on one clock is the entire machine. The deeper description — the wavefront, the skew, the
requantiser, the store — is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## 🏗️ From netlist to geometry

For most of this project the chip was a sum of standard cells: no placement, no routing, no clock
tree. Phase 16 asked OpenROAD to do the real thing, and then asked the tools for their own verdict
instead of trusting the flow.

| stage | what it produces | what it caught |
|---|---|---|
| synthesis | a mapped netlist per block | — |
| placement | legal rows, 46 % utilisation on the probe | cells that did not fit the die they were given |
| clock tree | one propagated clock, no derived clocks | a divided clock that equivalence had already flagged |
| global route | a congestion picture and an antenna picture | **5 antenna violations** |
| antenna repair | diodes at nets that charge up | 3 inserted, 5 left |
| detailed route | wires with real geometry | **0 DRC violations** across nine blocks |
| RC extraction | `spef` from the wires themselves | an estimate that came out 8 % low |
| corner STA | tt, ss, ff with one clock tree | **2.15×** median spread between tt and ss |

The probe is the block that matters: **3,388 cells** in **280.34 µm** square, **30,941 µm²** of
routed area, closing at **84.0 MHz** in the router's own estimate and at **90.8 / 39.9 / 163.4 MHz**
when the wires are extracted and the corners are asked separately. It is a real address on a real
grid, not a demonstration.

Two facts deserve to be printed next to each other: the estimate was 84 MHz, the measurement is
90.8 MHz typical, and **39.9 MHz slow**. Anyone who quotes only the typical number is quoting the
best corner.

---

## 🧪 The probe: a block that asks a fabrication question

The probe is deliberately the least interesting hardware in the repository — an 8 by 8 mesh, a
command interface and a known-answer test — and it exists to be checked against silicon one day:

- it answers at seven fixed addresses behind an 8 bit command bus, so a tester with a bench supply
  can drive it by hand;
- it carries its own CRC: the pattern `0x39` over a frame of known bytes, so a wrong answer says
  *where* it went wrong and not only that it did;
- it reports `cyc_total` and `cyc_drain`, so the pre-registered prediction in
  [`reports/bl_probe.json`](reports/bl_probe.json) can be compared with what a die does;
- all **7 of 7 configurations** pass in simulation, including the case where its internal clock
  monitor has to agree with the pin clock;
- its routed netlist matches its RTL over **9,000 cycles** with **0 mismatches**.

That is what "no tapeout, ever" means here: the die is designed, documented and priced, and never
bought. [docs/TAPEOUT.md](docs/TAPEOUT.md) keeps the ledger of which submission gates this
repository can answer for free and which need money or a person.

---

## ⚡ The engine behind the schedule

The network is mapped by an engine, not typed in: a hardware cost model, four ways to search it, a
graph neural network that learns the search, and a compiler that refuses illegal schedules.

The honest headline is about the mask, not the model. The learned policy proposes schedules that
are occasionally illegal; a feasibility mask takes it from **95 %** to **100 %** in a 40 episode,
five seed sweep, and the replay of real measurements could **not** separate it from a greedy
baseline — that negative result is in the repository next to the positive ones, and the held-out
gain table lives in [RESULTS.md](docs/RESULTS.md) where its analysis can be read.

---

## 🚀 Try it

**You need:** Python 3.11+ and the free [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases).
Place and route additionally wants OpenROAD and the sky130A PDK; without them the suite reports
which tiers it skipped instead of failing.

```sh
git clone https://github.com/katepallewarprathmesh-sketch/Tessera.git
cd Tessera
pip install -r requirements.txt
export PATH="$HOME/.cache/eda/oss-cad-suite/bin:$PATH"

python3 tools/check_toolchain.py   # what this machine supports
make tests                         # the whole suite, under a minute and a half
make readme-check                  # is the front page still true?
make netbanked                     # the whole network on the shipped memory build
make pnr                           # place, clock and route the blocks
```

Every target prints what it measured and writes it to `reports/`, so two runs can be compared
instead of remembered. `make help` lists them all.

---

## 🗂️ Project map

```text
Tessera/
├── chip/rtl/        the datapath: mesh, memory system, controller, requantiser
├── chip/probe/      the submission candidate: command interface, CRC, tile probe
├── chip/model/      trainer, quantiser, integer reference, weights, page builder
├── hardware/        cost models, simulation harnesses, synthesis, timing, PPA
├── optimizer/       tiling, dataflow choice, joint search, baselines
├── models/          workload IR, ONNX interchange, the policy network
├── training/        reward, distillation, dataset generation
├── compiler/        schedule emission, with a validator that refuses illegal ones
├── benchmarks/      the digit network plus ResNet18, MobileNetV2, Transformer
├── physical/        the PnR flow, liberty filter, DEF renderer, PDN script
├── experiments/     one script per phase, each writing one report
├── tools/           checkers: site, readme, workspace, toolchain, SVG minifier
├── tests/           the suite, incl. the antenna, budget and freshness checks
├── reports/         the JSON every run writes: cycles, cells, timing, area, accuracy
├── docs/            architecture, results, verification, tapeout ledger
├── .claude/skills/  the three workflows this repository is run by
└── *.html           the five public pages, single files, no external requests
```

📚 **Go deeper:** [Architecture](docs/ARCHITECTURE.md) · [Results](docs/RESULTS.md) ·
[Verify it](docs/VERIFY.md) · [Tapeout ledger](docs/TAPEOUT.md) · [Design principles](docs/design-principles.md) ·
[Project goals](docs/project-goals.md) · [Live pages](https://tessera-psk12.vercel.app)

---

## ⚖️ How decisions get made here

Three written skills run this repository, so that a decision made in a hurry can be audited later:

- **[Design principles](docs/design-principles.md)** — ten rules that each reject a realistic
  alternative, with the case that produced them.
- **[Project goals](docs/project-goals.md)** — how the whole project and each subsystem is measured,
  including the gates it cannot pass for free.
- **[Research](docs/research/)** — every new idea runs as a pre-registered experiment: a falsifiable
  hypothesis, a spike log, a decision brief, and no implementation until the brief is read.

---

## 🧭 Six questions this flow answers on its own

A design is only as finished as the questions it can answer without a purchase order. Every one of
these is answered here, by a tool, with a number attached, and the report is in the repository.

| question | answer |
|:--|:--|
| Can the routed block be driven from a bench with no datasheet? | Yes: an 8 bit command bus, a pin clock, a clock monitor and a CRC known-answer test — **7 of 7 configurations** pass, including the one where the monitor has to agree with the pin |
| Does the routed netlist still compute what the RTL computes? | **9 of 9 routed netlists**, **9,000 cycles**, **0 mismatches** against their RTL, every output every edge |
| Is the store a memory a compiler would recognise? | Yes: 16 banks, one read and one write port each, 512 lines swept lane by lane with **0 mismatches** — and what it costs to be buildable is published beside it (**324 cycles**) |
| Does the design have power distribution? | **970 tap cells**, met1 rails, met4/met5 straps, every standard-cell power pin connected, `check_power_grid` clean, and the artifact is shipped not described |
| Does it meet the fab's antenna rule? | Asked, and answered with a count: **5 antenna violations** on 3,513 nets after 3 diodes were inserted |
| Can it be built at all, and for what? | Priced from mapped area, not guessed: **4 tiles at €280–320** for the probe at N=2 |

Everything that stands between this design and a tapeout is written down as a **gate with a state**
in [docs/TAPEOUT.md](docs/TAPEOUT.md) — nine of them, each with the measurement that would close it and
the reason it is open. Nothing in this repository is presented as silicon, and nothing in it is
presented as finished: it is presented as measured.

---

<div align="center">

**Built by [Prathmesh Katepallewar](https://github.com/katepallewarprathmesh-sketch)**

⭐ *If Tessera helped you understand accelerators, give it a star*

</div>
