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
| blocks routed on sky130A, DRC clean | 8 of 9 asked for, `drc_violations: 0` | `route` | `reports/phase16_pnr.json` |
| routed gate equivalence to RTL | 8 of 8 routed blocks, 8,000 cycles, 0 mismatches | `gate_sim` | same |
| mac_pe clock after routing | 101.9 MHz | `sta` | same |
| the timing bottleneck in the design | `requant_unit`, 54.2 MHz | `sta` | same |
| mapped logic, whole NPU | 530,327 µm² | `synth` | `reports/phase11_ppa.json` |
| network arithmetic | 98.75 % on 400 held-out digits, bit exact | `rtl_sim` | `reports/phase14_network.json` |
| cycles per batch of 10 | 3,406 | `rtl_sim` | same |
| the boundary-law probe, predicted | 51 configurations, 0 failures | `rtl_sim` | `reports/bl_probe.json` |

Two of these are the whole reason a die is interesting and one of them is the whole reason it
is not ready. The routed clock and the timing bottleneck exist as post-route numbers now,
which almost nothing at this stage of a project does. And `systolic_array` — the block the
product is made of — has never been routed: its route was **killed by the kernel at 57 s**
(`rc = -9`) on a 1 GB machine, which is a workspace limit and not a design result. Until that
block has a DEF, the chip has no floorplan.

## 2. What stands between here and a submission

Ordered by what unblocks the most, and stated as gates rather than intentions.

| # | gate | why it stops a submission | state |
| --- | --- | --- | --- |
| 1 | the block that would be submitted is routed **and matches its RTL** | no DEF, no equivalence | **done for the probe**: `probe_n2` routed at 3,596 cells, 29,899 µm², die 277.76 × 277.76 µm, DRC 0, closing at 99.8 MHz, and 8 of 8 routed netlists now pass gate equivalence. `systolic_array` itself still needs ~16 GB |
| 2 | power distribution network and tap cells | a design with no rails cannot be fabricated | not started |
| 3 | real SRAM macros | no memory compiler, so `npu_top` has no geometry | not started |
| 4 | signoff DRC, not router DRC | OpenROAD's own DRC is not a foundry deck | not started: no Magic or Netgen here |
| 5 | LVS against the schematic | unverified layout is a brick | not started |
| 6 | STA at ss/tt/ff, not tt only | one corner is not a signoff | **ratio measured**: median ss/tt 0.449 over 8 blocks; the routed ss number is still missing (`make corners`) |
| 7 | power from activity, not vectorless | vectorless is an assumption, not a measurement | **blocked**: the OpenSTA here has `report_power` but no `read_power_activities`, so no VCD can be read. What is available instead: exact readout-bus activity (82 bit transitions per frame at N=4, MB=32) from `reports/bl_probe.json` |
| 8 | scan or a test mux | an untestable die is an expensive paperweight | design work only |
| 9 | pads, ESD, package, bring-up | nothing to bond to | depends on the shuttle |

Gates 1 and 3 are the honest blockers. Everything else is work, and 2, 6, 7 and 8 can be done
in this workspace today.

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
  the whole design (median 0.449 across eight blocks). So the probe has to run at tens of
  megahertz, not at the 99.8 MHz its typical-corner route closes at, because a probe that needs
  50 MHz cannot be characterised on the silicon it is fabricated on.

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
| `0x02` | status: bit 0 busy, bit 1 done — the latch exists because a done pulse is one cycle wide and a host polling fast can miss it |
| `0x03`–`0x08` | the counters: cycles to the last beat, cycles to retire, beats used |
| `0x09` | clock mode; reads `0x00`, because the frame runs on the pin clock (see below) |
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
| N = 2, MB = 16 | 31,079 µm² mapped, **29,899 µm² routed** | 3,668 / **3,596 routed** | ~4 | €280–320 |
| N = 4, MB = 32 | 106,329 µm² | 13,154 | ~12 | €840–960 |
| N = 4, MB = 64 | 106,221 µm² | 13,081 | ~12 | €840–960 |

That corrects this document's own earlier guess of "4 to 6 tiles": N = 4 is about twelve, so the
honest cheap probe is the 2 by 2, and the 4 by 4 buys a bigger frame size for three times the
tiles. The mapped estimate and the routed result agree within four per cent (31,079 mapped against
29,899 routed µm²), which is the cross-check that makes the tile count worth quoting.

And the 2 by 2 is not an estimate any more: it is a routed design. `chip/probe/probe_n2.v`
wraps the controller at N = 2, MB = 16, KLEN = 8 on the pin clock, with ports, because a
module with an empty port list cannot be placed at all — which is how the first attempt to
route the probe failed. `python3 experiments/phase16_pnr.py --only probe_n2` gives:

| routed | value |
| --- | --- |
| standard cells | 3,596 |
| cell area | 29,899 µm² |
| die | 277.76 × 277.76 µm |
| utilisation | 45 % |
| worst slack at a 20 ns period | +9.98 ns — closes at **99.8 MHz** |
| DRC violations | 0 (router) |
| gate equivalence to RTL | **0 mismatches in 1,000 cycles** |
| power, vectorless | 0.176 mW — an assumption, not a measurement |

It closes at 99.8 MHz at the typical corner while the slow corner is about 2.2× slower, so a die
of this block has room to be characterised at the tens of megahertz it will actually run at. It
has no power distribution network, no tap cells and no signoff LVS — those are gates 2, 4 and 5,
and none of them needs money, only the toolchain this machine does not have.

**The equivalence check paid for itself twice.** The first version of the probe controller
generated its own slow clock by toggling a register, ran the whole probe on it, and passed all
seven interface tests. Then the routed netlist was compared with its own RTL: `clk_mon` matched on
all 400 sampled cycles and `busy` differed on all 400. A clock generated in logic is not a clock a
synthesis flow preserves faithfully — the standard rule in ASIC design, and the reason integrated
clock gating exists. The divider is gone: the frame clock is the pin clock, which is programmable
on any shuttle carrier, so bring-up changes the clock at the source instead of on the die. The
block got smaller (3,596 cells against 3,968), faster (99.8 MHz against 76.2) and correct.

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
