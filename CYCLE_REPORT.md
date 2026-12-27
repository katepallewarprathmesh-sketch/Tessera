# Cycle report

Where every cycle count in this project comes from, and how the three numbers that
have been quoted for the same network — **2,482**, **2,542** and **3,082** — fit
together. They are all correct. They are not all measuring the same thing, and the
gap between them is the most interesting result in this phase.

Labels as used everywhere else: **analytical** is a cost model, **RTL simulated**
is Icarus on `chip/rtl`, **synthesized** is Yosys on sky130. Nothing here is a
timing measurement.

---

## 1. The three numbers

| number | label | what it counts |
|---|---|---|
| **2,482** | analytical | the compute model: mesh cycles for 54 tiles, no requantisation, no hand off |
| **2,542** | RTL simulated, per tile | 54 single-tile runs, each `2N + klen − 2` plus one start pulse |
| **3,082** | RTL simulated, whole network | one run of `npu_top`: input, conv1, conv2, dense, output |

The first is what the Tessera page computes live and what the analytical
optimiser still scores. The second was the first confirmation that the fixed mesh
model is right per tile. The third is the network actually running, and it is the
only number that should be used to describe how long the network takes.

---

## 2. Where the 3,082 goes

Measured by counters inside `npu_top` (`layer_cycles`, `requant_cycles`), not
estimated. Same held-out images, every run identical:

| layer | tiles | mesh + drain per tile | mesh total | requantisation | hand off | layer total |
|---|---|---|---|---|---|---|
| conv1 | 36 | 24 | 864 | 288 | 72 | **1,224** |
| conv2 | 16 | 88 | 1,408 | 128 | 16 | **1,552** |
| dense | 2 | 144 | 288 | 16 | 2 | **306** |
| total | 54 | — | 2,560 | **432** | **90** | **3,082** |

Three separate corrections to the analytical figure:

- **mesh + drain, +78 cycles (+3.1 %).** The model charges `2N + klen − 2` per
  tile; the RTL needs `2N + klen` because the start pulse is a cycle of its own.
  54 tiles × 1 cycle is 54, and the rest is the difference between the model's
  treatment of edge tiles and the actual tile count.
- **requantisation, +432 cycles (+17.4 %).** The analytical model has no
  requantisation stage at all. Every output value goes through a multiply, an add,
  a shift, a ReLU and a clamp, eight channels at a time, and a tile is not done
  until its eight rows have been requantised. That is 8 cycles per tile and it is
  the single largest thing the model was missing.
- **hand off, +90 cycles (+3.6 %).** Tile retirement, the sequencer's next start
  and the write-back pipeline.

So the model was **19.5 % optimistic about compute and 24.2 % optimistic about the
network**, and two thirds of the error is a whole pipeline stage it did not know
about. This is the reconciliation the brief asked for: 2,482 is not wrong, it is
narrow, and the corrected figure for the shipped network is **3,082 cycles**.

---

## 3. Why 2,542 was also right

2,542 came from running each tile on its own in a testbench whose clock started
and stopped with the tile. 54 tiles at `2N + klen − 2` plus a start pulse each
gives 2,542. It was the correct measurement of what it measured: tile cost. It
was never a network measurement, and using it as one understated the network by
17 % because it also had no requantisation in it.

The distinction matters for the claim in `HARDWARE.md`: the model matches the RTL
to the cycle *per tile*, which is a statement about the mesh, and it does not
match the network, which is a statement about the datapath around the mesh.

---

## 4. Utilisation, corrected

The shipped mapping does 104,704 eight-bit multiplies on 64 processing elements.

| basis | cycles | utilisation |
|---|---|---|
| analytical model | 2,482 | 65.9 % |
| RTL, whole network | 3,082 | **53.1 %** |

53.1 % is the number to quote for the network that exists. The 65.9 % figure is
still correct for the mesh alone, and the gap between them is exactly the
requantisation and hand-off time that the mesh is idle during.

The 3,082-cycle run has 1,592 multiplies whose activation or weight operand is
zero. That is 1.5 % of the 104,704 total: this network is dense, and a zero-gating
optimisation would save no cycles, because the mesh is a fixed systolic array and
the zero still takes its slot. It is recorded as a count of pointless multiplies,
not as a performance opportunity.

---

## 5. Where the memory work changes the count

**Superseded by Phase 7, and left here so the change of answer is visible.** The
section below used to report that the banked store would cost nothing, quoting an
analytical 3,082 cycles "which is exactly what the RTL reports" — but the RTL it was
quoting was the register file path, not the banked one. The banked store is now inside
`npu_top` and measured. From `reports/phase7_rtl.json`, 400 held out images, 50 batches
of eight, mean cycles per batch:

| configuration | cycles | vs register file | bit exact | accuracy |
|---|---|---|---|---|
| register file, 8R+8W, 2 KB — **not buildable** | **3,082** | — | yes | 98.75 % |
| banked, one buffer per stream, weights refetched | 5,082 | +64.9 % | yes | 98.75 % |
| banked, one buffer, weights resident | 4,195 | +36.1 % | yes | 98.75 % |
| banked, ping pong, weights refetched | 3,406 | +10.5 % | yes | 98.75 % |
| banked, ping pong, weights resident | **3,406** | +10.5 % | yes | 98.75 % |
| banked, ping pong, 8 banks | 3,406 | +10.5 % | **no** | **53.25 %** |

The realisable memory system costs **324 cycles, 10.5 %**, and every one of them is
accounted for: 206 starvation at the two layer boundaries, 10 start up, 108 launch
latency over 54 tiles. The model said zero. It said zero because it charges a bank
conflict as a fetch that takes an extra cycle, and this hardware does not stall on a
conflict — it returns stale data — which is why the 8 bank row keeps the same cycle
count, keeps every counter identical, and loses 45 percentage points of accuracy.

The bandwidth-limited results from the earlier phases stand on their own: at 2 bytes a
cycle off chip, joint mapping and memory allocation beats the strongest sequential
baseline by 9.7 % on cnn3, because a mapping chosen for compute alone issues transfers
that cannot hide. See `reports/memory_joint.json`. That is an analytical comparison on a
model, and it is labelled as one.

## 6. What is still not measured

- **Frequency.** There is no STA in this environment. No number of cycles has been
  converted into a time, anywhere in this project.
- **Power.** Not measured, not estimated beyond the analytical energy model.
- **Area of the new blocks.** `bank_buf` and `dma_ctrl` are synthesised now, but
  `bank_buf`'s storage comes out as flip flops because Yosys infers no memory for a
  byte selected read, so its area is an upper bound and the SRAM macros it should
  use are listed, not measured. See `PHASE7.md`.
- **Timing, still.** Yosys `sta` takes no liberty argument, the mapped cells come out
  unrecognised, and there is no OpenSTA here. No frequency, no slack, no critical path,
  anywhere in this project.

Every one of those is a gap in the evidence, not a gap in the design, and they are
listed so that no reader has to guess which.
