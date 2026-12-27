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

Measured, `bank_mem.v` and `npu_top` both at 8 banks:

| configuration | cycles | label |
|---|---|---|
| 8 banks, double buffered, network as built | **3,082** | RTL simulated |
| 8 banks, single buffered | 5,354 | analytical |
| 1 bank, double buffered | 14,612 | analytical |

The network that exists uses a register-file store with eight read and eight write
ports, which is not buildable as SRAM but is conflict free by construction. The
model says an 8-bank store with the right interleave has the same zero stalls, so
the memory work should not move the cycle count — but that is a prediction until
`npu_top` is actually wired to `bank_mem`, and this table labels it as one.

The bandwidth-limited rows are the interesting ones: at 2 bytes per cycle off
chip, joint mapping and memory allocation beats the strongest sequential baseline
by 9.7 % on cnn3, because a mapping chosen for compute alone issues transfers that
cannot hide. See `reports/memory_joint.json`.

---

## 6. What is still not measured

- **Frequency.** There is no STA in this environment. No number of cycles has been
  converted into a time, anywhere in this project.
- **Power.** Not measured, not estimated beyond the analytical energy model.
- **Area of the new blocks.** `requant_unit` and `bank_mem` have not been
  re-synthesised since they were written, so the area table in `HARDWARE.md` is
  for the older RTL.
- **The banked store inside the network.** Verified standalone, not yet wired in.

Every one of those is a gap in the evidence, not a gap in the design, and they are
listed so that no reader has to guess which.
