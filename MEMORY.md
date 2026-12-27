# Memory architecture

> **Superseded in part by `MEMORY_ARCHITECTURE.md`.** This document is the analytical
> work that decided the shape of the memory system. The hardware that came out of it
> differs in two places the analysis could not see, both found by measuring: sixteen
> banks are needed rather than eight, because conv2's fetch pattern collides modulo
> eight, and a bank conflict returns stale data rather than costing a cycle, so the
> cycle model cannot detect the difference. The measured numbers are in `PHASE7.md`
> and the integrated design is in `MEMORY_ARCHITECTURE.md`. Nothing below is retracted;
> it is the model, and the model was wrong about those two things.

What the memory subsystem is, why it is shaped this way, what has been built and
verified, and what has only been modelled. Every number is labelled with what
produced it, and the labels are the ones used everywhere else in this project:

| label | means |
|---|---|
| **analytical** | produced by a cost model, no RTL involved |
| **RTL simulated** | produced by running RTL in Icarus, bit exact against a reference |
| **synthesized** | produced by Yosys mapping to sky130 cells |
| **liberty-area estimated** | cell areas summed from the liberty file, not placed |
| **physically estimated** | a floorplan-level guess, no timing sign-off |

There is no frequency, no power and no silicon in this document, because none of
those have been measured.

---

## 1. What exists in RTL today

`chip/rtl/act_mem.v` is the activation store the network actually runs on. It is
a register file with `LANES` independent write ports and `LANES` independent read
ports, plus a host load port. That is deliberately unrealistic as SRAM and
deliberately simple as a first step: it makes the datapath work so that the
datapath can be proved correct, and it puts the real memory question where it
belongs, in the banked model and in `bank_mem.v`, rather than in a hand wave.

`chip/rtl/npu_top.v` reads it with one whole A column per cycle: eight words, one
per lane, from addresses `base + lane*8`. One word per lane per cycle is not
something a single ported SRAM can do. Making that fetch real is the entire
subject of this document.

---

## 2. The one decision that matters: bank function

A store split into `B` banks can serve `B` words per cycle, but only if the words
asked for in one cycle live in different banks. Which bank a word lives in is
chosen by the designer:

```
bank(addr) = (addr / GRAN) % BANKS
```

`GRAN` is the interleave granularity. The two fetches in this design have
different shapes, and the right answer is different for each:

| fetch | addresses | stride | wants |
|---|---|---|---|
| activation, 8 pixels of one channel | `base + lane*8` | 8 | `GRAN = 8` |
| weight row, 8 filters of one tap | `base + lane` | 1 | `GRAN = 1` |

Get the granularity wrong and the fetch does not get slower, it gets *serialised*:
with `GRAN = 1` and stride 8, every lane hashes to the same bank, because 8 is a
multiple of the bank count.

Cycles per eight-lane fetch, **analytical** and confirmed in **RTL simulated**:

| banks | activation (GRAN 8) | weight (GRAN 1) | activation on a GRAN 1 store | channel-major layout |
|---|---|---|---|---|
| 1 | 8 | 8 | 8 | 8 |
| 2 | 7 | 7 | 8 | 7 |
| 4 | 5 | 5 | 8 | 5 |
| **8** | **1** | **1** | 8 | 1 |
| 16 | 1 | 1 | 7 | 1 |

This is not a marginal effect. With one bank, the activation fetch takes eight
cycles instead of one, the mesh has to be fed at that rate, and the network goes
from **3,082** to **14,612** cycles (**analytical**). Eight banks is the smallest
count where both fetches retire in a single cycle, and it is where the design
sits.

The channel-major column is worth keeping: an earlier layout of this project
stored activations channel-major, giving stride 72. On a `GRAN = 8` store that
costs nothing, which is why the granularity is the parameter that matters and the
layout is not, once it is chosen to match.

**Verified in RTL.** `chip/rtl/bank_mem.v` implements exactly the mapping above,
and `chip/tb/tb_bank_mem.v` fills it with a known pattern, reads it back with
both stride patterns on both layouts, and counts conflicts. `hardware/rtl_memory.py`
compares those counts against the model:

