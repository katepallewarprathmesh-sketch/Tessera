# Tessera

**An INT8 neural network accelerator you can watch run.** Sixty-four multiply-accumulate cells in
an 8 by 8 mesh, a banked memory system that feeds them, and a trained convolutional network
running through both — cycle accurate, bit exact, and drawn live in your browser.

Draw a digit. Watch eight pixels of it slide through the mesh as a wavefront. Read the answer.

**Live: [tessera-psk12.vercel.app](https://tessera-psk12.vercel.app)**

| | | |
| --- | --- | --- |
| **3,406** cycles per batch of eight digits | **98.75 %** on 400 held out digits, bit exact | **122.8 MHz** estimated clock |
| **0.530 mm²** mapped logic, no IO | **288,432** digits per second | **66 %** mesh utilisation |

Every one of those numbers is produced by running the design, and each is labelled by what
produced it. [docs/RESULTS.md](docs/RESULTS.md) has the full dashboard and the basis behind every
row.

---

## What this is

A systolic array is the block at the centre of every tensor core: a grid of tiny arithmetic cells
where operands flow from neighbour to neighbour and partial sums stay put. Tessera is a complete
one, wrapped around a real trained network, end to end — pixel frame to activation store to mesh
to requantiser to classifier — in a design that is simulated, synthesised, timed and measured.

Most array projects stop at the mesh. The mesh is the easy part. The hard part is feeding a
64-cell grid that wants eight operands and eight results every single cycle, from memory that can
only do one thing at a time. Tessera solves that with banking and line addressing, and it pays the
real price for it in cycles rather than pretending the price does not exist: **3,406 cycles for
the buildable design, against 3,082 for a sixteen port store that cannot be built**, with the
difference counted stall by stall.

Three things make the project worth a read:

1. **The numbers are measured, not modelled.** A pure integer reference implementation, written
   independently of the hardware, agrees with the hardware on all 1,797 held out digits.
2. **The memory is memory.** The streaming buffers are single ported SRAM — 24,576 bits of it —
   not a register file pretending to be a memory, and the area figure reflects that.
3. **The schedule is generated.** A cost model, a search, a learned policy and a compiler map the
   network onto the array. The same engine maps ResNet18 and MobileNetV2 at 43.5 % mean gain over
   the default mapping on architectures it never trained on.

---

## See it work

| page | what it shows |
| --- | --- |
| **[index.html](https://tessera-psk12.vercel.app/)** | the demo: draw a digit, watch it quantise, tile and flow through the mesh, and read the live evaluation lab |
| **[design.html](https://tessera-psk12.vercel.app/design.html)** | the deep dive: one wavefront, one cell, one cycle at a time, with the arithmetic explained |
| **[silicon.html](https://tessera-psk12.vercel.app/silicon.html)** | the machine: architecture, the results dashboard, area and timing, and what comes next |

All three are single self contained HTML files with no external requests. The numbers on them are
computed live by the model running in the page — nothing is typed in by hand.

---

## The machine

```
   8 x 8 pixel frame, int8
            |
            v
   activation store (2 KB)  <---- requantiser, 8 lanes, int32 -> int8
            |                 |
            v                 |
   banked stream buffers -----+     16 banks x 64 bit lines, double buffered,
   24,576 bits                      weights resident, DMA one tile ahead
            |
            v
   8 x 8 systolic mesh              64 cells, int8 x int8 -> int32,
   operands east and south          partial sums stay in the cell
            |
            v
   classifier, argmax -> one digit
```

An 8 by 8 mesh holds a 64 tap frame, so a 3 by 3 convolution costs 22 cycles instead of 576.
Streaming all nine taps behind one deep accumulator rather than padding them to a whole tile is
what takes the shipped network from 3,168 cycles to 2,482 on the model, and 3,406 in the real
build. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) walks through every block and every one of
those decisions.

---

## The numbers

| metric | value | basis |
| --- | --- | --- |
| cycles per batch of 8 digits | 3,406 | simulation |
| clock | 122.8 MHz | timing estimate |
| time per digit | 3.47 µs | timing estimate |
| area | 0.530 mm² | synthesis estimate |
| streaming buffer storage | 24,576 bits | synthesis estimate |
| accuracy, 400 held out digits | 98.75 % | simulation, bit exact |
| accuracy, full 1,797 digit split | 97.33 % | integer reference |
| multiplies per batch | 104,704 | analytical |

Every figure names its own basis — `simulation`, `integer reference`, `synthesis estimate`,
`timing estimate` or `analytical` — and none of them are interchangeable.
[docs/RESULTS.md](docs/RESULTS.md) has the full set, the cycle budget, all six memory
configurations measured over 400 digits each, the timing table and a scope section that says
exactly what each kind of number covers.

---

## The network

```
8 x 8 int8  ->  conv 3 x 3, 8 kernels, ReLU  ->  conv 3 x 3 x 8, 8 kernels, ReLU  ->  dense 128 -> 10
```

Trained on the official 3,823 digit training split, tested on the official 1,797 digit test split
written by different people. Weights, biases and both activation scales are integers, so the
whole inference is integer and the hardware can be checked against a reference answer beat for
beat rather than within a tolerance.

| | |
| --- | --- |
| float32 | 96.72 % |
| INT8 | **97.33 %** on 1,797 held out digits |
| hardware vs integer reference | identical on all 1,797 |
| drawn digits | a 1 reads as 1 in 18 of 18 variants |
| shift, rotation, thin strokes, sensor noise | 87.8 % to 96.4 % |
| different handwriting source | 47.5 % raw, 67.8 % after normalisation |

---

## The mapping engine

The array is 8 by 8, so every mapping the engine proposes is one the hardware can actually run.
The engine prices each one with a hardware cost model, improves it by analytical tiling, dataflow
choice, joint search and cross layer search, distils the whole search into a graph neural network
policy that runs in about 1.3 ms instead of 12.5 s, and validates what the compiler emits.

| workload | default mapping | learned policy | gain |
| --- | --- | --- | --- |
| digits | 3.500 | 2.352 | +32.8 % |
| ResNet18 | 2.732 | 1.931 | +29.3 % |
| MobileNetV2 (held out) | 3.500 | 1.748 | +50.1 % |
| transformer block (held out) | 2.705 | 1.860 | +31.2 % |
| attention only (held out) | 3.500 | 1.773 | +49.3 % |

Mean gain on architectures the policy never saw: **43.5 %**, within 7.8 % of a full joint search.

---

## Run it

```bash
export PATH=$HOME/.cache/eda/oss-cad-suite/bin:$PATH   # the open source EDA toolchain
python3 tools/check_toolchain.py     # what this machine supports
make tests                           # the whole suite, ~30 s
make netbanked                       # whole network on the shipped memory build
make p11                             # the joint area and timing point
```

`make help` lists every target. Each one prints what it measured and writes its result to
`reports/`, so two runs can be compared instead of remembered.
[docs/VERIFY.md](docs/VERIFY.md) maps every claim in the results document to the command that
produces it, with runtimes.

---

## The repository

| | |
| --- | --- |
| **docs/** | [architecture](docs/ARCHITECTURE.md), [results](docs/RESULTS.md), [how to verify](docs/VERIFY.md) |
| **chip/rtl/** | the datapath: mesh, memory system, controller, requantiser, top level |
| **chip/model/** | the trainer, the quantiser, the integer reference, the exported weights, the page builder |
| **hardware/** | the cycle, memory and energy models, simulation harnesses, synthesis, static timing, PPA |
| **optimizer/** | analytical tiling, dataflow choice, joint search, baselines, the learned policy |
| **models/, environment/, training/** | workload IR and ONNX interchange, the episode interface, reward and distillation |
| **compiler/** | mapping and schedule emission, with a validator that refuses illegal schedules |
| **benchmarks/** | the digit network plus ResNet18, MobileNetV2, Transformer and GEMM shapes |
| **reports/** | the JSON every run writes: cycles, cells, timing, area, accuracy |
| **index.html, design.html, silicon.html** | the three public pages |

---

## Where it goes next

- **Phase 13 — two lines per cycle.** The 206 cycles of cold start stall are all in two tiles,
  waiting for a first fetch that has no predecessor. Widening the fill removes about half of them.
- **Phase 14 — a memory-compiler activation store.** Replace banked flops with real SRAM macros,
  which is what turns the 0.530 mm² of logic into a die that a foundry would recognise.
- **Phase 15 — physical signoff.** Macro area, access time, power and timing from a real memory
  compiler and a real place and route flow, so the estimated numbers on this page become measured
  ones.

Die area, power and signoff timing arrive with phase 15; everything up to that point is built,
simulated, synthesised and checked.

---

Apache 2.0, see [LICENSE](LICENSE).
