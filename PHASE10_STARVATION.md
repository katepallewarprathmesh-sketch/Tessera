# Phase 10 — where the DMA starvation actually is, and what would remove it

Phase 7 reported **206 cycles of starvation** in the chosen build and said they were "at
the two layer boundaries". That was a guess from the layer schedule. This phase measures
it instead, and the answer is sharper than expected: the 206 cycles are **two tiles**.

## The measurement

`dma_ctrl.v` gained a `STARVE_DBG` parameter that prints the wanted tile id every cycle the
mesh is gated on a prefetch. Over 8 images, one batch:

```
starve cycles: 206
by tile id: [(36, 75), (52, 131)]
```

The tile plan is 36 conv1 tiles, 16 conv2 tiles, 2 dense tiles, so:

| tile | what it is | starvation | window it waits for |
|---|---|---|---|
| 36 | conv2's first tile | 75 | 24 activation lines + 72 weight lines, fetched in parallel |
| 52 | dense's first tile | 131 | 128 activation lines + 128 weight lines, fetched in parallel |
| all 52 others | — | **0** | — |

100 % of the starvation is at the two layer boundaries, and in both cases it equals the
time to move the opening window: 72 + 3 = 75 and 128 + 3 = 131, at one line a cycle per
stream. Every other tile in the network is fully hidden by the ping-pong buffer.

So the number is not a scheduling artifact and it is not spread out. It is the fill time of
two windows, once per layer.

## Why it cannot be prefetched today

The dependency is real: conv2's first tile reads conv1's output, so its activation window
cannot exist before conv1's last tile has written back. The prefetch cannot start earlier
because the data is not there yet.

The *weights*, though, are not dependent on anything. conv2's weight block is known from
the descriptor and has nothing to do with conv1's output. It is fetched at the same time as
the activations only because both streams are released by the same `q_pop` gate.

## The two levers, with numbers

Both are quantified from the measurement above. **Neither is implemented**, and no cycle
count in this project reflects them; they are on the list with what they would buy.

**Lever A — split the deferral, fetch the weights of a layer opening tile early.**
The weight stream does not depend on the previous layer, so release it as soon as the
weight buffer has a free copy, and hold only the activation stream. Today the weight buffer
under residency is a *single* buffer, which is exactly why this needs one more: 8,192 bits.
The previous tile is still reading it.

| | today | with lever A |
|---|---|---|
| conv2 boundary | 75 | ~27 (activation window only) |
| dense boundary | 131 | ~131 (both windows are 128 lines; the activation stream is still the bound) |
| total starvation | 206 | **~158** |

Worth 48 cycles, 1.4 % of the batch, for 8,192 bits of extra weight buffer. That is a PPA
trade, not a free win, which is why it belongs in the same decision as the buffer copies.

**Lever B — fill two lines a cycle per stream.** The fill engine moves 8 words a cycle
because the activation store's wide read port is 8 words wide. Two lines a cycle halves
every window move, which attacks both boundaries at once and does not need extra storage:

| | today | with lever B | with A and B |
|---|---|---|---|
| conv2 boundary | 75 | ~39 | ~15 |
| dense boundary | 131 | ~67 | ~66 |
| total starvation | 206 | **~106** | **~81** |

Worth about 100 cycles, 3 %, and it is the deeper fix: it also halves every fill in every
other configuration, including the single buffered build where 1,882 cycles of starvation
would fall to roughly 950.

What it costs: the store's read port doubles to 128 bits, the buffer's fill port takes two
banks a cycle (which is legal — consecutive lines are consecutive banks at granule 1), and
the fill counters advance by two. It touches `act_mem.v`, `bank_buf*.v`, `dma_ctrl.v` and
the store's read port, and it changes the requantiser's write schedule, which is the
schedule every measured number in this project is built on. That is why it is a phase of
its own rather than a patch here.

## The ceiling

Removing all 206 cycles would take the batch from 3,406 to 3,200, which is **6.0 %**. That
is the whole of what this phase can win, and it is bounded by the fact that the mesh itself
spends 2,542 cycles and the two layer boundaries are the only places the memory is ever
visible.

## What was added

- `STARVE_DBG` in `dma_ctrl.v`: the per-tile starvation trace above, off by default, so the
  claim is reproducible (`reports/phase10_starvation.json`)
- `hardware/phase10_starvation.py`: runs the trace, aggregates by tile, prices both levers
  from the measured fill times, and writes the report
- a test that the starvation is still exactly 206 and still confined to tiles 36 and 52, so
  a future schedule change that spreads it out gets noticed

---

## Phase 13 scoping: what lever B actually costs

Lever B is "two lines per cycle instead of one" per stream, modelled at 206 → 106 cycles.
Reading the fetch path before writing any of it, the second line is not free and it is not
local to the DMA:

| Where a line comes from | Width today | What two lines a cycle needs |
|---|---|---|
| activation fill (`dma_a_data`) | `act_mem`'s wide DMA port: `LANES = 8` words = **64 bits = one line** | a 16 word wide read, i.e. **doubling the activation store's read width**. That store is already the block that cannot be built as SRAM: 8 read and 8 write ports on 2 KB of flip-flops. |
| weight fill (`dma_w_data`) | the weight store's wide read side, `N*W` = **64 bits = one line** | a second 64 bit read. The weight store is a register file, so this one is cheap. |
| buffer fill | `bank_buf_sram` has one fill port (`f_we`, `f_line`, `f_data`) | a second write port, and it must land in a different bank than the first: consecutive lines do, and that has to be proved by the equivalence testbench rather than assumed. |
| the DMA itself | one line a cycle per stream, per tile counters | a fill engine that issues two lines a cycle and still reports fill, overlap, prime and deferral honestly |

So lever B splits into a cheap half and an expensive half. The weight stream can widen on its
own. The activation stream cannot, because its width is set by `act_mem`, and `act_mem` is
phase 14's block. **Phase 13 therefore runs after phase 14, or it runs half of lever B and
reports the half.** Either way the 106 cycle figure is a model that assumed both streams
widened, and the measured number will be compared against it rather than announced as it.

This is why the order in `ROADMAP.md` changed: phase 14 was planned after phase 13 because it
looked like the bigger job. It is now first, because phase 13 is standing on it.
