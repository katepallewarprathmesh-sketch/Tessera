# Tessera: the architecture

Tessera is a complete INT8 inference machine: a systolic mesh, the memory system that feeds it,
the arithmetic that survives quantisation, and a network small enough to watch. This document
describes the machine itself — what each block does, why it exists, and what it costs. The
numbers are in [RESULTS.md](RESULTS.md); the way to reproduce them is in [VERIFY.md](VERIFY.md).

---

## 1. The shape of the problem

A convolution is a loop nest: for every output pixel, for every kernel tap, multiply and add.
On a general purpose core that is one multiply per instruction. On a mesh it is one multiply per
cell per cycle, and the operands arrive as a wavefront rather than as loads.

The choice that fixes everything else is *where the partial sum lives*.

| dataflow | the accumulator sits in | what moves | what it costs |
| --- | --- | --- | --- |
| **output stationary** (chosen) | the cell | operands, east and south | one accumulator per cell, one writeback per tile |
| weight stationary | the weight register | activations, broadcast | weight residency wins, but every band needs its own adder tree |
| row stationary | a row of cells | reduced partials | fewer multipliers, much harder control |

Output stationary is the choice because the network is two small convolution layers followed by
one small classifier. Weights are resident and read once per layer, activations are reused nine times
through a sliding window, and partial sums never leave the cell until the tile ends. That keeps
the mesh cheap, exact, and easy to reason about cycle by cycle.

---

## 2. The machine, block by block

```
   pixel frame          activation store            memory controller
   8 x 8, int8          2 KB, int8, activations      bank + line addressing,
        |                    |                       one line per cycle
        |  load              |  request                     |
        v                    v                              v
   +--------------------------------------------------------------+
   |                     banked stream buffers                     |
   |        16 banks x 64 bit lines, 24,576 bits, 2 x buffered     |
   +--------------------------------------------------------------+
             |                                    |
             | feed                               | weights resident
             v                                    v
   +--------------------------------------------------------------+
   |                    8 x 8 systolic mesh                        |
   |   64 cells, each int8 x int8 -> int32, one multiply per cycle |
   |   operands flow east and south, partial sums stay put          |
   +--------------------------------------------------------------+
             |
             v   one whole output row per pass
   +--------------------------------------------------------------+
   |                    requantiser, 8 lanes                       |
   |   dequantise, bias, ReLU, rescale, saturate -> int8           |
   +--------------------------------------------------------------+
             |
             v   write back into the activation store, next layer
   +--------------------------------------------------------------+
   |                    classifier, argmax                         |
   |   10 logits -> one digit                                      |
   +--------------------------------------------------------------+
```

### The cell

Every cell does the same three things on every enabled clock: forward the value arriving from
the west one hop east, forward the value arriving from the north one hop south, and add the
product of the two to its accumulator. On the first beat of a frame the accumulator is loaded
with that product instead of accumulating it.

That is the entire cell — two skid registers, one multiplier, one adder. Everything the machine
does, the skew, the reuse, the overlap of loads with compute, falls out of sixty-four of them
doing exactly this on the same clock.

### The mesh

An 8 by 8 mesh holds a 64 tap frame. Convolving a 3 by 3 kernel over an 8 by 8 image needs 576
multiplies; the mesh does them in 22 cycles instead of 576, because 64 of them happen per cycle
and the wavefront needs 3·8 − 2 = 22 beats to fill and drain.

A 9 tap kernel does not divide 64 evenly, so the naive schedule pads it to 16 taps and pays for
2 tiles what a deeper accumulator pays for one. Tessera streams all 9 taps behind a single
accumulator, so a layer costs (rows + taps + cols − 2) cycles rather than a whole padded tile.
That one decision is the difference between 3,168 cycles and 2,482.

### Line buffers and skew

A 3 by 3 window over an 8 by 8 image reads every pixel nine times if you materialise the
windows. Three row buffers slide instead: each pixel is read once and shifted through, and the
window falls out for free.