```
  layout                          model  RTL  agree
  activation layout, stride 8         0    0  yes
  activation layout, stride 1         7   28  yes     (4 fetches x 7)
  weight layout, stride 1             0    0  yes
  weight layout, stride 8             7   28  yes     (4 fetches x 7)
  GRAN 8 mismatches                   -    0  yes
  GRAN 1 mismatches                   -    0  yes
```

Every word read back equalled the pattern written to that address in both
layouts, which is the part that says the bank mapping does not scramble data.

---

## 3. Double buffering, DMA and overlap

`bank_mem.v` has two buffers. The DMA engine writes the back buffer; the compute
side reads the front one; a `swap` pulse flips them. Occupancy is a counter
(`fill_level`), so "is the buffer full enough" is a fact rather than an assumption.

The schedule the model implements is the one a real controller runs: while tile
*i* computes from the front buffer, the controller fills the back buffer with
tile *i + prefetch_depth*. If the fill has not finished when tile *i* retires, the
machine waits and those cycles are stalls.

Whole network, 54 tiles, **analytical**:

| banks | double buffered | cycles | compute | transfer | stall | overlap |
|---|---|---|---|---|---|---|
| 8 | no | 5,354 | 3,082 | 2,272 | 2,272 | 0 % |
| 8 | yes | **3,082** | 3,082 | 2,272 | **0** | 100 % |
| 4 | yes | 9,416 | 9,416 | 2,488 | 0 | 100 % |
| 1 | yes | 14,612 | 14,612 | 2,650 | 0 | 100 % |

Two things to read from that table. First, double buffering at 8 banks hides
memory completely: the network becomes exactly its compute time, 3,082 cycles,
which is what the RTL reports. Second, the "no" row is the honest cost of not
building it: 5,354 cycles, 74 % slower, for want of a second buffer.

The tile traffic is small because the network is small: 31,168 bytes for the
whole three-layer run, 2,272 cycles of transfer at 8 bytes per cycle. This
network is compute bound at any sane bandwidth, and the memory work here is about
not *creating* a stall, not about fixing one.

---

## 4. What is built, what is modelled

| | status |
|---|---|
| bank function, granularity, conflict counting | **RTL simulated**, matches model |
| double buffer, ping pong swap, occupancy counter | **RTL simulated** |
| DMA fill port, back buffer, in-range checking | **RTL simulated** |
| activation store with 8 read + 8 write ports | **RTL simulated**, runs the network |
| DMA schedule, prefetch depth, stall accounting | **analytical** |
| the banked store inside the running network | **not yet** — `npu_top` still uses `act_mem` |
| area of a banked store | **synthesized** for the array only; `bank_mem` is not synthesized yet |
| timing, frequency, power | **not measured**, no STA in this environment |

The last three rows are the honest gap. `bank_mem.v` is verified on its own and
is not yet wired into `npu_top`, so the 3,082 cycles the network reports come from
the register-file store, not from the banked one. Because the fetch is
conflict-free at 8 banks and the model says the stall count is zero, wiring it in
should not change the cycle count, but that is a prediction and it is labelled as
one until the network is re-run through the banked store.

---

## 5. What this buys the optimiser

The memory subsystem adds a fourth resource to the joint allocation problem:

- MACs, as before: array size and dataflow.
- Weight block size, as before: what stays resident.
- **banks**: a memory cost that buys fetch parallelism, and a cycle cost when too
  few.
- **buffer copies**: one buffer or two, which decides whether transfer can hide at
  all.
- **prefetch depth**: how far ahead the controller runs, bounded by the copies.

The staircase is not smooth, which is why an optimiser is worth having: one bank
costs 4.7x the cycles of eight, two banks 4.2x, four banks 3.1x, and then eight
banks costs nothing extra. A search that treats banks as a continuous knob will
pick nonsense. `hardware/memory_arch.py` gives the optimiser a legality check
(`fits`) and a cycle count for each combination, so the joint search can reject
the illegal ones and choose among the rest.
