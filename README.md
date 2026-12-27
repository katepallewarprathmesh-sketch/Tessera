# Tessera

*A digit is about to be read.*

Not by a library, on a laptop, in a hundredth of a second nobody thinks about. By a machine built
for the job: sixty-four multipliers in an eight by eight grid, fed by two kilobytes of memory,
clocked by a signal that has to reach every one of them on time.

This is that machine, end to end, and every number below came out of running it.

**[Watch it work →](https://tessera-psk12.vercel.app)** Draw a digit. Follow what happens to it.

---

## The journey of one digit

It arrives as a frame — 8 by 8, one byte per pixel, already quantised to the integers the
arithmetic understands. No floating point survives past this point. That is the promise: what
happens in the browser is what happens in silicon, to the bit.

It lands in the activation store, which has to hand eight values to eight lanes in a single
cycle. Around it, a controller is already a tile ahead, pulling weights and pixels into the
stream buffers before they are asked for.

Then the mesh. The frame is poured in diagonally, so that by the time row three meets column
three, the wavefront has filled the grid and **sixty-four multiplies happen at once**. A 3 by 3
convolution that would cost 576 multiplies on a general core costs 576 multiplies here too — but
it costs 22 cycles instead of 576, because the machine does them together, the way an abacus
does, the way a loom does.

The partial sums never leave. Each cell keeps its own accumulator, one per output pixel, and when
the last tap of the frame goes through, every cell already holds its answer.

Then the requantiser takes those 32-bit accumulators and gives them back as bytes: dequantise,
bias, ReLU, rescale, saturate. Eight lanes, one stage, four hundred and thirty-two cycles for the
whole network.

The bytes go back into the store. The next layer begins.

Two convolutions later, ten logits, an argmax, and a digit.

**Three thousand four hundred and six cycles. Four hundred and twenty-six per digit.
Three point four seven microseconds.**

---

## What that costs, and what it costs honestly

Six numbers, each labelled with what produced it, because the labels are the difference between
engineering and marketing:

| | | |
| --- | --- | --- |
| **3,406** | cycles per batch of eight digits | simulation |
| **98.75 %** | accuracy on 400 held out digits, bit exact | simulation |
| **122.8 MHz** | the clock | timing estimate |
| **0.530 mm²** | mapped logic, no IO | synthesis estimate |
| **66 %** | of those cycles are the mesh actually multiplying | simulation |
| **288,432** | digits per second | timing estimate |

The estimates are estimates — mapped cells and static timing over mapped logic, one typical
corner, no place and route behind them. Signoff arrives in phase 15. Everything else is a fact
about a design that really ran, on four hundred digits it had never seen, compared layer by layer
against an integer reference written independently of it.

The comparison found zero differences. Not "close". Not "within tolerance". Zero.

On the full 1,797 digit official split the same integer network scores **97.33 %**; the 400 digit
subset used for the hardware comparison scores 98.75 %. Both are measured, both are quoted, and
neither is the other one rounded up.

---

## The part nobody shows you

Every accelerator story stops at the mesh. The mesh is the easy part. Sixty-four cells that
multiply are a weekend; the hard question is how you feed them, because a grid that wants eight
operands and eight results every cycle is a memory system's nightmare.

The elegant answer is a register file: sixteen ports, everything in parallel, no waiting. It is
also a lie. Two kilobytes of flip flops with sixteen ports is 2.049 mm² — more than the entire
machine, and nothing you could hand to a foundry.

So the store gets banked, and the access pattern gets exploited instead. Eight lanes want eight
consecutive words; that is one line of one bank; one 64-bit read serves all eight. Hazards are
avoided by construction, so no lane ever reads and writes the same bank in the same cycle.

The bill arrives in cycles, and it is not small. **324 of them**, every one a counted stall at a
layer boundary. The buildable machine takes 3,406 cycles where the unbuildable one takes 3,082.

That gap is the most interesting number in this repository. It is what it costs to be real.

What it buys is 3.9 times the area — 2.049 mm² down to 0.530 — and a memory system that a memory
compiler would recognise: sixteen banks, sixty-four bit lines, twenty-four thousand five hundred
and seventy-six bits of single ported SRAM, double buffered, weights resident.

Weights resident is the quiet win. Every tile of a layer reads the same weight block, so it
crosses the interface once per layer instead of once per tile — a free 17.5 % on the build with
no slack. The search chooses that configuration over the textbook ping-pong, and it is right.

---

## The experiments that told the truth when the model would not

A cost model said 2,482 cycles. The machine said 3,406. Both numbers are in this repository, with
the accounting that connects them: 60 cycles of start pulse the model never billed, 540 for
requantisation and hand-off, 324 for making the memory buildable. The simulated number is the one
that gets quoted, and it is quoted everywhere.

Eight banks instead of sixteen is the other. It is not slower — it is *wrong*. Conv2's eight lanes
land on lines that collide two at a time, and a collision returns stale data rather than stalling.
Same cycle count. Same counters. Forty-five percentage points of accuracy gone. The memory search
now rejects that configuration before it is built.

And pruning: 2:4 structured sparsity removes 49.8 % of the multiplies, drops accuracy from 98.75
to 94.50, and saves **zero cycles**, because the mesh has no zero-skip and no weight muxing.
Sparsity is a power mechanism in this design, not a cycle mechanism, and the experiment that
proves it is in the repository rather than in a footnote.

Three experiments, none of them flattering, all of them kept. That is what the numbers are worth.

---

## A schedule nobody typed in

The network is mapped onto the array by an engine, not by hand: a hardware cost model, four ways
to search it, a graph neural network that learns to reproduce the search in about 1.3 ms instead
of 12.5 seconds, and a compiler that emits the schedule and refuses illegal ones.

Shipped on the same eight by eight array the hardware implements:

| workload | default mapping | learned policy | gain |
| --- | --- | --- | --- |
| digits | 3.500 | 2.352 | +32.8 % |
| ResNet18 | 2.732 | 1.931 | +29.3 % |
| MobileNetV2 — held out | 3.500 | 1.748 | +50.1 % |
| transformer block — held out | 2.705 | 1.860 | +31.2 % |
| attention only — held out | 3.500 | 1.773 | +49.3 % |

Mean gain on architectures it never trained on: **43.5 %**, within 7.8 % of a full joint search.

---

## Where it is going

**Two lines per cycle.** The 206 cycles of cold start are all in two tiles, waiting for a first
fetch that has no predecessor. Widening the fill halves them.

**A memory compiler.** Real SRAM macros for the activation store, with real area and real access
times, in place of banked flops.

**Signoff.** Placement, routing, a clock tree, and timing that means something to a foundry
instead of to a spreadsheet.

Everything up to that point is built, simulated, synthesised, timed and measured. Everything after
it is the next three phases, written down where anyone can check them.

---

## Run it

```bash
export PATH=$HOME/.cache/eda/oss-cad-suite/bin:$PATH   # the open source EDA toolchain
python3 tools/check_toolchain.py     # what this machine supports
make tests                           # the whole suite, ~30 s
make netbanked                       # the whole network on the shipped memory build
make p11                             # the joint area and timing point
```

`make help` lists every target. Each one prints what it measured and writes its result to
`reports/`, so two runs can be compared instead of remembered.

---

## The room it lives in

| | |
| --- | --- |
| **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** | the machine, block by block, and why each decision was made |
| **[docs/RESULTS.md](docs/RESULTS.md)** | every measured number, the basis of each, and the scope of each kind |
| **[docs/VERIFY.md](docs/VERIFY.md)** | each claim mapped to the command that produces it |
| **chip/rtl/** | the datapath: mesh, memory system, controller, requantiser |
| **chip/model/** | trainer, quantiser, integer reference, exported weights, page builder |
| **hardware/** | cost models, simulation harnesses, synthesis, static timing, PPA |
| **optimizer/, models/, compiler/, training/** | the engine that maps networks onto the array |
| **reports/** | the JSON every run writes: cycles, cells, timing, area, accuracy |
| **index.html, design.html, silicon.html** | the three public pages |

Three pages, single files, no external requests, every number computed live in the browser:

**[the demo](https://tessera-psk12.vercel.app)** — draw a digit and watch it move.
**[the deep dive](https://tessera-psk12.vercel.app/design.html)** — one wavefront, one cell, one cycle.
**[the machine](https://tessera-psk12.vercel.app/silicon.html)** — architecture, results, and what comes next.

---

Apache 2.0. See [LICENSE](LICENSE).