Rows and columns then have to arrive at the cell that needs them at the right beat. Row *i* is
delayed by *i* cycles and column *j* by *j*, so the wavefront enters the mesh as a diagonal and
every cell sees its two operands in the same cycle. The queues that do this also let the loader
run a full tile ahead of the mesh, which is what keeps the multiply units busy across a layer
boundary.

### The activation store and why it was the hard part

Activations need 8 reads and 8 writes in a cycle (one per lane). A register file does that
natively — and it is not a thing you can build at this size: 2 KB of flip flops with 16 ports is
2.049 mm² of pure logic and would dominate the chip.

Single ported SRAM gives one read and one write per bank per cycle, which is not enough for a
fully parallel layer. The design instead banks the store and exploits the *shape* of the access:
eight consecutive lanes want eight consecutive words, which is one line of one bank, so one
64 bit read serves all eight lanes. The write side is symmetric, one line per cycle. Hazards are
resolved by banking so that a lane never reads and writes the same bank in the same cycle.

That substitution costs 324 cycles — 10.5 % — against the version that cannot be built, and it
is the number that is real. It buys a 3.9× area reduction: 2.049 mm² of register file becomes
0.530 mm² of mesh, buffers and control.

### Double buffering and weight residency

The controller runs one tile ahead into the second buffer, so the mesh never waits for a fetch
that it could have started earlier. Weights are the cheaper half of the story: every tile of a
layer reads the same weight block, so it crosses the interface once per layer instead of once
per tile. On a build with no slack that is a free 17.5 %, and it is why the chosen configuration
is the one the search picks rather than the textbook ping-pong.

### The requantiser

A 32 bit accumulator cannot enter an 8 bit pipeline. Each output element passes through
dequantise, bias, ReLU, rescale by a power of two scale, and saturate to int8, one stage, one
lane, 432 cycles for the shipped network. Every step is integer, so the result is bit exact
against an independent integer reference — 400 held out digits, three layer boundaries, no
tolerance.

### The classifier

Ten logits, an argmax, one digit. It is deliberately trivial: the interesting part of this
design is that a real trained network runs end to end through it, not that the last block is
clever.

---

## 3. The network on the machine

```
input 8 x 8, int8      ->  conv 3 x 3, 8 kernels, ReLU   ->  conv 3 x 3 x 8, 8 kernels, ReLU
                       ->  dense 128 -> 10              ->  argmax
```

54 tiles for a batch of eight digits, 104,704 multiplies, 3,406 cycles, 66 % mesh utilisation.

The schedule is chosen, not typed in. A cost model prices every legal tiling of every layer, a
search ranks them, a learned policy predicts the ranking in milliseconds, and a compiler emits
and validates the schedule. That machinery is general enough to map ResNet18, MobileNetV2 and a
transformer block — see [RESULTS.md](RESULTS.md) for what it gains on each.

---

## 4. Why the memory is the interesting constraint

The mesh is not the bottleneck and never was. Three separate measurements say so:

1. The mesh accumulates for 2,542 of 3,406 cycles; the rest is arithmetic and scheduling.
2. Requantisation costs 432 cycles, which the analytical model did not have — the reason the
   model said 2,482 and the machine says 3,406.
3. 206 cycles are lost waiting on memory, and all of them are in two tiles: the first tile of
   conv2 and the first tile of the dense layer.

Point 3 is the frontier. Both stalls are a cold start: the first tile of a layer cannot run a
tile ahead of a fetch that has no predecessor. Widening the fill to two lines per cycle removes
roughly half of that, and it is the next thing the machine gets.

---

## 5. What is deliberately outside the machine

Tessera is a complete datapath, not a complete product. There is no clock generator, no pad
ring, no IO, no DRAM controller and no power delivery. That is why the area figure is a sum of
mapped standard cells rather than a die photo, and why the frequency is a timing estimate from
mapped logic rather than a signoff number. [RESULTS.md](RESULTS.md) says exactly what each
figure includes.
