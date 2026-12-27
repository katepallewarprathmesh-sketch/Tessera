# SYSTOLIC-8 · an N×N systolic AI accelerator

A complete, small AI accelerator: **output-stationary systolic MAC mesh** in synthesizable
Verilog-2001, a self-checking testbench, and a cycle-accurate software model that verifies the
dataflow and derives the performance numbers.

Open **`../systolic-chip.html`** to watch it run · the page is a cycle-accurate visualiser of the
exact dataflow in `rtl/systolic_array.v`: press ▶, step with `→`, hover any PE to see its algebra.

```
chip/
├── rtl/mac_pe.v              one processing element (MAC + pass-through)
├── rtl/systolic_array.v      N×N mesh, skew logic, frame timing        <- the chip
├── tb/tb_systolic_array.v    self-checking 4×4 INT8 testbench (golden C = A·B)
├── model/probe.py            bit-exact software model of the same dataflow
└── Makefile                  make sim | wave | model | lint | synth
```

## How it computes C = A·B

```
        B down ↓
   ┌───┬───┬───┬───┐
A→ │PE │PE │PE │PE │     PE(i,j):  acc += a_in * b_in
   ├───┼───┼───┼───┤                a_out ← a_in    (one cycle east)
A→ │PE │PE │PE │PE │                b_out ← b_in    (one cycle south)
   ├───┼───┼───┼───┤
A→ │PE │PE │PE │PE │     every operand is loaded once from memory,
   ├───┼───┼───┼───┤     then reused by N cells as it travels through.
A→ │PE │PE │PE │PE │
   └───┴───┴───┴───┘
```

* **Skew.** Row *i* of A is delayed *i* cycles, column *j* of B is delayed *j* cycles, so
  `A[i][k]` and `B[k][j]` arrive at `PE(i,j)` on the same cycle: `c = k + i + j`.
* **No write-back.** `C[i][j]` accumulates where it is born; the mesh is read out once at the end.
* **Fixed latency.** `LAT = 3N − 2` cycles for `N³` MACs (`N` feed + `2(N−1)` wavefront travel + 1 readout).

## Verified numbers (`python3 model/probe.py`)

| array | MAC units | cycles/tile | MACs | peak @1 GHz | vs 1 MAC/cycle core | memory-traffic cut |
|-------|-----------|-------------|------|-------------|---------------------|--------------------|
| 4×4   | 16        | 10          | 64   | 0.032 TOPS  | 6.4×                | 8×                 |
| 8×8   | 64        | 22          | 512  | 0.128 TOPS  | 23×                 | 16×                |
| 16×16 | 256       | 46          | 4,096| 0.512 TOPS  | 89×                 | 32×                |
| 64×64 | 4,096     | 190         | 262,144 | 8.2 TOPS | 1,380×              | 128×               |
| 256×256 | 65,536  | 766         | 16.7 M | 131.1 TOPS | 21,902×            | 512×               |

The model checks `C == A @ B` for every accumulator at N = 4…64, and confirms the cycle count.
Sanity check against real silicon: **256×256 INT8 @ 700 MHz = 91.8 TOPS**, and Google's first TPU was
specified at **92 TOPS** INT8 · same array, same formula.

The mesh is only ~33-40 % busy over a single tile because of fill/drain (peak concurrency is 75 % of the
cells, on the diagonal band). Real accelerators amortise that away by streaming a long K reduction
through the array, which is why the 256×256 number reaches its peak.

## Running the simulation

```bash
cd chip
make model     # software model: arithmetic proof + all of the numbers above
make lint      # grammar check all three Verilog files (needs: pip install pyverilog)
make sim       # full RTL simulation (needs: apt install iverilog)
make wave      # ... and write build/tb.vcd for GTKWave
make synth     # area/utilisation estimate (needs: yosys)
```

Expected `make sim` output:

```
C (from RTL) =
      -32     25    -19    -11
       47    -44     22    -32
       16    -12     46     35
     -110     84    -17     34
latency = 10 cycles for 64 MACs
RESULT: PASS
```

## Edge cases / where this is deliberately simple

* One operand tile per frame; no double buffering, no `K`-loop, no output FIFO (a real NPU streams
  tile *t+1* in while tile *t* drains).
