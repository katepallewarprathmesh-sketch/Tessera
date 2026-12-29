# Everything except the fabrication

The decision: this project goes as far as silicon *without* buying any, and **the budget is
zero**. Nothing here depends on spending: every tool in the flow is free and open, every
artifact below was produced on a 1 GB machine, and the two remaining costs — a shared shuttle
tile, or a full mask set — are a purchase decision that has not been made and is not being
made while the project is in a building state.

That constraint is not a delay, it is a filter. It says the work that gets done first is the
work that makes a later purchase *small*: pre-registered numbers, a routed submission
candidate, a measured tile count, and a command interface a host can talk to. All four now
exist. What it also means is that the free path is worth naming: IHP's SG13G2 shuttle is
publicly funded for non-commercial, open-source designs under 2 mm² — no tape-in date had been
announced as of November 2026, so it is a thing to watch and prepare for, not a thing to plan
around. The paid fallback stays what it was: about €280–320 for the 2 by 2 probe on a shared
shuttle, which is a decision for the day there is money, not today.

A die is a purchase, not a step, and the purchase is the last thing that should happen — after
every number it could contradict is written down, and after the flow that produces it runs end
to end here.

So "complete" means: a design that a shuttle would accept unchanged, a prediction it can
falsify, and a written list of what only a die can answer. It does not mean a working chip,
and no document will say it does.

## 1. What exists now, with the tier of each number

| claim | number | tier | where |
| --- | --- | --- | --- |
| blocks routed on sky130A, DRC clean | 9 of 10 asked for, `drc_violations: 0` | `route` | `reports/phase16_pnr.json` |
| routed geometry timed at tt, ss and ff | 9 blocks, wire RC extracted (OpenRCX) | `sta` | `reports/routed_sta.json` |
| power with the probe's measured activity | 1.81 mW, unchanged from the assumption | `sta_activity` | `reports/activity_power.json` |
| routed gate equivalence to RTL | 9 of 9 routed blocks, 9,000 cycles, 0 mismatches | `gate_sim` | same |
| antenna rules on the routed probe | 5 violations remain after 3 diodes inserted | `route` | `reports/phase16_pnr.json` → `antenna` |
| mac_pe clock after routing | 101.9 MHz | `sta` | same |
| the timing bottleneck in the design | `requant_unit`, 54.2 MHz | `sta` | same |
| mapped logic, whole NPU | 530,327 µm² | `synth` | `reports/phase11_ppa.json` |
| network arithmetic | 98.75 % on 400 held-out digits, bit exact | `rtl_sim` | `reports/phase14_network.json` |
| cycles per batch of 10 | 3,406 | `rtl_sim` | same |
| the boundary-law probe, predicted | 51 configurations, 0 failures | `rtl_sim` | `reports/bl_probe.json` |

The routed clock and the timing bottleneck are post-route numbers now, which almost nothing at
this stage of a project has. And the block the product is made of has a DEF as well, at the size
this machine can route: `systolic_array` at N = 8 is still killed by the kernel (`rc = -9` at 57 s
on 1 GB), so `chip/rtl/systolic_n4.v` wraps the *same file* at N = 4 and it places, routes and
checks clean — 10,933 cells, 81,346 µm², DRC 0, 103.6 MHz tt and 45.7 MHz at the slow corner, with
0 mismatches against its RTL. That is the product's own generator with a real floorplan, not the
N = 8 floorplan: the mesh's operand forwarding grows as N², so the N = 8 numbers are still an
extrapolation and still listed as one.

## 2. What stands between here and a submission

Ordered by what unblocks the most, and stated as gates rather than intentions.

