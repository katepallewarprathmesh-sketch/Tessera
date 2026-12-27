# Phase 12 — pipelining the systolic mesh

**Question.** The mesh was the second slowest block at an estimated 128.1 MHz, behind an
eight-input multiply-and-accumulate inside a single clock. If the multiplier gets a clock of
its own, how much faster does the mesh run, and what does it cost?

**Prediction going in: about 1.8x.** Measured: **1.26x**, and **no end-to-end gain at all**,
because the mesh was not the binding block by the time it was pipelined. Both of those are the
result. This phase is the reason the brief says not to assume the predicted gain.

Everything below is on the same footing as phases 7 to 11: cycles are Icarus Verilog on this
RTL, area is Yosys onto sky130 cells, frequency is this project's Liberty pass with an ideal
clock and zero wire delay. No signoff tool exists here.

---

## 1. What changed

| File | Change |
|---|---|
| `chip/rtl/mac_pe.v` | new `PIPE` parameter. `PIPE = 0` is the shipped expression, verbatim. `PIPE = 1` splits the PE into a registered multiplier and a 32-bit accumulator add, and separates the forwarding enable from the accumulate enable. |
| `chip/rtl/systolic_array.v` | new `PIPE` parameter. Frame latency, accumulate window and `out_valid` all move by `PIPE`; the **forwarding window does not**. |
| `chip/rtl/deep_acc.v` | new `PIPE` parameter: the tile timer's length grows by the same amount, so the tile still retires on the frame the mesh produces. |
| `chip/rtl/npu_top.v`, `chip/tb/tb_network.v` | `PIPE` plumbed to both the mesh and the tile timer, and out to `-P tb_network.PIPE=1`. |
| `chip/tb/tb_mesh_pipe.v` | new, self-checking: two meshes, flat and pipelined, identical random operands, 400 tiles, tap counts 1 to 23, all 64 accumulators compared after every tile. |

`PIPE` defaults to **0** everywhere, so nothing that existed before this phase changed
behaviour. The pipelined build is opt-in and measured.

### The bug the focused testbench caught

The first attempt passed 387 of 400 tiles and corrupted 13. The cause is worth recording
because it is invisible in a waveform that only watches the output frame:

`acc_en` in `systolic_array` was doing two jobs — it gated the accumulator *and* the operand
forwarding inside every PE. Extending it by one cycle to let the accumulator absorb the last
registered product also walked the operand stream one extra hop through the mesh, so every
downstream PE multiplied the wrong tap. Tiles with fewer than seven taps never noticed.

The fix is two enables: `fwd_en` (forwarding and the multiply stage, unchanged window) and
`acc_en` (accumulate, one cycle longer). With that, `MESH_PIPE PASS` over all 400 tiles.

## 2. Equivalence

| Check | Result |
|---|---|
| mesh, 400 random tiles, klen 1…23, all 64 accumulators | **identical**, exactly **one** extra cycle of latency |
| whole network, 400 held-out images, PIPE = 1 | **bit exact**: conv1, conv2 and the classifier logits, 0 differences |
| accuracy | **98.75 %**, 5 wrong of 400 — unchanged from phase 8 |
| same network, PIPE = 0 | **3,406 cycles**, exactly the phase 8 number: the baseline did not move |

## 3. Cycles: the cost

| | PIPE = 0 | PIPE = 1 | delta |
|---|---|---|---|
| cycles a batch of 8 | 3,406 | **3,460** | **+54** |
| conv1 | 1,306 | 1,342 | +36 |
| conv2 | 1,659 | 1,675 | +16 |
| dense | 441 | 443 | +2 |
| cycles a digit | 425.8 | 432.5 | +6.75 |
| tiles | 54 | 54 | — |

Exactly one cycle per tile, 54 tiles, and the layer split shows it: conv1 has 36 tiles, conv2
16 and the dense layer 2. Throughput per tap is untouched — the pipeline is full, so the cost
is one cycle of latency per tile, not one per tap.

## 4. Frequency: what it actually bought

Synthesis plus the Liberty pass, N = 8, one typical corner, ideal clock, 4.0 ns target:

| build | cells | area µm² | fmax | worst slack |
|---|---|---|---|---|
| mesh **as shipped** (committed before this phase) | 40,687 | 341,501 | **128.1 MHz** | −3.804 ns |
| mesh, `PIPE = 0` inside the new file | 41,132 | 340,998 | 118.4 MHz | −4.447 ns |
| mesh, `PIPE = 1` | 47,422 | 368,151 | **162.0 MHz** | −2.174 ns |

- **1.26x** against the shipped baseline (128.1 → 162.0), against a predicted 1.8x.
- 1.37x against the same source re-elaborated at `PIPE = 0`.
- **+7.8 % area, +16.5 % cells.**

### The mapper moves, and the report says so

The `PIPE = 0` branch holds the shipped expression character for character, and still maps to
118.4 MHz instead of 128.1 once it sits inside a `generate`. Yosys plus `abc` is a heuristic
over netlist *shape*, and wrapping the same logic in a conditional elaboration changes that
shape. So the two honest comparisons are 1.26x (committed text against pipelined build) and
1.37x (same file, both settings), and the 8 % spread is stated rather than picked from. A
timing claim that quietly chose its baseline would be worth nothing.

## 5. The result that matters: no end-to-end gain

The design is clocked by its **slowest** block. Phase 9 measured `bank_buf_sram` at
**122.8 MHz**; the mesh was already slightly faster than that at 128.1. Pipelining the mesh to
162.0 MHz does not move the design's ceiling, because the ceiling was never the mesh:

| | before phase 12 | after phase 12 |
|---|---|---|
| mesh fmax | 128.1 MHz | 162.0 MHz |
| bank_buf_sram fmax | 122.8 MHz | 122.8 MHz |
| **design clock** | **122.8 MHz** | **122.8 MHz** |
| cycles a digit | 425.8 | 432.5 |
| **µs a digit** | **3.467** | **3.522** |
| digits per second | 288,432 | 284,004 |

**Phase 12 on its own makes the design 1.6 % slower.** The extra cycles are paid and the
frequency ceiling does not move. That is the measured answer to "does pipelining the mesh
help?", and the useful part of it is the diagnosis: the next frequency win is in the buffer's
122.8 MHz path, not in the mesh.

Pipelining becomes worth something the moment the buffer is also lifted above 162 MHz, at
which point this build is 1.26x faster for 1.6 % more cycles. The work is done, tested and
left off by default, waiting for that.

## 6. Reproduce

```
make p12                    # equivalence, 400 images twice, synthesis, timing, the report
python3 hardware/phase12_pipeline.py --images 400
python3 hardware/phase12_pipeline.py --skip-network   # re-measure timing only
```

Writes `reports/phase12_pipeline.json`, including `mapper_sensitivity` and `system`, so the
caveats travel with the numbers instead of living in prose.

## 7. What this phase did not do

- No claim that 162.0 MHz is attainable in silicon: it is this project's Liberty pass with an
  ideal clock, zero wire delay, no parasitics and one typical corner.
- No change to the buffer, which is now the binding block and is where the next frequency work
  has to happen.
- No power number, because there is still no characterised library to compute one from.