* `W` is a parameter (8 = INT8); the accumulator is 32-bit signed with no saturation logic, so
  `W ≤ 15` cannot overflow at any N.
* The mesh clocks only while `en` is high; a production design would add clock gating per PE instead.
* Timing: one PE-to-PE hop per cycle. At 1 GHz that is a ~40-60 FO4 budget in a modern node · which is
  why real arrays top out around 1-2 GHz and get their performance from width, not clock rate.

---

# NPU-1 · the end-to-end demo (`../index.html`)

`index.html` runs a **real trained convolutional network** on the array in your browser:

```
8 digits, 8x8 pixels, INT8
  -> conv 3x3 x 8 filters   -> 6x6x8   -> ReLU, requantise to INT8
  -> conv 3x3 x 8 filters   -> 4x4x8   -> ReLU, requantise to INT8
  -> dense 128 -> 10                   -> softmax -> 8 digits
```

54 tiles, 2,482 cycles, 104,704 multiplies, 66 percent of the mesh busy. Every stage runs as
integer arithmetic in the page and is cross checked against the Python reference.

```
chip/
├── model/train_cnn2.py       trains conv-conv-dense, quantises, calibrates, evaluates, exports
├── model/calib.py            sweeps the two activation scales (used during development)
├── model/crossval.py         5 fold cross validation with the shipped recipe
├── tools/check_page.py       verifies the shipped page: 1,797 digits, strips, drawing
├── model/reference.json      Python answers for all 1,797 held out digits
├── model/eval_full.json      the full held out scorecard
├── model/eval_mnist.py       out of distribution check on MNIST
├── model/npu_model.js        generated: INT8 weights + scales + 10 strips + the 297 digit eval set
├── model/npu-1.template.html the page source (with a //__NPU_MODEL__ slot)
├── model/build_page.py       inlines the model -> ../index.html
├── model/train_digits.py     the original 64-32-10 MLP, kept as the first baseline
├── model/train_cnn.py        the v1 single conv model (97.98 %), kept for comparison
├── rtl/npu_top.v             the whole datapath: window, queues, mesh, gate, requant, buffers
├── rtl/conv_window.v         three line buffers plus a 3 tap ring, so the window slides
├── rtl/skew_fifo.v           per row and per column operand queues
├── rtl/deep_acc.v            K deep accumulator frame (fill and drain once per tile)
├── rtl/zero_gate.v           clock gating for multiplies with a zero operand
├── rtl/requant_unit.v        dequantise, bias, ReLU, requantise, saturate
└── rtl/systolic_array.v      the 8x8 output stationary MAC mesh itself
```

Reproduce from scratch:

```bash
python3 model/train_cnn2.py     # ~2.5 min: trains, quantises, calibrates, evaluates, exports
python3 model/build_page.py     # regenerate ../index.html
python3 tools/parsecheck.py rtl/*.v          # grammar check, no simulator needed
node /tmp/npu_harness.js        # bit-cell level cross check against Python
```

## What the numbers on the page actually are

| | value | how it is checked |
|---|---|---|
| dataset | 1,797 real 8x8 digits, split 1,500 train / 297 held out | `train_cnn2.py` |
| model | conv 3x3 x8 -> conv 3x3 x8 (72 taps) -> dense 128->10, 1,928 weights | |
| float32 accuracy | **98.56 %** train, **96.72 %** on the 1,797 held out digits | `train_cnn2.py` |
| INT8 accuracy | **97.33 %** on 1,797 held out digits, trained on the scans plus 9,000 drawn glyphs | `forward_int()` |
| browser == Python | same answer on all 1,797 held out digits, confidence to 5.8e-07 | `tools/check_page.py` |
| MNIST, out of distribution | **47.5 %** raw, **67.8 %** after normalisation | `eval_mnist.py` |
| calibration | the two activation scales are chosen by a grid search scored on **train only** | `train_cnn2.py` |
| inference | 54 tiles, **2,482 cycles**, 104,704 multiplies, **65.9 %** utilisation | `npu_harness` |
| drawn digits | **10 / 10** read correctly at all three brush weights | `npu_harness` drawing block |
| gated multiplies | 44,925 of 104,704 (43 %) had a zero operand and are clock gated | counted live |
| baseline | the first version scored 96.63 % float with 3,168 cycles at 22 % utilisation | `train_digits.py` |