| # | gate | why it stops a submission | state |
| --- | --- | --- | --- |
| 1 | the block that would be submitted is routed **and matches its RTL** | no DEF, no equivalence | **done for the probe**: `probe_n2` routed at 3,388 cells, 30,941 µm², die 280.34 × 280.34 µm, DRC 0, closing at 84.0 MHz tt and 39.9 MHz at the slow corner, and 9 of 9 routed netlists pass gate equivalence over 9,000 cycles. `systolic_array` itself still needs ~16 GB |
| 2 | power distribution network and tap cells | a design with no rails cannot be fabricated | **built and checked, not routed**: 970 tap cells, met1 rails, met4/met5 straps, every stdcell power pin globally connected, `check_power_grid` clean, artifact `physical/pdn/probe_n2.rails.def.gz` (`make pdn-grid`). That same DEF cannot then be signal routed by this build: there is no `-follow_pins` flag, so met1 rails are drawn across the pins they feed and detailed routing stalls on pin access |
| 3 | real SRAM macros | no memory compiler, so `npu_top` has no geometry | not started |
| 4 | signoff DRC, not router DRC | OpenROAD's own DRC is not a foundry deck | **partly answered, and the new answer is not zero**: the flow now runs `check_antennas` — a real fabrication rule the router's own DRC count ignores — and the probe has 5 violations on 3,513 nets after 3 antenna diodes were inserted. No Magic, no Netgen, no foundry deck here; the count is in the report |
| 5 | LVS against the schematic | unverified layout is a brick | not started |
| 6 | STA at ss/tt/ff, not tt only | one corner is not a signoff | **measured on the routed geometry**: all 8 routed blocks re-timed from their DEF at three corners with extracted wire RC (`make routed-sta`); the slow corner costs a median 2.15× in path delay, i.e. the routed clock is 0.465 of its typical-corner value. Still tt-only for clock uncertainty, derates and crosstalk |
| 7 | power from activity, not vectorless | vectorless is an assumption, not a measurement | **done, and the result is that the assumption was not the error**: `reports/activity_power.json` records one real frame, counts every port transition, and feeds them to the tool. 1.81 mW either way, because 60 % of the power is the clock and the pins toggle at 0.002 to 0.064 per cycle against a default 0.1. Per-net annotation remains impossible here (`set_power_activity` exists, `read_power_activities` does not) |
| 8 | scan or a test mux | an untestable die is an expensive paperweight | **done, as a known-answer test instead of scan**: the probe computes a CRC-8 over every captured frame and compares it with `CRC_GOLD`, 0x39 for the shipped configuration, reporting valid and match as status bits 2 and 3 and the signature byte at command 0x0F. All seven interface configurations are still checked against the closed-form golden matrix, so a die answering "match" wrongly is caught in simulation first |
| 9 | pads, ESD, package, bring-up | nothing to bond to | depends on the shuttle |

Gates 1 and 3 are the honest blockers. Gate 6 is now measured rather than owed. What is left that
this workspace can do without spending: a PDN and tap cells (2), a test mux (8), and the pad ring
(9, which depends on the carrier it would be bonded to). Gate 7 stays blocked on a tool, not on
effort.

## 3. The prediction the die would be bought to falsify

`experiments/bl_probe.py` streams a closed-form frame through the *unmodified* array, captures
C when the wavefront retires, and drains it over an MB-bit bus, counting every cycle. All 51
configurations pass their own self-check first, so the numbers describe working hardware logic,
not a spreadsheet. From `reports/bl_probe.json`, `tier: rtl_sim`:

| N | klen | MB | cycles | of which readout | MACs/cycle | readout share | MACs | meets 2N³ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 8 | 8 | 8 | 278 | 256 | 1.84 | 92.1 % | 512 | no |
| 8 | 8 | 32 | 86 | 64 | 5.95 | 74.4 % | 512 | no |
| 8 | 8 | 256 | 30 | 2 | 17.07 | 6.7 % | 512 | no |
| 8 | 32 | 32 | 110 | 64 | 18.62 | 58.2 % | 2,048 | yes |
| 4 | 8 | 16 | 46 | 32 | 2.78 | 69.6 % | 128 | yes |
| 2 | 4 | 8 | 22 | 16 | 0.73 | 72.7 % | 16 | yes |

