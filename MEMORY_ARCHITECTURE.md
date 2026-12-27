# Memory architecture

What the Phase 7 memory system is, why it is shaped this way, and what every number in
the reports means. The short version: the array now fetches its operands from two
banked streaming buffers filled by a DMA controller that runs one tile ahead, and the
whole thing is measured rather than modelled. `MEMORY.md` covers the earlier analytical
work; this document covers the hardware that exists now.

```
                     ┌──────────────────────────────────────────┐
 held out image  ──► │ activation store  4096 x 8b              │
                     │ 8 write ports (requantiser),             │
                     │ 1 wide read port (DMA)                   │
                     └───────────────┬──────────────────────────┘
                                     │ 8 words a cycle
                          ┌──────────▼───────────┐
                          │ dma_ctrl             │  one tile ahead
                          │  descriptor queue    │  launch gate
                          │  two fill engines    │  stall counters
                          └───┬──────────────┬───┘
                  fill         │              │        fill
        ┌──────────────────────▼──┐        ┌──▼──────────────────────┐
        │ bank_buf  activations   │        │ bank_buf  weights       │
        │ 16 banks x 8 lines      │        │ 16 banks x 8 lines      │
        │ 2 buffers, ping pong    │        │ 2 buffers, or 1 when    │
        │                         │        │ weights are resident    │
        └──────────────┬──────────┘        └──────────┬──────────────┘
                       │ 8 lanes, window relative     │ 8 lanes, one row
                       └───────────┬──────────────────┘
                          ┌────────▼─────────┐
                          │ 8 x 8 systolic   │  2N + klen - 1 cycles a tile
                          │ mesh + requant   │
                          └──────────────────┘
```

## Why a window and not a tile

The first thing the hardware had to get right is that a tile does not read its inputs
once. Eight output pixels each walk the same nine, seventy two or one hundred and
twenty eight taps, so the same activation word is read several times. Transferring a
tile's *tap count* is wrong by a factor that grows with the kernel: conv2 would move 576
bytes an output row when only 192 distinct bytes are ever touched.

So the sequencer publishes a **window** for each tile: the line aligned span of the
activation store that covers every address any lane will fetch, and the block of weights
the tile reads. The DMA moves the window and the mesh indexes into it. `layer_seq.v`
computes both, and the widest window any layer needs is what sets the buffer depth.

| layer | tiles | taps | lanes | window (words) | window (lines) | weights (words) |
|---|---|---|---|---|---|---|
| conv1 | 36 | 9 | 8 consecutive pixels | 32, 48 when it crosses an image | 4–6 | 72 |
| conv2 | 16 | 72 | 8 pixels of a 6 wide map | 192 | 24 | 576 |
| dense | 2 | 128 | 8 images, same pixel | 1024 | 128 | 1024 |

That 128 line figure for the dense layer is why the buffers are 128 lines deep: it is
the largest window in the network, and the same buffer has to serve all three layers.

## The bank mapping, and the two rules it has to obey

Each buffer is 128 lines of 64 bits, split over 16 banks of 8 lines. A line is one
fetch's worth of activations for eight lanes. The mapping is the usual tiled
interleave, with the granule chosen at run time:

```
GRAN  = 1 << shift_sel                    interleave granule, in lines
bank  = (line >> shift_sel) & (BANKS-1)
slot  = ((line >> (shift_sel + log2 BANKS)) << shift_sel) + (line & (GRAN-1))
phys  = buf * LINES + bank * LINES/BANKS + slot
```

`shift_sel` is a runtime input because no single value serves this network. The three
layers fetch completely different patterns:

| layer | shift | why |
|---|---|---|
| conv1 | 0 | eight consecutive pixels, taps one word apart: lines one apart, two banks |
| conv2 | 0 | eight pixels on a 6 wide map: lines **0,1,2,3,6,7,8,9** — the row stride is 48 words, which is six lines, not eight |
| dense | 3 | eight images, sixteen lines apart; a granule of eight spreads them over distinct banks |

Two rules came out of getting this wrong, and both cost a debugging session:

**Rule one: sixteen banks, not eight.** conv2's eight lanes land on lines 0,1,2,3,6,7,8,9.
Modulo eight banks that is 0,1,2,3,6,7,0,1 — two collisions every fetch. Modulo sixteen
it is eight distinct banks. The measured consequence of getting this wrong is in
`OPTIMIZATION_RESULTS.md`: at eight banks the network still takes 3,406 cycles and no
counter moves, but the answer is wrong, because a conflict here returns whatever the
bank held last rather than raising a stall. Accuracy falls from 98.75 % to 53.25 %.

**Rule two: GRAN ≤ LINES/BANKS.** The granule cannot be wider than a bank. With 128
lines over 16 banks there are 8 lines in a bank, so shift 3 is the coarsest interleave
available; shift 4, which separates the dense lanes just as well, aliases two lines into
one physical slot and silently corrupts the dense layer. This is not a conflict, so no
counter sees it. It is checked structurally in `tb_bank_buf.v` and analytically in
`optimizer/memory_policy7.py`.

Both rules now live in the policy's feasibility mask, and both were found by measuring
rather than by reasoning: the first version of this document argued that eight banks
would do.