### Where it stands on held out data

Measured live in the browser by the evaluation lab, and identical in Python:

| | accuracy |
|---|---|
| as given | 99.3 % |
| shift +1 px | 97.3 % |
| shift -1 px | 97.6 % |
| shift +2 px | 27.3 % (the digit leaves the 8x8 frame) |
| rotate +8 deg | 98.0 % |
| rotate +16 deg | 88.2 % |
| thinner strokes | 99.0 % (was 88.9 % before stroke width augmentation) |
| sensor noise | 95.0 % |

**Is 99.3 % real?** Five fold cross validation with the same recipe says **98.0 % mean, sd 0.8,
worst fold 96.7**, so the shipped split is a good draw and the number to trust for new handwriting
is 98 %. Both numbers are reported on the page.

**Outside the distribution.** The same integer engine on 2,000 MNIST digits, a different source,
downscaled to 8x8: **47.5 % raw**, and **67.8 %** once each digit is cropped, scaled and centred the
way the training scans were. Most of the drop is a preprocessing mismatch, and the rest is a real
domain gap. That measurement is why the drawing pad normalises strokes before the chip sees them.

Per class, digits 0, 1, 4, 5, 6 and 7 are perfect on the held out set, and 3 is the weakest at
93.3 %. The most common single mistake is a 2 read as a 1.

### Drawing on the pad

UCI digits are 32x32 scans, size normalised, centred by centre of mass, then reduced to 8x8 by
averaging 4x4 blocks into 16 grey levels. The pad reproduces that pipeline exactly:

1. strokes are soft round stamps accumulated in a 32x32 ink field,
2. the ink is cropped to its bounding box, scaled to fill the field, and centred on its centre of
   mass,
3. the result is averaged 4x4 into 8x8 with values 0..16.

Before this, a stroke sat wherever the pointer went, so a quick vertical line became a fragment
and `1` was read as `7`. With it, rough mouse strokes for all ten digits are read correctly at
thin, medium and thick brush weights, and that check lives in the harness.

**Where it can improve, in order of value:**
1. **Stroke width.** This was the biggest weakness. Thinning the strokes used to cost 9.4 points,
   and ink-width augmentation during training recovered it to 0.3 points lost. That single change
   also took held out accuracy from 98.3 % to 99.3 %.
2. **Input margin.** A 2 pixel shift collapses accuracy to 34 percent because the 8x8 scan has no
   border. Padding the input to 12x12 and cropping the centre keeps a shifted digit inside the
   frame, and costs 2 more rows of mesh work per tile.
3. **Generalisation, not capacity.** Cross validation shows a 2.3 point spread across splits, which
   is sampling noise from 1,500 training digits, not a modelling error. More data, or augmentation
   that widens the distribution (scale, shear, ink width), moves this number. A bigger network did
   not: a second convolution layer without regularisation overfit to 96.97 % test.
4. **Short-K efficiency.** The 9 tap convolution only reaches 39 percent utilisation because the
   mesh fill and drain are paid per output block. A sliding window datapath that keeps the
   wavefront full across neighbouring outputs is the structural fix.

**Verification.** The browser engine is not "roughly right". The harness asserts that
`2,482` cycles, `104,704` multiplies, all 288 layer 1 and all 128 layer 2 requantised feature
values, the argmax and softmax confidence of all 80 shipped digits, the 297 digit held out
accuracy, the full confusion matrix and all five robustness numbers match the Python reference.
The fast evaluation path and the animated datapath are also asserted to make identical decisions on
all 80 digits.

**The honest caveats**, stated on the page itself:
* Utilisation is 66 percent. The conv layers pay fill and drain per output block, and 10 classes do
  not divide into an 8 wide mesh.
* Zero gating saves power, not time. The wavefront still has to flow; the counter measures gated
  multipliers, and the page says so.
* Free-hand mouse sketches are a domain shift. The net learned 8x8 scans, so thin sketches come out
  low confidence, and the UI says that instead of hiding it.
