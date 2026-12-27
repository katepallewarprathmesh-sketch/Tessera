# Phase 7 — memory and compute, integrated and measured

The question this phase answers is narrow and hard: does giving the network a real
memory system — banked SRAM, double buffering, a DMA that runs ahead — cost anything,
and if it does, exactly what and where. Everything below is simulated RTL or a tool's
output. Analytical numbers are labelled as such and never added to measured ones.

## What was built

| file | what it is |
|---|---|
| `chip/rtl/bank_buf.v` | banked streaming buffer: 128 lines of 64 bits over 16 banks, run time interleave, ping pong, occupancy, conflict and out of range counters |
| `chip/rtl/dma_ctrl.v` | tile launcher and prefetch engine: four deep descriptor queue, two parallel fill streams, promotion gate, starvation / overlap / deferral counters |
| `chip/rtl/npu_top.v` | rewired: the mesh's operands come from the buffers when `BANKED=1`, from the register file when `BANKED=0`, and nothing else differs |
| `chip/rtl/layer_seq.v` | publishes a line aligned window per tile, plus the next tile's window, weight block and a dependency flag |
| `chip/rtl/act_mem.v` | gained one wide read port for the DMA; the eight write ports are untouched because the requantiser produces a row a cycle |
| `chip/tb/tb_bank_buf.v` | unit bench: 184 lane checks over the three real fetch patterns, with hand computed conflict counts |
| `chip/tb/tb_network.v` | whole network; now dumps stall, overlap, conflict, out of range and occupancy counters |
| `hardware/phase7_rtl.py` | six architectures, 400 held out images each, into `reports/phase7_rtl.json` |
| `hardware/phase7_calibrate.py` | the analytical model against the measured RTL, stage by stage |
| `hardware/phase7_synth.py` | Yosys on the new logic, plus a documented attempt at timing |
| `optimizer/memory_policy7.py` | the policy: design space, feasibility masks, measured price |

The datapath — mesh, requantiser, write back, sequencer — is numerically unchanged.
Every configuration below produces bit identical activations and logits to the integer
reference on all 400 held out images, except the one that is meant not to.

## The headline table

400 held out images, 50 batches of eight, mean cycles per batch. All figures RTL
simulated (`reports/phase7_rtl.json`).

| configuration | cycles | vs register file | bit exact | accuracy | starvation | deferral | buffer bits |
|---|---|---|---|---|---|---|---|
| register file, 8R+8W, 2 KB | **3,082** | — | yes | 98.75 % | 0 | 0 | 32,768 in registers |
| banked, one buffer, weights refetched | 5,082 | +64.9 % | yes | 98.75 % | 1,882 | 2 | 32,768 |
| banked, one buffer, weights resident | 4,195 | +36.1 % | yes | 98.75 % | 995 | 2 | 24,576 |
| banked, ping pong, weights refetched | 3,406 | +10.5 % | yes | 98.75 % | 206 | 135 | 32,768 |
| **banked, ping pong, weights resident** | **3,406** | +10.5 % | yes | 98.75 % | 206 | 135 | **24,576** |
| banked, ping pong, 8 banks | 3,406 | +10.5 % | **no** | **53.25 %** | 206 | 135 | 24,576 |

Three things in that table are the phase's actual results.

**The register file is not a baseline, it is a ceiling.** 3,082 cycles is what a memory
system that can serve sixteen accesses a cycle would give you. It cannot be built at
2,048 bytes. The realisable system costs 324 cycles more, and the next section says
where every one of them goes.

**Weight residency is free performance in the configuration that has no slack.** One
buffer and weights refetched is 5,082. One buffer with the weights left in place is
4,195. That is 887 cycles, 17.5 %, from a policy decision, verified bit exact. It is the
only lever in this phase that moved cycles by a double digit percentage.

**Eight banks is not a slower design, it is a wrong one.** Same 3,406 cycles, no counter
moving, accuracy 53.25 %. Detail below, because it is the most instructive failure here.

## Where the 324 cycles go

Measured decomposition of one batch of eight images, cycles. Every entry except "launch
gaps" is a counter in the RTL; the launch gaps row is the residual after the others are
subtracted, and it comes to 108 = 54 tiles × 2.

| | register file | one buffer | ping pong |
|---|---|---|---|
| mesh, `2N + klen - 1` a tile | 2,542 | 2,542 | 2,542 |
| requantisation | 432 | 432 | 432 |
| tile hand off | 108 | 108 | 108 |
| starvation | 0 | 1,882 | 206 |
| start up fill | 0 | 10 | 10 |
| launch gaps | 0 | 108 | 108 |
| **total** | **3,082** | **5,082** | **3,406** |

