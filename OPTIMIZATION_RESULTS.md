# Optimisation results — what the search chose, and what the hardware said

Five architectures, identical workloads, identical input data, all RTL simulated over
the same 400 held out images. The question was whether an optimised memory and compute
configuration beats a strong conventional baseline. The answer, with the reasoning in
front of it, is:

- against the **realisable** baselines, yes: 17.5 % fewer cycles than the conventional
  single buffered build, and 25 % less buffer storage at identical cycles than the
  conventional double buffered build;
- against the **register file** path, no, and none is possible — that path is not
  buildable;
- and the most valuable thing the search did was **refuse** a configuration the
  analytical model liked and the hardware cannot do, which would have shipped 53 %
  accuracy.

None of the gains below are analytical. Every row is a simulation, and every simulation
is checked bit for bit against the integer reference for conv1, conv2 and the logits.

## The workloads

400 held out MNIST test images, the 50 batches of eight the whole-network bench has
always run, through `chip/rtl/tb/tb_network.v`. Identical weights, identical
requantisation parameters, identical tile plan in every configuration: 36 conv1 tiles,
16 conv2 tiles, 2 dense tiles, 54 a network. The datapath is not modified in any row, so
every difference is a memory difference.

## The five configurations

| # | configuration | label | cycles | vs best conventional | bit exact | accuracy |
|---|---|---|---|---|---|---|
| 1 | register file, 8 read + 8 write ports | reference ceiling, not buildable | 3,082 | −10.5 % | yes | 98.75 % |
| 2 | banked, one buffer per stream, weights refetched | naïve single buffer | 5,082 | +49.2 % | yes | 98.75 % |
| 3 | banked, one buffer, weights resident | **policy: single buffer** | **4,195** | +23.2 % | yes | 98.75 % |
| 4 | banked, ping pong, weights refetched | **strong conventional baseline** | **3,406** | — | yes | 98.75 % |
| 5 | banked, ping pong, weights resident | **policy: chosen** | **3,406** | 0 % | yes | 98.75 % |
| — | banked, ping pong, 8 banks | infeasible, kept as evidence | 3,406 | 0 % | **no** | **53.25 %** |

Row 4 is the baseline the search has to beat, and it is a strong one: sixteen banks, one
tile of prefetch, both streams filled in parallel, a DMA that is never idle while there
is work. It is what a careful engineer writes first. Row 5 is what the policy selects.
It matches row 4 on cycles and beats it on everything else.

## Why row 5 is the chosen configuration

The objective is a weighted sum over the six things the phase was asked to report:
end to end cycles, MAC utilisation, memory stalls, SRAM capacity, data movement, and
logic area. Measured and derived values:

| configuration | cycles | stall cycles | MAC util | buffer bits | weight traffic per network | control area µm² |
|---|---|---|---|---|---|---|
| 2, one buffer, refetched | 5,082 | 1,882 | 50.0 % | 32,768 | 1,928 weights × 54 tiles | 163,278 × 2 streams |
| 3, one buffer, resident | 4,195 | 995 | 60.6 % | 24,576 | 1,928 weights × 3 layers | 163,278 × 2 |
| 4, ping pong, refetched | 3,406 | 206 | 74.6 % | 32,768 | 1,928 × 54 | 163,278 × 2 |
| 5, ping pong, resident | 3,406 | 206 | 74.6 % | **24,576** | **1,928 × 3** | 163,278 × 2 |

MAC utilisation is mesh cycles over total cycles: 2,542/3,406 = 74.6 %, 2,542/4,195 = 60.6 %, 2,542/5,082 = 50.0 %. Row 5 keeps it,
halves the weight buffer, and cuts the weight traffic by a factor of eighteen, because
every tile of a layer reads the same block and the block only has to cross the interface
once a layer.

Where residency earns its keep, per layer, measured (`reports/phase7_rtl.json`):

| layer | one buffer, refetched | one buffer, resident | saving |
|---|---|---|---|
| conv1 | 1,726 | 1,559 | −167 |
| conv2 | 2,784 | 2,064 | −720 |
| dense | 572 | 572 | 0 |
| total | 5,082 | 4,195 | −887 |

conv2 gains most because its weight block is 576 bytes against conv1's 72 and the dense
layer's single 1,024 byte block is fetched once either way. The dense layer gains
nothing at all, which is the useful sanity check: with two tiles there is almost no
refetch to remove.

