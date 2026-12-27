# Phase 8 — SRAM compatible memory, and the proof that it did not change anything

Phase 7 ended with a number that could not be taken seriously: the streaming buffers
synthesised to **1.59 mm²** of which almost all was flip flops, because Yosys infers no
memory for a byte selected read. Sixteen thousand bits of storage were being built out of
registers. This phase rebuilds the buffers the way a memory really is built, and then
shows that the network's behaviour is unchanged to the cycle.

## The macro interface, against the bank diagram

`chip/rtl/sram_1r1w.v` is one bank. Its pins map onto the standard bank structure:

| pin | the block it drives |
|---|---|
| `clk` | address MS-flops on both ports, and the input data MS-flops |
| `waddr[AW-1:0]` | row predecoder, decoder, wordline driver |
| `wdata[DW-1:0]` | input data latch, then write driver |
| `wmask[DB-1:0]` | column mux select, one bit per byte |
| `we` | write driver enable, after precharge |
| `raddr[AW-1:0]` | a second address MS-flop, feeding the same decoder tree |
| `re` | sense amp enable, and the tri gate array driving the data bus |
| `rdata[DW-1:0]` | sense amp outputs, registered |

What is modelled and what is abstracted, because the difference is where a memory
compiler would come in:

- **Modelled:** one access per cycle and only one; registered read data, one cycle from
  address to data; a byte write mask; the read and write ports being independent but
  never both active on a bank in the same cycle.
- **Abstracted:** precharge, bit line equalisation, sense amplifier timing, the 6T cell
  itself. A real macro datasheet gives one access time and one clock-to-out; the model
  gives one cycle of latency, and Phase 9 prices that cycle as an explicit assumption
  (0.5 ns clock to out) rather than pretending it is free.
- **Not available:** an extracted macro. There is no OpenRAM, no memory compiler and no
  SRAM macros in the PDK cache here (`ls ~/.cache/pdk` has one liberty file). So the
  macro area, access time and power are *not* measured, and the report says so. What is
  measured is the logic around the macros, which is the part the RTL decides.

Under `SYNTHESIS` the module is empty and attribute marked, so Yosys keeps the instance
and does not build storage flops for it. That is what makes the area comparison below
honest instead of an artefact.

## The buffer, rebuilt

`chip/rtl/bank_buf_sram.v` has the same ports, mapping, counters and cycle behaviour as
`bank_buf.v`, and nothing in it is a storage register:

- **storage:** `BANKS × NCOPY` macro instances of `LINES/BANKS` lines each — 32 instances
  for the activation buffer, 16 for the resident weight buffer
- **fill:** one line a cycle into one bank, so one write port, no arbitration
- **read:** up to eight lanes a cycle, arbitrated so no two lanes take the same bank for
  different lines, one read port per bank
- **output:** the macro's registered data, then a byte select — the column mux in front
  of the tri gate array

`bank_buf_any.v` selects between the behavioural and the macro build with one parameter,
so `npu_top` carries both and `SRAM=1` picks the real one.

## The equivalence proof

It is not enough for the two buffers to look alike. `chip/tb/tb_sram_equiv.v` drives both
with identical stimulus and compares **every lane whose valid bit is set, every cycle**,
against a third reference model as well:

- fills in window order, prime and swap, including a swap during a fill
- all three real fetch patterns: conv1's eight consecutive words, conv2's eight pixels
  of a six wide map (lines 0,1,2,3,6,7,8,9), dense's eight rows sixteen lines apart
- both granules a layer uses, 0 and 3
- a deliberate conflict: eight lanes sixteen lines apart at granule 1, which fold onto
  one bank, so the grant pattern and the conflict counter are compared too

```
SRAM EQUIV  compared 235 lane reads, errors 0, cycles 235
counters    conflicts 11  oob 34  reads 35  (both agree)
SRAM_EQUIV PASS
```

Then the whole network, 400 held out images, macro build against behavioural build:

| | cycles | bit exact | accuracy | starvation | deferral | fill | overlay | conflicts |
|---|---|---|---|---|---|---|---|---|
| behavioural, ping pong, resident weights | 3,406 | yes | 98.75 % | 206 | 135 | 1,139 | 687 | 0 |
| **macro build** | **3,406** | **yes** | **98.75 %** | **206** | **135** | **1,139** | **687** | **0** |

Identical on every counter. `reports/phase8_rtl.json` is the full 50 batch record.

## What it costs and what it saves

Same buffer, both builds, mapped to sky130 HD, macros blackboxed so the storage is not
counted as logic either way:

| build | cells | logic µm² | storage flops | macro instances |
|---|---|---|---|---|
| behavioural, memory mapped (Phase 7) | 145,999 | 1,585,628 | 17,098 | 0 |
| behavioural, memory kept (`memory -nomap`) | 9,349 | 76,211 | 714 | 1 unmapped `$mem` |
| **macro build** | 13,074 | **97,650** | 195 | **32** |

Read that table carefully, because the middle row is a trap: with `memory -nomap` the
behavioural array stays a single unmapped `$mem` cell and its area silently disappears
from the count. The honest comparison is the first row against the third.

So the logic moves from **1.59 mm² to 0.098 mm²**, and the 16,384 bits it used to build
out of flops become 32 macro instances. The remaining 195 flops are the counters, the
occupancy tracking and the lane pipeline — the things that genuinely are registers.

The extra 3,725 cells of logic are the cost of the crossbar and the arbitration: a lane
must be able to reach any of sixteen banks, which is a 16:1 mux of 64 bits per lane, and
that is real logic that a register file did not need because it had a port per lane.

## The part of the memory that is still not SRAM

`act_mem.v` is unchanged and it is not SRAM compatible: eight write ports from the
requantiser, eight read ports, and one wide combinational read for the DMA. Eight ports
is a register file. What it would take, precisely:

- **writes:** the eight words a row are consecutive, but a row starts at an arbitrary
  offset (`row × cols`, with cols of 6, 4 and 8), so a row can straddle two lines. Coalescing
  them into line writes with a byte mask costs at most two cycles per row, and the
  requantiser produces one row per cycle, so it would add cycles that Phase 7 measured as
  zero.
- **reads:** the eight read ports are unused in the banked build — the mesh reads the
  streaming buffers, and the store only serves the DMA's wide read and the host port.
  Wiring them off removes seven of the eight ports outright.
- **the wide read** stays: eight words a cycle is what the fill engine needs, and a
  macro with a 64-bit read port provides exactly that.

That is a contained change and it is listed in `GAP_ANALYSIS.md` with the number it would
cost. It was not done in this phase because the change alters the requantiser's write
schedule, which is the schedule every measured cycle count in this project depends on.

## Reproducing

```
make memequiv     # the equivalence bench: both buffers, same stimulus
make netsram      # the whole network on the macro build
make p8           # 400 images on the macro build, writes reports/phase8_rtl.json
python3 hardware/sta.py --design bank_buf_sram    # timing on the new logic
```
