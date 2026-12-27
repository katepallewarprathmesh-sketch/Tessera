# EDA in software: what the RTL actually does

Until this note was written, every RTL file in this repo was reasoned about by
hand and never executed. There was no simulator and no synthesis tool on the
machine, so "the array is bit exact" referred to the JavaScript model, not to
the Verilog. That gap is now closed with a public, root-free toolchain that
runs entirely in software.

## The toolchain

One tarball, no root, no account, no vendor licence:

| tool | version | role |
| --- | --- | --- |
| Icarus Verilog | 14.0 | event simulation of the RTL against a golden model |
| Yosys | 0.72+120 | elaboration, generic synthesis, sky130 mapping |
| Verilator | 5.055 | available for fast cycle-accurate cosimulation |
| sky130_fd_sc_hd | tt 25 C, 1.80 V | standard cell areas, so results can be quoted in um^2 |

```
./chip/tools/get_eda.sh      # fetch the suite into .eda/ (682 MB, ignored by git)
./chip/tools/run_eda.sh sim  # simulate
./chip/tools/run_eda.sh area # synthesise onto sky130 and print area
./chip/tools/run_eda.sh all
```

`.eda/` is deliberately not in git: it is 2.1 GB unpacked and it re-fetches in
about ninety seconds.

## Running the whole network

Beyond the single tile sweep there is now a testbench that executes the entire
network, and two harnesses that check it against Python:

```bash
# whole network in one simulation: preload, run, dump activations and logits,
# then compare every layer against the integer reference. 400 held out images
# take about a minute in fifty simulations of eight.
python3 hardware/rtl_network.py --images 400     # writes reports/rtl_network.json

# the banked store on its own, and the conflict counts the architectural model
# predicts compared against the ones the hardware produces
python3 hardware/rtl_memory.py                   # writes reports/rtl_memory.json

# everything, including both of the above
python3 tests/test_all.py
```

The network testbench is `chip/tb/tb_network.v`. It loads `w.hex`, `a.hex`,
`pb.hex`, `ps.hex`, `psh.hex`, `prelu.hex`, `pnosh.hex` and `psat.hex` from the
working directory, pulses `run` once, waits on a sticky done flag, then writes
`a_dump.txt` (the 3,840 activation words the three layers use), `lo_dump.txt`
(the 80 classifier logits, full fixed point width) and `stats.txt` (cycles, tiles,
zero operands, per layer cycles, requantisation cycles).

Two Icarus behaviours shaped that testbench and are worth knowing before writing
another one. A continuous assign from a memory word, `assign x = mem[addr]`, is
not reliable: every second address reads back `x`. Hierarchical writes into a
child module's memory are not reliable either. The dumps therefore read the
memories hierarchically, and the preload goes through a real host port in
`act_mem.v`.

## What the first simulation found

Three defects, all of them invisible to the JavaScript model, all of them fixed
except the third:

1. **Illegal genvar.** `systolic_array.v` declared `genvar i, j, s` and then used
   `s` as a procedural loop variable inside two `always` blocks. That is 16
   elaboration errors. A genvar may only index a generate loop. Each generate
   block now declares its own `integer s`.

2. **An unpacked array in a port list.** `conv_window.v` exposed
   `output reg signed [W-1:0] win [0:8]`. Icarus accepts it as an extension,
   Yosys refuses to parse it, so the design could never have been synthesised by
   anything. The window is now one packed port, `win_flat[9*W-1:0]`, with lane
   `ky*3+kx` at `win_flat[(ky*3+kx)*W +: W]`. `npu_top.v` was updated to match.

3. **The weight buffer cannot be addressed.** Still open, see below.

A fourth problem was in the testbench, not the hardware. `tb_systolic_array.v`
packed its golden matrix MSB first while the RTL indexes lanes LSB first. The
two reversals cancelled, so the test printed `RESULT: PASS` while actually
proving nothing about the lane mapping. The testbench now computes its golden
matrix at run time from the same stimulus it drives, using plain unpacked
storage and no bit order games, and it checks 200 random tiles plus one tile
built from INT8 extremes.

## Results, produced on the spot

Simulation, N = 4, 8 bit operands, 32 bit accumulators:

```
tiles 200, accumulators checked 3200, MACs exercised 12800
latency 10 cycles per tile
RESULT: PASS
```

The full top elaborates clean under Icarus, 19 ports, all nine RTL files:

```
== elaboration: every RTL file through the full top ==
npu_top elaborates clean (netlist 393K)
```

Generic synthesis of `npu_top`, 8x8 mesh:

| quantity | value |
| --- | --- |
| cells after `synth` | 56,855 |
| wire bits | 70,316 |
| longest topological path | 109 gate levels |

Mapped onto sky130 with `dfflibmap` and `abc -liberty`:

| quantity | value |
| --- | --- |
| mapped standard cells | 51,860 across 74 cell types |
| flip-flops | 6,041 (3,929 `dfrtp_1`, 2,112 `edfxtp_1`) |
| chip area | 444,644 um^2, that is 0.445 mm^2 |
| largest single contributor | the accumulators, 98,319 um^2 of `dfrtp_1` |