The price is that residency requires the weight buffer to stop ping ponging, which is
only legal because the weight block is constant across a layer. The activation stream
still ping pongs, because activations are not. Residency also cuts the fill traffic
from 2,026 to 1,139 cycles in the double buffered build and the overlap from 1,573 to
687, which is where the buffer storage and the interface energy go.

## The configurations the masks refused

`optimizer/memory_policy7.py` enumerates 16 combinations of bank count, buffer count and
weight residency. Four survive. The other twelve are refused, and the reasons are the
substance of the phase:

| banks | refused because |
|---|---|
| 4 | conv1's fetch costs 1 conflict at 4 banks |
| 8 | conv2's eight lanes land on lines 0,1,2,3,6,7,8,9, which is two conflicts at 8 banks |
| 32 | the interleave granule of 8 exceeds the 4 lines in a bank: it aliases |

The second row is the important one. The analytical model priced 8 banks the same as 16,
because it charges a conflict as a fetch that takes an extra cycle. In this design a
conflict does not cost a cycle: the losing lane keeps the value its output register
already held, and the mesh multiplies with it. Measured, at 8 banks:

- cycles: 3,406 — identical
- starvation: 206 — identical
- conflicts: 2 a fetch in conv2, 3,968 over a batch, from the buffer's own counter
- conv1: bit exact. conv2: 97 of 2,048 values wrong. accuracy 53.25 % against 98.75 %

So the feasibility mask is not decoration. It is the difference between a 98.75 %
network at 3,406 cycles and a 53.25 % network at 3,406 cycles, and only the mask and the
reference comparison can tell them apart.

## The comparison against the old analytical results

The earlier phases produced a joint mapping and allocation study that reported gains of
up to 9.7 % on cnn3 from joint memory and compute selection (`reports/memory_joint.json`)
and a 13.75 % objective gain at a 2 KB memory (`reports/policy_reliability.json`). Those
were analytical results on a model of the memory system. They are not contradicted by
this phase; they are simply not comparable to it, because the model they used prices a
bank conflict as a slower fetch and the hardware does not behave that way.

Where this phase disagrees with the model, the hardware is right, and the disagreement
is now recorded in `reports/phase7_calibration.json`:

| model | predicted | measured | why they differ |
|---|---|---|---|
| shipped closed form, weights resident, 8 banks, ping pong | 3,082 | 3,082 on the register file path | it happens to describe a memory system that hides everything |
| same model with weights refetched every tile | 4,220 | 3,406 | the model moves a tile's tap count; the hardware moves each distinct line once and reuses it |
| same model, one buffer | 7,086 | 5,082 | same reason, plus the model has no notion of a start up fill or a launch latency |

The model is 24 % pessimistic on the double buffered build and 39 % pessimistic on the
single buffered one. It is not wrong about the direction of anything; it is wrong about
the traffic, because a window is not a tile.

## What did not improve, and the one lever that was left on the table

- **The layer boundary stall is untouched.** 206 cycles of starvation in the chosen
  build, all of it at the two layer boundaries and the opening weight block of each
  layer. The dependency is real: conv2's first tile reads conv1's output, which is still
  being written back.
- **A split stream deferral would attack it.** The weight block of a layer opening tile
  does not depend on the previous layer, so it could be fetched while the last tile of
  the previous layer computes, leaving only the 24 line activation window to wait for.
  Estimated at roughly 96 cycles. **Not built, not measured, not claimed.**
- **A deeper prefetch has nothing to do.** The fill already hides behind compute in the
  double buffered build; a third buffer would add 8,192 bits and zero cycles.
- **Fewer MAC rows for the small K layers** (a 2 row mesh for conv2 and dense) is a real
  lever from the earlier analysis and is still unbuilt, because it changes the datapath
  and the datapath is frozen in this phase.

## Reproducing every number here

```
make p7          # six architectures x 400 images, writes reports/phase7_rtl.json
make p7-cal      # calibration, writes reports/phase7_calibration.json
make p7-policy   # the masks and the choice, writes reports/phase7_policy.json
make p7-synth    # Yosys on the new logic, writes reports/phase7_synthesis.json
```

The 8 bank row is `banked_double_8banks` in `reports/phase7_rtl.json`, which records
`bit_exact: false` and the accuracy along with everything else. It is in the report
because a design that fails is data.