Per layer, the penalty against the register file:

| layer | register file | one buffer | ping pong |
|---|---|---|---|
| conv1 | 1,224 | 1,726 (+502) | 1,306 (+82) |
| conv2 | 1,552 | 2,784 (+1,232) | 1,659 (+107) |
| dense | 306 | 572 (+266) | 441 (+135) |

double buffering, the 206 starvation cycles are concentrated where the dependency is
real: the two layer boundaries, where the first tile of a layer cannot be fetched until
the previous layer's last tile has written back, and the 72 line weight block of conv2's
opening tile has to land before the mesh can start. That is a property of the layer
schedule, not of the bank count, and no amount of buffering removes it.

## The eight bank failure, in detail

The design was written expecting eight banks to be enough. It is not, and the way it
fails is worth recording:

- conv2 fetches eight pixels of a six wide map. Their lines are **0,1,2,3,6,7,8,9** — the
  row stride is 48 words, six lines, so the pattern is not the eight consecutive lines
  the design assumed.
- Modulo 8 that is banks 0,1,2,3,6,7,0,1: two collisions a fetch.
- `bank_buf` grants a lane a bank for one fetch a cycle. A lane that loses arbitration
  keeps whatever its output register held from the last cycle, and the mesh multiplies
  with it.
- So the cycle count does not change, the stall counters do not change, and the answers
  are wrong. Over 400 images that is 53.25 % accuracy instead of 98.75 %.
- Modulo 16 the pattern is eight distinct banks and everything is exact.

The unit bench pins the count down independently: `tb_bank_buf.v` drives lines
0,1,2,3,6,7,8,9 into both a sixteen bank and an eight bank instance and expects 0 and 2
conflicts, and gets 0 and 2. The policy's feasibility mask computes the same numbers
analytically and refuses eight banks before any simulation.

That mask is the phase's clearest demonstration of the point of measuring: the
analytical model in `hardware/memory_arch.py` said eight banks and sixteen banks cost
the same, because it models a conflict as a fetch that takes longer. Hardware that
returns stale data instead of stalling looks identical to a model. Only the RTL and the
comparison against the reference distinguishes them.

## Bugs the integration found

Each of these was in code that looked right, and each was found by a measurement rather
than by reading.

1. **The mesh raised `out_valid` twice.** `systolic_array`'s cycle counter runs on after
   a tile until the next start, which was harmless when tiles were back to back. With
   the memory system inserting a gap of tens of cycles, the counter walked through the
   *next* tile's larger latency and raised `out_valid` again: a tile retired that never
   ran, and every tile after it was one behind. Fixed in `npu_top` by accepting one
   frame per launch.
2. **A swap during an in flight fill wrote the wrong buffer.** `not front` moves when
   `front` flips, so promoting mid fill sent the remaining lines into the buffer the
   mesh was reading. Promotion now waits for the fill to land.
3. **Readiness without a tile id.** A fill that was one tile behind satisfied "the
   buffer is ready" and started the mesh on the previous tile's operands. The dense
   layer came out as unknown values. Every fill now carries the id of the tile it builds.
4. **A one slot prefetch queue deadlocked at every layer boundary.** A deferred fill
   could not start until the producer retired, and the successor's descriptor arrived one
   cycle later and overwrote it. The queue is four deep and the deferral test counts
   retirements rather than watching for "somebody finished".
5. **Conflict and out of range counters under reported.** Two lanes colliding in one
   cycle issued two non blocking increments to the same register and the second
   overwrote the first, so a fetch with two conflicts counted one. The unit bench
   expected two and got one; the counters now accumulate and commit once a cycle.
6. **Occupancy described the wrong buffer.** The fill counter tracked the buffer being
   written while the reader cares about the one being read, so `oob` fired on every read
   of a tile that was still loading. Occupancy is now latched on promotion.
7. **Idle reads inflated the counters.** The read port is enabled all the time and the
   addresses are stale between tiles, which produced 9,579 phantom out of range reads
   before a tile had even run. Counting is gated on a tile being live.
8. **The interleave granule aliased.** Shift 4 separates the dense lanes and was the
   original choice; with 16 banks over 128 lines a bank holds 8 lines, so a granule of
   16 aliases two lines into one slot and corrupts the layer silently. Shift 3.

## What the tools can and cannot say about timing

Task 6 asked for timing. The answer is no, and here is the evidence rather than an
assertion:

- `sta`, `opensta` and `OpenSTA` are not on this machine and `pip download opensta` has
  no matching distribution.