Read the fourth and second rows together. The same 8 by 8 mesh, the same bus: a frame that
meets the port's break-even of `2N³` MACs, and one that does not, differ by nothing in the
mesh and everything in the readout's share. That is the law, and this table is what a shuttle
would be asked to confirm.

**The pre-registration.** Before any submission, these columns are frozen: `cyc_drain`,
`cyc_total`, `macs_per_cycle`, per row. Silicon reproduces them exactly or it does not, and the
report gains a `measured` block beside the `rtl_sim` one. A disagreement is the result worth
publishing, not a failure.

**What simulation cannot predict, and therefore what the die is actually for:**

- **power at each MB.** The readout bus's capacitance is the only cost no simulator here can
  see, and the project has never measured the array's power at all.
- **where the knee is.** In simulation the readout is one beat a cycle whatever MB is, so the
  frame shortens forever: 278 cycles at MB = 8 against 30 at MB = 256, a 9.3× spread on the
  same mesh. On silicon the bus has capacitance and the curve must flatten. Where it flattens
  is the boundary, measured instead of modelled.
- **the maximum clock with real wires**, against the 101.9 MHz routed mac_pe figure. What is
  already known, and changes the plan: at the slow corner the array's own logic times at
  **42.2 MHz** pre-layout while the typical corner says 96.6, a ratio of 0.437 that is typical of
  the whole design (median 2.15× of run time across eight routed blocks, which is 0.465 of the
  frequency). So the probe has to run at tens of megahertz, not at the 77.5 MHz its
  typical-corner route closes at and certainly not at the 146.8 MHz the fast corner allows,
  because a probe that needs 50 MHz cannot be characterised on the silicon it is fabricated on.

## 4. The probe as a submission-shaped object

`chip/probe/bl_probe.v` is deliberately small and parameterised: N, W, ACCW, MB and KLEN, a
closed-form stimulus, a capture register, a readout counter. It instantiates
`chip/rtl/systolic_array.v` unchanged, so the thing being taped out is the thing being
simulated, not a reimplementation of it.

The chip-facing half of that already exists and is checked. `chip/probe/bl_probe_ctrl.v` takes
an eight-bit command byte and returns an eight-bit response one cycle later:

| command | meaning |
| --- | --- |
| `0x00` | identify, returns `0xA5` |
| `0x01` | start a frame; a second start while one runs is refused, not queued |
| `0x02` | status: bit 0 busy, bit 1 done, bit 2 signature valid, bit 3 signature matches the known answer — the latch exists because a done pulse is one cycle wide and a host polling fast can miss it |
| `0x03`–`0x08` | the counters: cycles to the last beat, cycles to retire, beats used |
| `0x09` | clock mode; reads `0x00`, because the frame runs on the pin clock (see below) |
| `0x0F` | the CRC-8 signature of the frame the die just captured |
| `0x0A` | which page the frame reads are in |
| `0x0B`–`0x0E` | page 0 to 3, 240 bytes a page, because an 8 by 8 frame is 256 bytes and the command map runs out of low bytes at 240 |
| `0x10 + i` | frame byte `i`; past the end reads zero rather than wrapping |

Everything downstream of the pins runs on `clk_i`, the pin clock, which is brought out on
`clk_mon` so bring-up can see it on a scope; the testbench asserts `clk_mon === clk_i` on every
sampled cycle rather than inferring a ratio. There is no clock-domain crossing in the file because
there is only one clock: a host that wants the probe slower slows the pin, which is a setting on
any shuttle carrier, not a register on the die. Measured in `reports/bl_probe_ctrl.json`: seven
configurations on the pin clock, including N = 8 at a 256-byte frame read across two pages, all
passing. Frames shorter than one command round trip report `pin_cycles: null` with the reason
recorded, because the counter only runs while the frame is busy.