That number is the sum of cell counts from the netlist times the areas inside
the liberty file, computed by `chip/tools/eda_area.py`. It is not an estimate and
nothing in it was typed by hand. Two honest limits: sky130 is a 130 nm process,
so this is not a claim about any modern node, and there is no place and route
here, so the figure is cell area without wiring, typically 60 to 70 percent of
the final area.

## Taking the node down

The netlist does not care which process it lands in. Swap the standard cell
library and the same RTL, unchanged, maps to 130 nm, 45 nm and 7 nm. That is
what `run_eda.sh nodes` does: it synthesises the identical `npu_top` three
times, once per library, then adds up the cell areas.

| node | library | cells | flip-flops | cell area | cells/mm^2 | die side at 70 pct use |
| --- | --- | --- | --- | --- | --- | --- |
| 130 nm | sky130_fd_sc_hd, tt, 1.80 V | 51,952 | 6,041 | 444,686 um^2 = 0.4447 mm^2 | 0.12 M | 797 um |
| 45 nm | NangateOpenCellLibrary, typical | 57,505 | 6,041 | 90,742 um^2 = 0.0907 mm^2 | 0.63 M | 360 um |
| 7 nm | ASAP7, 7.5 track, RVT, TT | 48,776 | 6,041 | 6,096 um^2 = 0.0061 mm^2 | 8.00 M | 93 um |

Read the last column as the point: the whole inference engine, front end,
eight by eight mesh, accumulators and requantiser, fits in a square 93
micrometres on a side at 7 nm. At 130 nm it needs 797 micrometres, and the
scaling from one to the other is 72.9 times in area.

Two things in that table are worth more than the headline. The flip-flop count
does not move, because it is a property of the design and not of the process:
6,041 bits, the same in all three columns. And the flip-flops take about a
third of the area at every node, 36.4 percent at 130 nm and 34.5 percent at
7 nm. That fraction is where the next optimisation has to go. The 32 bit
accumulator behind each of the 64 processing elements is the reason, and a
16 bit accumulator is the obvious experiment once accuracy has been rechecked
at that width.

Cell counts barely change with the node, 51,952 against 48,776, which is what
one expects when the logic is dominated by multipliers and adders rather than
by wiring or by buffering.

### What is being claimed and what is not

Area is claimed. It is the sum of cell counts from the netlist that was just
built times the areas inside the library file, all of it computed by
`chip/tools/eda_nodes.py`.

Leakage is printed but not compared. The three libraries do not agree on the
convention: sky130 declares its unit as nW and its per cell values then work
out below 2 pW, Nangate45 gives 79 nW for a single D flip-flop, and ASAP7 has
no per cell figure at all, only per input state groups. Quoting a leakage
winner from those three numbers would be dishonest, so the table compares area
only.

Not claimed: any timing or clock frequency. There is no static timing analyser
on this machine, so the numbers above say nothing about how fast the design
runs. Not claimed either: wiring area or parasitics, since there is no place
and route here. Expect the real die to be one and a half to two times the cell
area. And ASAP7 is a predictive 7 nm kit built for research, not a
manufacturable node, so that column shows how the design scales, not what a
foundry would build for you.

One more honest detail: abc is not bit deterministic. Two runs of the same
script land on cell counts that differ by a few hundredths of a percent, which
is why the sky130 row reads 51,952 here and 51,860 in the section above.

## The open defect

`npu_top.v` reads weights at `wbuf[(cyc_i % 16) * N + i]`. With N = 8, i in
0..7 and `cyc_i % 16` in 0..15, the reachable addresses are 0 to 127. The buffer
is declared `[0:4095]`, so 3,968 of its 4,096 bytes can never be read, and a
model needing 1,928 weights cannot be fed at all.

Synthesis says the same thing from the other side: the 32,768 bit store comes
out of `synth` as 1,024 flip-flop bits, which is exactly 128 words of 8 bits,
the only part of it the design can observe.

This is not a rounding error in an area table. It is the difference between a
mesh that can stream the trained model and one that cannot, and it is the kind
of thing that integration testing would never have caught, because the
JavaScript model does not contain the buffer at all.

The fix needs a decision that belongs to the design, not to the tool: weights
have to be addressed as `layer_base + (k * N) + i`, with `layer_base` supplied
by the sequencer for each layer, and the buffer sized to the largest layer
rather than to a guess. Once that exists, the mesh can be driven with the real
1,928 weights and the cycle count can be re-measured instead of assumed.

## What this changes about the argument

The claim "AI plus VLSI, proven in software" no longer rests on hand reasoning.
For this repo it now means: a trained INT8 model, a bit-exact JavaScript twin,
Verilog that simulates against a golden model computed independently, and a
netlist that maps onto a public PDK with an area in um^2 that anyone can
reproduce with two scripts. No board, no probe, no purchase.