- Yosys does ship an `sta` command. `help sta` shows it takes no liberty argument.
- Run against the mapped sky130 netlist it prints `Cell type 'sky130_fd_sc_hd__and2_0'
  not recognised` for every cell, and then `No timing paths found`.
- Without delay models there is no slack, no critical path and no frequency, and this
  project does not invent one.

The attempt is recorded in `reports/phase7_synthesis.json` under `timing`, with the
tool's own output.

## Synthesis of the new logic

Mapped to sky130 HD, per cell areas summed from the liberty. Area is logic only and is
an estimate: no placement, no routing, no timing.

| design | generic cells | mapped cells | flops | multipliers | adders | area µm² |
|---|---|---|---|---|---|---|
| systolic_array, N=8, reference | 1,010 | 38,355 | 3,536 | 64 | 66 | 349,869 |
| bank_buf, 16 banks, ping pong | 8,616 | 145,999 | 17,098 | 0 | 46 | 1,585,628 |
| bank_buf, 16 banks, one buffer | 5,218 | 96,388 | 8,905 | 0 | 37 | 838,091 |
| bank_buf, 8 banks, ping pong | 8,078 | 166,719 | 16,842 | 0 | 46 | 1,567,365 |
| bank_buf, control logic only | 2,314 | 20,557 | 1,738 | 0 | 37 | 163,278 |
| dma_ctrl | 514 | 2,391 | 757 | 0 | 15 | 30,676 |
| npu_top, register file | 413,380 | — | — | 107 | 263 | — |
| npu_top, banked ping pong | 432,696 | — | — | 139 | 502 | — |

Two things to read carefully in that table.

**The buffer's storage is in the flop count.** Yosys infers no memory for `bank_buf`: the
read is a byte select out of a fetched line and no `$mem` pattern matches that, so the
16,384 bits of two buffers are built as flip flops, which is most of the 1.59 mm². That
is not how it would be built. The `control logic only` row synthesises the same buffer
with eight lines instead of a hundred and twenty eight, where the storage is small
enough not to dominate, and puts the control, the lane crossbar and the conflict logic
at 163,278 µm² — about half a mesh. The storage it should be is 32,768 bits of SRAM,
listed as a macro requirement in `MEMORY_ARCHITECTURE.md`.

**Neither new module contains a multiplier.** `dma_ctrl` and `bank_buf` are 0
multipliers each; the whole network's generic count rises from 107 to 139 only because
the banked path adds index arithmetic in the glue, not datapath. One real fix came out
of this: the bank mapping was written with `/` and `%` against a run time granule, which
Yosys turned into variable dividers. It is a shift and a mask now, exact for power of
two geometries, and `tb_bank_buf.v` checks the equivalence.

Mapping the whole network exceeds the compute budget here — `npu_top` flattens to
413,380 to 432,696 generic cells, most of them the multi port activation store — so the
whole network is reported at the technology independent level only and the table says so.

## What this phase did not achieve

- **No cycle improvement over the register file path**, and none is possible: the
  register file hides everything, which is why it is not buildable. The honest claim is
  that the realisable memory system costs 10.5 % over an unrealisable ideal.
- **No frequency and no power**, for the reason above. Nothing in this repository has
  ever been converted from cycles to seconds.
- **No replay path for bank conflicts.** The policy guarantees zero conflicts instead.
  A design that wanted fewer banks would need replay, and would pay for it in cycles.
- **The layer boundary stall is not fixed**, only located and counted: 206 cycles of
  starvation in the double buffered build, all of it at the two boundaries and the
  opening weight block. A split stream deferral, which would start the weight fill of a
  layer opening tile before its activations are available, is identified and estimated
  at roughly 96 cycles but was **not** built or measured, so it is not claimed.

## Reproducing

```
export PATH=$HOME/.cache/eda/oss-cad-suite/bin:$PATH
make net            # whole network, register file path, 400 images, bit exact
make mem            # banked buffer unit bench
make p7             # all six architectures, 400 images each, ~20 minutes
make p7-cal         # calibration, needs the sweep above
make p7-synth       # Yosys on the new logic, ~10 minutes
make p7-policy      # the policy and its feasibility masks
python3 tests/test_all.py            # 58 checks, 14 of them new in this phase
```

The new checks are the ones that would have caught the bugs above without a human
reading a waveform: the analytic conflict count for each real fetch pattern, the three
feasibility rules, the residency anchors, the policy's choice, and a comparison of the
report files against the numbers stated in this document.

Reports land in `reports/phase7_rtl.json`, `phase7_calibration.json`,
`phase7_synthesis.json` and `phase7_policy.json`.
