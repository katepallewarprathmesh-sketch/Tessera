# Workload adaptive MAC optimisation

Four levers applied to one fixed workload, so that any claim about them can be
priced before a line of RTL changes. The workload is the digit strip that the
page already runs, because its cost is known exactly: 2,482 cycles and 104,704
multiplies, reproduced to the cycle by `chip/opt/sim.py`.

Run from the repository root, because it writes `chip/opt/pareto.json`:

    python3 chip/opt/sim.py

## The four levers in code

| lever | what it changes | in the model |
| --- | --- | --- |
| A adaptive allocation | how the 64 PEs are cut up per layer, and whether tile ramps overlap | `Policy.rows`, `Policy.cols`, `Policy.subarrays`, `Policy.pack` |
| B learned sparsity | which multiplies are skipped, and whether skipping shortens the wavefront | `sparsity_headroom()`, `GATED_MACS` |
| C predictive reuse | which weight block stays on chip instead of being refetched | `Policy.weights_resident`, `weight_traffic()` |
| D self learning policy | which A, B, C settings to pick, learned from this simulator | not written, needs the reward from you |

## What the baseline actually wastes

The fixed 8 by 8 mapping runs at 65.9 percent of its PE slots. Per layer:

| layer | cycles | PE slots used | cycles spent filling and draining |
| --- | --- | --- | --- |
| conv 1 | 828 | 39.1 percent | 504 of 828 |
| conv 2 | 1,376 | 83.7 percent | 224 of 1,376 |
| dense | 278 | 57.6 percent | 118 of 278 |

conv 1 is the problem child. Its reduction depth is 9, so on a systolic array it
spends 14 of every 23 cycles filling rows, streaming and draining. Two thirds of
its activity is pipeline overhead, not arithmetic. conv 2 is already at 83.7
percent and there is little to win. The dense layer is bound by its depth of 128
and cannot be improved by reshaping, only by shortening K.

## What the levers are worth, measured

| configuration | cycles | vs baseline | PE slots used | weight bytes | activation bytes |
| --- | --- | --- | --- | --- | --- |
| fixed 8 by 8, today | 2,482 | none | 65.9 percent | 13,088 | 13,856 |
| A only, fastest | 1,732 | 30.2 percent fewer | 94.5 percent | 104,704 | 104,704 |
| C only, least movement | 2,104 | 15.2 percent fewer | 77.8 percent | 1,928 | 13,856 |
| A and C balanced | 1,753 | 29.4 percent fewer | 93.3 percent | 1,928 | 13,856 |

The A only row is the reason the two levers cannot be judged separately. Cutting
rows to 1 to fill the pipeline multiplies weight traffic by eight, because a
weight byte then feeds one multiply instead of eight. The balanced row is the
interesting one: it keeps the resident weight block, so weight traffic falls
from 13,088 bytes to 1,928, and it still takes 29 percent off the cycles. That
is the trade D has to learn, and it is a real one rather than a constant.

## Sparsity, measured rather than assumed

- 894 of 2,304 activation values are exactly zero after ReLU, which is 39 percent.
- 41,801 of 104,704 multiplies are already clock gated, 39.9 percent.
- That saving is power only. The wavefront length is set by how long the operands
  take to travel, not by whether a multiplier toggles, so exact zero gating
  removes no cycles. Anyone claiming otherwise has not read their own datapath.
- The exported weights are dense: 0.0 percent zeros in conv 1, 0.9 percent in
  conv 2 and dense. Structured 2 of 4 is therefore not free. It has to be
  trained in, and accuracy has to be re-proven afterwards, because 21 of 21 drawn
  ones and a 30 of 30 gallery are currently holding.
- If 2 of 4 does hold accuracy, the ceiling is about 827 cycles saved, 33 percent
  of the baseline, from conv 2 and dense. conv 1 has K of 9 and cannot use it.

## What is modelled and what is measured

Measured: the baseline cycles, the multiplies, the gated multiplies, the zero
rates, the weight bytes, the layer shapes, all read from the RTL parameters, the
exported model and a live pass of the page.

Modelled: every configuration other than the baseline. The packed ramp assumes
double buffered skew FIFOs so the next tile's rows enter while the current tile
drains, which is a real RTL change and not yet written. The resident weight
block assumes a buffer of 1,928 bytes on chip, which costs area and has to be
added to the 0.0061 square millimetre figure at 7 nm before anyone quotes it.

## What D needs before it can be written

1. The reward. Cycles alone will pick rows of 1 and eight times the traffic, so
   the objective needs to be energy or cycles times bytes, and I need to know
   which one the project is judged on.
2. The action space. Whether the policy may choose only the per layer allocation
   above, or also the pruning ratio, or the array shape itself, since 8 by 8 is
   an RTL parameter and not a law of nature.
3. Where the policy runs. A learned policy that selects a mapping is a real
   block with a real area cost, so it must be counted, or the paper becomes a
   simulator result pretending to be a chip result.
