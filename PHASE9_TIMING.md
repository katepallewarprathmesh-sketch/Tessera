# Phase 9 — timing, finally, and exactly how far to trust it

Every phase of this project has said "no frequency". This phase removes that gap, and it
also states the limits of what replaced it, because a timing number from an unvalidated
tool is worse than no number at all.

## Why OpenSTA is not here

| tool | status on this machine |
|---|---|
| OpenSTA | not installed; `pip download opensta` has no matching distribution; no package manager here has it |
| Yosys `sta` | present, but takes no liberty argument — `help sta` lists its options and none of them is `-liberty`. Run on a mapped netlist it prints `Cell type 'sky130_fd_sc_hd__and2_0' not recognised` for every cell and then `No timing paths found` |
| Verilator | gives cycles, not delays |
| ABC | maps for a delay target but reports delay in its own abstract units |

So there are two honest options: keep saying "no frequency", or build the analysis. This
phase builds it and validates it, and labels every number with what it does not include.

## What was built: `hardware/sta.py`

A Liberty driven arrival time pass over a mapped Yosys netlist.

- **library:** 428 cells parsed from `sky130_hd.lib` in 0.9 s — NLDM `cell_rise`/`cell_fall`
  and `rise_transition`/`fall_transition` tables, pin capacitances, and the `setup_rising`
  and `hold_rising` constraint tables on the flop data pins
- **propagation:** topological order, per net and per transition, bilinear interpolation of
  the tables with clamping at the edges, unateness honoured (`negative_unate` swaps the
  transition), the load of a net summed from every sink's pin capacitance
- **checks:** setup slack at every flip flop against `period − setup(data slew, clock slew)`,
  hold slack, worst path trace with its start and end points
- **flops found:** 1,082 in `dma_ctrl`, 195 in the macro buffer, 1,136 in the mesh

## How it is validated

Four checks, all of which can fail, all in the test suite:

1. **The library's own table entry comes back exactly** when queried at a grid point —
   catches interpolation that is off by a row or a column.
2. **Delay is monotone in load** and **monotone in input slew** on the real inverter tables.
3. **Slack scales exactly with the clock period.** Run the same netlist at 4 ns and 2 ns and
   the worst slack must differ by exactly 2 ns. It does; anything else means the required
   time is being computed with a stray constant in it.
4. **A hand-built chain gives the hand-computed answer.** Ten inverters with a stated load,
   compared against the sum of the library lookups computed separately.

What it is not: it has **no wire delay, no parasitics, no cross talk, ideal clocks with no
skew or jitter, and a single library corner**. Every number below is therefore an
**optimistic upper bound** on frequency. It is a first-order estimate from a real library,
not a signoff.

## Results

Mapped to sky130 HD with ABC, flattened, two mappings each. Area is the sum of liberty
cell areas, no placement and no routing.

| design | mapping | cells | area µm² | worst slack at 4 ns | highest clock |
|---|---|---|---|---|---|
| `dma_ctrl` | area | 2,493 | 31,021 | +0.730 | 305.8 MHz |
| `dma_ctrl` | delay target 500 ps | 2,475 | 30,604 | +0.192 | 262.6 MHz |
| `bank_buf_sram` (macro build) | area | 12,668 | 95,368 | −4.146 | 122.8 MHz |
| `bank_buf_sram` (macro build) | delay target 500 ps | 12,670 | 94,928 | −5.131 | 109.5 MHz |
| `systolic_array` N=8 | area | 40,687 | 341,501 | −3.804 | 128.1 MHz |
| `systolic_array` N=8 | delay target 500 ps | 42,675 | 327,152 | −4.217 | 121.7 MHz |

Three things to read out of that table.

**Asking ABC for a 500 ps target made every design slightly worse.** That is a tool result
and it is reported as one: without an SDC-style constraint set, `abc -D` does not have the
information to trade area for speed here, and the area mapping wins. No frequency claim in
this project rests on the delay mapping.

**The whole design runs at about 120–128 MHz and the memory is not the limiter.** The mesh
at 128.1 MHz and the macro buffer at 122.8 MHz are within 5 % of each other, both limited
by combinational depth in an un-pipelined datapath: the mesh's accumulate chain runs
through all eight rows of PEs, and the buffer's 16:1 crossbar plus byte mux sits between the
macro output register and the lane register. Making the memory faster would buy nothing.

**The buffer needed one closure iteration.** The first timing run put `bank_buf_sram` at
**84 MHz**, with the worst path through the read arbitration — the textbook
"first lane to want this bank wins" loop is a serial chain eight comparators deep with a
running table of taken banks, and it sat in front of the macro address pins. The same rule
is available with pairwise comparisons only (no variable index, nothing that becomes a
mux):

```
first[l]      = no lower numbered lane wants lane l's bank
same[l]       = some winning lane wants lane l's bank and the same line
grant[l]      = r_en and (first[l] or same[l])
bank_raddr[b] = OR of the slots of the lanes that won bank b
```

That is the same grant rule, which the equivalence bench confirmed still passes with zero
errors on 235 lane reads, and it took the buffer from **84 MHz to 122.8 MHz** and the
mapped cell count from 16,143 to 12,668. The network was re-run afterwards and is still
bit exact at 3,406 cycles.

## What that means end to end

3,406 cycles per batch of eight images at 120 MHz is 28.4 µs a batch, **3.55 µs an image**,
about 282,000 images a second. Treat that as an order of magnitude: it inherits the
optimistic assumptions above, and the mesh's own clock is the binding one.

The mesh is also where the next real opportunity is: its critical path is the accumulate
chain through all eight rows, which a single pipeline register in the middle of the array
would halve — at the cost of one extra cycle of latency per tile, which is 54 cycles on
3,406. That is a datapath change and it is listed in `GAP_ANALYSIS.md`, not done here.

## Reproducing

```
python3 hardware/phase9_timing.py     # both mappings on three designs, writes the report
python3 hardware/sta.py --design systolic_array --period 4.0
```

Needs the OSS CAD Suite on `PATH` for `yosys` and `abc`. Result: `reports/phase9_timing.json`.