**What it would cost, measured rather than guessed** (`reports/bl_probe_tiles.json`, tier
`synth`, from mapped cell area at 50 % tile utilisation — and the shuttle's own guidance of
about a thousand gates a tile agrees within one):

| configuration | mapped area | cells | tiles | tiles at €70–80 |
| --- | --- | --- | --- | --- |
| N = 2, MB = 16 | 31,079 µm² mapped, **30,093 µm² routed** | 3,668 / **3,596 routed** | ~4 | €280–320 |
| N = 4, MB = 32 | 106,329 µm² | 13,154 | ~12 | €840–960 |
| N = 4, MB = 64 | 106,221 µm² | 13,081 | ~12 | €840–960 |

That corrects this document's own earlier guess of "4 to 6 tiles": N = 4 is about twelve, so the
honest cheap probe is the 2 by 2, and the 4 by 4 buys a bigger frame size for three times the
tiles. The mapped estimate and the routed result agree within three per cent (31,079 mapped against
30,093 routed µm²), which is the cross-check that makes the tile count worth quoting.

And the 2 by 2 is not an estimate any more: it is a routed design. `chip/probe/probe_n2.v`
wraps the controller at N = 2, MB = 16, KLEN = 8 on the pin clock, with ports, because a
module with an empty port list cannot be placed at all — which is how the first attempt to
route the probe failed. `python3 experiments/phase16_pnr.py --only probe_n2` gives:

| routed | value |
| --- | --- |
| standard cells | 3,388, including a clock tree and the signature logic |
| cell area | 30,941 µm² |
| die | 280.34 × 280.34 µm |
| worst slack at a 20 ns period | +8.10 ns — closes at **84.0 MHz** tt, **39.9 MHz** ss, 163.4 MHz ff |
| DRC violations | 0 (router), and **5 antenna violations**, reported not hidden |
| gate equivalence to RTL | **0 mismatches in 1,000 cycles** |
| power, vectorless | 1.81 mW — and 1.81 mW with the measured activity, which is the point of the section below |
| tap cells and supply grid | 970 taps and a checked grid exist as a separate artifact; this DEF is signal only |

It closes at 84.0 MHz at the typical corner and 39.9 MHz at the slow one, so a die of this block
has room to be characterised at the tens of megahertz it will actually run at. It has no signoff
LVS and no power grid in the routed DEF — gates 2, 4 and 5 — and gate 2 is now the interesting one:
the grid exists, is connected and passes the tool's own check, and the only thing missing is a
router that can work around it.

**The equivalence check paid for itself twice.** The first version of the probe controller
generated its own slow clock by toggling a register, ran the whole probe on it, and passed all
seven interface tests. Then the routed netlist was compared with its own RTL: `clk_mon` matched on
all 400 sampled cycles and `busy` differed on all 400. A clock generated in logic is not a clock a
synthesis flow preserves faithfully — the standard rule in ASIC design, and the reason integrated
clock gating exists. The divider is gone: the frame clock is the pin clock, which is programmable
on any shuttle carrier, so bring-up changes the clock at the source instead of on the die. The
block got smaller (3,596 cells against 3,968) and correct.

**Then routing found the same class of mistake in the flow itself, twice.** The driver constrained
the clock with `get_ports clk`, and the probe's top names its clock `clk_i`, because it is the top
of a chip rather than a block inside one. So the first routed probe had *no clock*: no clock
constraint, no clock tree, and a slack figure computed against nothing, reported as 99.8 MHz. The
only evidence in a thousand lines of log was a STA-0337 warning saying a port was not found. Both
the place and route flow and the corner timing now detect the clock port, and a block with no
detectable clock is a hard error rather than a routed block.

The second was the probe's own monitor pin. `clk_mon` carries the frame clock out so bring-up can
see it on a scope; the flow timed it as an output with a quarter period of external delay, so the
worst "clocked" path on the block was the clock pin passing straight to the monitor pin — a
constraint about the test equipment winning over the paths that set the frequency. It is false
pathed now, not timed as data, and the number went from a meaningless 99.8 MHz to 77.5 MHz tt from
a real register-to-register path with a 139-buffer clock tree in the DEF.