## Double buffering, and what it actually hides

Two buffers per stream, ping pong. Every cycle the mesh reads `front` while the DMA
fills `not front`. Promotion — flipping `front` — happens at a tile boundary, and there
are three rules the controller enforces that are worth stating because each one was a
bug first:

**A swap may not happen while a fill is in flight.** The buffer being written is
`not front`, so flipping `front` mid fill sends the remaining lines into the buffer the
mesh is reading. Promotion waits for the fill to land, and that wait is measured as
starvation.

**Readiness carries a tile id.** "The buffer is ready" is not enough, because readiness
of tile *j* is not readiness of tile *j+1*. Every fill is labelled with the tile it is
building and promotion waits for the front to hold the tile the sequencer just asked
for. Without the id, a fill one tile behind silently starts the mesh on the wrong
operands — which is exactly what happened, and it showed up as unknown values in the
dense layer rather than as a counter.

**A layer opening tile cannot be prefetched, and its descriptor must survive.**
conv2's first tile reads conv1's output, which is still being written back, so its fill
is held until the previous tile retires. Its successor is announced one cycle later, so
with a single pending slot the successor overwrote a descriptor that had not been filled
yet and the schedule deadlocked waiting for a tile nobody would fetch. The queue is four
deep, and the deferral condition is `retired_tiles >= tile_id` rather than "somebody
finished", because the tile that finished is not necessarily the one being waited for.

## Weight residency

Every tile of a layer reads the same weight block. With a single weight buffer the block
is loaded once and left in place, so a tile's fill moves activations only. This is
`WRES`, and it is a parameter because it is a decision, not an implementation detail:

| build | cycles | weight fill | weight buffer |
|---|---|---|---|
| ping pong, weights refetched | 3,406 | 576 B a tile | 2 buffers, 16 Kbit |
| ping pong, weights resident | 3,406 | 576 B a layer | 1 buffer, 8 Kbit |
| one buffer, weights refetched | 5,082 | 576 B a tile | 1 buffer, 8 Kbit |
| one buffer, weights resident | 4,195 | 576 B a layer | 1 buffer, 8 Kbit |

Residency does nothing for the double buffered build's cycle count, because the weight
fill already hides behind compute. It halves the weight buffer and the weight traffic.
For the single buffered build it is worth 887 cycles, 17.5 %, because nothing hides
there and the fill is on the critical path.

## The counters, and what each one can and cannot tell you

| counter | raised when | what it does not mean |
|---|---|---|
| `mem_starve` | the sequencer has announced a tile and the mesh is gated on a prefetch that has not landed | not the same as lost cycles after the last tile of a layer, where the previous tile is still computing |
| `mem_defer` | a prefetch is deliberately held for the previous layer | these cycles may overlap the mesh's own work, and mostly do |
| `mem_prime` | the start up fill of the very first tile | counted separately so start up is not reported as starvation |
| `mem_fill` | a fill is in flight, or a descriptor is queued | includes the time a deferred descriptor waits |
| `mem_overlap` | a fill is in flight while the mesh is busy | zero with one buffer, by construction |
| `mem_conflicts` | two lanes want different lines in one bank in the same cycle | a conflict does **not** stall this design: it returns stale data, so the count is a correctness alarm, not a performance one |
| `mem_oob` | a fetching lane addresses a line the front buffer does not hold | should be zero; it is how the stale-address reads between tiles were found |
| `buf_occupancy` | lines resident in the front buffer | the buffer being filled is a different number and is not reported |

## Storage the design asks for

| array | geometry | bits | what it is |
|---|---|---|---|
| activation buffer, per copy | 128 lines × 64 b, 16 banks × 8 lines | 8,192 | single port SRAM per bank |
| weight buffer, per copy | same | 8,192 | same |
| activation store | 4,096 × 8 b, 8 write ports, 1 wide read | 32,768 | register file or multiported SRAM |
| weight store | 4,096 × 8 b, 1 read 1 write | 32,768 | plain SRAM |

Ping pong doubles the two streaming buffers: 4 buffers × 8,192 = 32,768 bits, or 24,576
bits with weight residency. The stores are unchanged from the earlier phases.

Yosys does not infer a memory for the streaming buffers as written, because the read is
a byte select out of a fetched line and no `$mem` pattern matches that; it builds them
as flip flops. The reported mapped area therefore includes the storage, and the
`bank_buf_logic_only` row in `reports/phase7_synthesis.json` isolates the control logic
by synthesising the same buffer with eight lines instead of a hundred and twenty eight.
In silicon these are SRAM macros, and the bit counts above are what the macro list would
say.

## What is not here

- No replay on conflict. A conflicted fetch returns stale data. The policy's job is to
  choose a bank count where that never happens, which is why the mask exists; a design
  that wanted eight banks would need a replay path and a stall counter for it, and would
  then cost more cycles than sixteen banks.
- No prefetch deeper than one tile. A double buffer has room for the tile being read and
  the tile being filled and no more; a deeper prefetch needs a third buffer, and the
  measurements say there is nothing to gain because the fill already hides.
- No timing, no frequency, no power. See `PHASE7.md` for what the tools here can and
  cannot say.