**The flow asked a fabrication question it had never asked.** Antenna rules are not in the router's
DRC count: a long wire landing on a gate collects charge while it is etched and damages the gate. The
route stage now runs `check_antennas` before and after routing and inserts the library's antenna
diode, and the first run of it found **five violating nets** — `busy_o`, `clk_i` and three of `cmd` —
on a block that had been reported DRC clean for a week. Three diodes went in; the post-route checker
still reports five, and that number is now in the report as five.

Getting there cost three wrong spellings of one command, all recorded because each one produced a
different lie: the cell name answers "Diode not found" while the cell sits in the library, the pin
name answers "library/cell/port not found", and the fully qualified `cell/PIN` gets a real error
(GRT-0221) revealing that the repair has to run *before* detailed routing, while there is still a
track free for the diode's wire. Underneath all three was a fourth mistake: `physical/filter_liberty.py`
filtered diodes out of the liberty to stop abc mapping them, which quietly disabled the tool that
inserts them. A filter written for synthesis had turned off a fabrication check two layers away.

**The product's own block, routed at last.** `systolic_array` at N = 8 has been the one block with
no DEF since the physical work began, and PHY-1 has been "not met" for it. The file is
parameterised, so `chip/rtl/systolic_n4.v` instantiates the *same generator* at N = 4 and the
machine routes it: 10,933 cells, 81,346 µm², DRC 0, 103.6 MHz tt and 45.7 MHz at the slow corner,
0 mismatches in 1,000 cycles against its RTL, and a plan view at `docs/plan_systolic_n4.svg`. The
plan is the largest drawing in the repository and the reason the drawing budget moved from 400 KB
to 1 MB: 1,524 KB raw, 845 KB minified, 10,933 marks of which almost none is tag overhead. The
honest limit stands — the mesh's operand forwarding grows as N², so N = 8 is still an extrapolation
and is labelled one — but "the product's block has never been routed" is no longer true.

**A die that can be asked whether it is broken.** The gate-8 objection to any die is "no scan, no
test". Scan insertion needs a tool this machine does not have, so the probe answers a different and
for this design better question: after every frame it computes a CRC-8 over the captured matrix and
compares it with the answer the closed-form stimulus must produce. Status bit 2 says the signature
is valid, bit 3 says it matched, and command 0x0F returns the byte itself so a host can compare it
against its own arithmetic. The constant is not copied from the design's output — it is computed in
the testbench from the golden matrix, which is why `bl_probe.py --ctrl` fails loudly if the two ever
disagree. That is a known-answer test over the whole datapath: mesh, capture register and readout.

Building it found the next protocol bug, in the same family as the others. The signature pass walks
256 bytes of capture register, which takes 512 cycles — and the first version announced `done`
*before* signing. A host that read the frame on `done` (every host reads the frame on `done`) read
it while the signing pass owned the read index and got zeros. The fix is that busy covers signing
and `done` means signed. The seven-configuration sweep caught it on the two N = 8 rows and nowhere
else, and the pin cycle counts in `reports/bl_probe_ctrl.json` now include the signing pass: 31
cycles at N = 2 instead of 0.

**Power from activity, and what that turns out to say.** `experiments/activity_power.py` records the
probe running one real frame — start, wait, counters, 32 bytes of readout — dumps every signal,
counts the transitions on every input port bit by bit, converts them to transitions per clock cycle
and hands them to OpenSTA, which propagates them through the routed netlist and the extracted wire
RC. The same netlist is then reported twice, differing only in whether the pins were told the truth:

| | internal | switching | leakage | total |
| --- | --- | --- | --- | --- |
| default assumption | 1.34 mW | 0.63 mW | 11.1 nW | **1.81 mW** |
| measured activity | 1.34 mW | 0.63 mW | 11.1 nW | **1.81 mW** |

The honest reading is not the one this section expected to write. Annotating measured activity
changes nothing to four significant figures, because 60 % of this block's power is the clock — the
sequential group, driven by a real clock tree — and the frame's pins genuinely are quiet: `cmd_stb`
toggles 0.064 times per cycle, `rst_n_i` 0.0023, and the tool's default assumption of 0.1 per cycle
was close enough to the truth that the vectorless figure was not the error it was labelled as. Two
things follow. The first is that the label changes: this is a measured number now, with an activity
source, not an assumption — the tier is `sta_activity`. The second is that the gap that remains is
not activity, it is *capacitance*: what the readout bus costs per bit, which needs per-net
annotation (`read_power_activities` is still absent) or a die. That is what section 3 asks a die to
falsify, and it has not moved.

**Corner timing on the routed geometry.** `experiments/routed_sta.py` reads each routed DEF,
extracts wire RC from the routed wires with OpenRCX, and times that one geometry at three corners:
same cells, same placement, same wires, different liberty and RC corner. `make routed-sta` takes
34 seconds for all nine blocks, which is the whole reason this gap should never have been open.

| block | routed at | tt | ss | ff | ss/tt path ratio |
| --- | --- | --- | --- | --- | --- |
| zero_gate | 5 ns | 291.1 MHz | 159.8 MHz | 337.3 MHz | 1.82 |
| mac_pe | 5 ns | 106.2 MHz | 50.9 MHz | 166.4 MHz | 2.09 |
| deep_acc | 5 ns | 256.5 MHz | 116.3 MHz | 412.9 MHz | 2.21 |
| skew_fifo | 5 ns | 286.0 MHz | 136.2 MHz | 366.2 MHz | 2.10 |
| conv_window | 5 ns | 225.7 MHz | 108.7 MHz | 289.6 MHz | 2.08 |
| requant_unit | 5 ns | 56.7 MHz | 26.3 MHz | 92.3 MHz | 2.15 |
| dma_ctrl | 5 ns | 134.3 MHz | 52.2 MHz | 181.0 MHz | 2.58 |
| probe_n2 | 20 ns | 90.8 MHz | 39.9 MHz | 163.4 MHz | 2.27 |
| systolic_n4 | 8 ns | 103.6 MHz | 45.7 MHz | 154.9 MHz | 2.27 |

Median ss/tt path ratio **2.15**, so the slow corner takes **0.465** of the typical corner's
frequency, against 0.449 from the pre-layout sweep over the same blocks — two different netlists,
two different parasitic models, and the same answer to two digits. That agreement is the useful
part: it means the cheap pre-layout sweep can be believed as a ratio, and the routed pass is not
paying for a surprise. Note also that `probe_n2` shows 81.3 MHz here against 77.5 MHz in the PnR
report: this run extracts RC from the actual wires, the route stage estimates them from the global
route, and the extracted number is the one to quote.

A full 8 by 8 die with memory and pads is a different purchase — $14,950 at chipIgnite for up
to 15 mm² and 100 packaged parts, or $3,000–8,000 for a wafer.space GF180 slot — and it is not
in this project's budget, now or in the near term. It stays written down so that nobody
discovers the number later and thinks the gap was small.

## 5. What this project will still not be able to say

- **No measured power.** Not now and not on the day the GDS is finished. The comparison in
  `docs/EXTERNAL_EXTROPIC.md` has a hole on our side of it, and only a die fills it.
- **No yield, no corners from silicon, no reliability.** Simulation closes corners; it does not
  inform them.
- **Nothing about being competitive.** A 130 nm INT8 mesh is an instrument for a law, not a
  product, and the site will keep saying so.

The rule from `docs/VERIFY.md` holds unchanged: a number appears with its tier, and where no
tool exists the number is absent and the gap is listed here rather than rounded away.
