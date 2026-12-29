# Project goals

What "done" means, with the command that prints the number. Managed with the `project-goals`
skill (`.claude/skills/`). Every baseline below was measured in this repository, not estimated.

Priority: **G-1, then G-2, then the subsystem goals in the order they appear.** Where two
conflict, G-1 wins: a faster number that is not labelled honestly is not an improvement.

Agreement: draft — proposed against the owner for confirmation.

## Overall project

| ID | Type | Goal | Metric and unit | Baseline | Target and deadline | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| G-1 | guardrail | Every published number has a tier behind it | unlabelled claims on the five pages and in `docs/` | 0 unlabelled; 13 verified numbers on the hardware page | 0, maintained | `make sitebrowser` | any unlabelled claim blocks the next commit | met |
| G-3 | guardrail | Nothing in the project depends on spending money | paid tools, services or licenses in the flow | 0: yosys, iverilog, OpenROAD, OpenSTA, the sky130A and GF180 PDKs, and the site's hosting tier all at zero | 0, maintained | `git grep` for paid hosts, plus the tool list in `docs/TAPEOUT.md` | a paid dependency blocks the next commit | met |
| G-2 | improve | The repository's own checks stay green | passing checks | 251 in `tests/test_all.py`, 87 in `tools/check_site.py` | no regression, and one new guard per bug that cost a session | `make tests`, `make sitebrowser` | a check deleted or weakened needs the owner's approval | met |

## RTL and the reference model

| ID | Type | Goal | Metric and unit | Baseline | Target | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RTL-1 | guardrail | The network stays bit-exact against the integer reference | agreement on 400 held-out digits | 98.75 %, bit exact, 3,406 cycles per batch of 10 | no regression | `make net` / `reports/phase14_network.json` | any mismatch blocks the commit | met |
| RTL-2 | guardrail | The mesh's own self-check passes at every tile configuration | cycles per tap, PASS/FAIL | 1.00 cycles per tap, 12 configurations | no regression | `make sim` | a failing configuration is fixed before anything else | met |

## Physical (place and route on sky130A)

| ID | Type | Goal | Metric and unit | Baseline | Target | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PHY-0 | improve | The block that would actually be submitted is routed, clocked and equivalent to its RTL | `probe_n2` status and gate equivalence in the PnR report | **routed and equivalent**: 3,596 cells one of which 139 clock buffers, 30,093 µm², die 277.76 µm, DRC 0, closes 77.5 MHz tt / 34.8 MHz ss, 0 mismatches in 1,000 cycles, 1.79 mW vectorless | maintained, and LVS/PDN next | `python3 experiments/phase16_pnr.py --only probe_n2 --equiv` | losing either the routed DEF or the equivalence while the array cannot route leaves nothing | met |
| PHY-1 | improve | The block the product is made of has a routed DEF | `systolic_array` status in the PnR report | **routed at N = 4**: `systolic_n4` wraps the same `systolic_array.v` at N = 4 — 10,933 cells, 81,346 µm², DRC 0, 103.6 MHz tt / 45.7 MHz ss, 0/1000 mismatches. N = 8 still needs ~16 GB | the N = 8 floorplan, which needs a bigger machine | `python3 experiments/phase16_pnr.py --only systolic_n4` | the N = 4 DEF is never quoted as the N = 8 floorplan | met at N = 4 |
| PHY-2 | improve | Timing is known at three corners, not one | ss/tt path ratio per block, on the routed geometry | 8 routed blocks re-timed from their DEF at tt/ss/ff with extracted wire RC: median **2.15×** path delay, i.e. **0.465** of the frequency, range 0.388–0.549 | crosstalk, OCV derates and clock uncertainty added | `make routed-sta` / `reports/routed_sta.json`; pre-layout ratio in `reports/corner_sta.json` | one corner is not a signoff | met (routed, three corners) |
| PHY-5 | guardrail | A clock target is never taken from the typical corner | source of the die's clock figure | the array is **42.2 MHz at ss** pre-layout against 96.6 at tt; routed, every block is 1.82× to 2.58× slower in path delay at ss | die clock set from ss | `make corners`, `make routed-sta` | quoting a tt figure as the design's clock is a regression | met |
| PHY-3 | improve | Power is annotated from activity, not assumed | activity source per block | **measured**: a recorded frame's per-port transitions (0.002 to 0.064 per cycle) fed to `set_power_activity`; 1.81 mW, unchanged from the assumption because 60 % of the power is the clock | per-net annotation, which still needs `read_power_activities` | `make activity-power` / `reports/activity_power.json` | quoting vectorless power as measured is forbidden | met (activity source recorded) |
| PHY-6 | improve | The readout bus's activity is known exactly | bit transitions per frame | 36 (N=2, MB=16), 82 (N=4, MB=32), 376 (N=8, MB=64) | the energy that activity costs, from a die | `reports/bl_probe.json` → `readout_bus_activity` | an estimate of a physical quantity presented as a measurement | met (arithmetic) |
| PHY-4 | guardrail | A design with no rails is never called tapeout-ready | PDN present in the DEF | the routed DEF has no grid and says so; a separate artifact has 970 taps, met1 rails, met4/met5 straps and a clean `check_power_grid`, and cannot be signal routed by this build | a DEF with both, from a router that can work around the grid | `make pdn-grid` / `reports/pdn_grid.json` | absence is reported, never rounded away | met (reported) |
| PHY-7 | improve | A die can be asked whether its datapath is correct | on-die known-answer test | **met**: CRC-8 over every captured frame against `CRC_GOLD` = 0x39 from the closed form, valid and match in status bits 2 and 3, signature at 0x0F; seven interface configurations verified | the same, measured on silicon | `make bl-probe-ctrl` / `reports/bl_probe_ctrl.json` | a die shipped with no way to test it | met (simulation) |

## The probe (the only reason to build a die)

| ID | Type | Goal | Metric and unit | Baseline | Target | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PRB-1 | improve | Every probe configuration is self-checking and passes | configurations passing / total | 51 / 51 | 51 / 51 maintained | `make bl-probe` | a failing configuration blocks the tapeout track | met |
| PRB-2 | improve | The prediction is frozen before silicon exists | pre-registered columns recorded | `cyc_drain`, `cyc_total`, `macs_per_cycle` per row, `tier: rtl_sim` | frozen, then a `measured` block beside them after a die | `reports/bl_probe.json` | changing a pre-registered number after a die exists is fatal to the claim | met |
| PRB-4 | improve | The probe is drivable from eight pins on the pin clock | command interface configurations passing | 7 / 7 at N = 2/4/8, including a 256-byte frame across pages | 7 / 7 maintained | `python3 experiments/bl_probe.py --ctrl` | a failing command means the die cannot be talked to | met |
| PRB-5 | improve | The tile budget is measured, not guessed | tiles per configuration | N=2: ~4 tiles (€280–320); N=4: ~12 (€840–960), from mapped area at 50 % utilisation | confirmed by the shuttle's own fit check | `python3 experiments/bl_probe.py --tiles` | a guess in a document is a regression | met |
| PRB-3 | improve | The readout's share of a frame is known for every bus width | readout share, % | 92.1 % at MB = 8, 74.4 % at MB = 32, 26.7 % at MB = 256 (N = 8, klen = 8) | measured on silicon: where the curve flattens | `reports/bl_probe.json` | if the knee is at the widest bus, the experiment says nothing | measured in simulation only |

## The site

| ID | Type | Goal | Metric and unit | Baseline | Target | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WEB-1 | guardrail | Nothing in the working moves while a digit is drawn and scored | elements that change position or height | 0 at 390, 768 and 1440 px | 0, at 320 to 1920 | `make sitebrowser` | any mover blocks the deploy | met |
| WEB-2 | guardrail | The pages are self-contained | third-party hosts in the served pages | 0 | 0 | `make site` | a CDN font or script is a regression | met |

## Workspace

| ID | Type | Goal | Metric and unit | Baseline | Target | Measurement | Kill criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WS-1 | guardrail | The workspace stays inside its budget | MB and file count | 19.5 MB / 128 MB, 546 files / 10,000 | inside budget | `make space` | deleting something the site or checks need is never the fix | met |

## Measurement conditions

- **G-1:** `python3 tools/check_site.py` from the repository root; the hardware page must state
  every verified number (`tests/test_all.py` enforces `>= 8`).
- **G-2:** `make tests` (Python 3.13, iverilog from the OSS CAD suite), and `make sitebrowser`
  (headless Chromium at 390/768/1440). Counts are of `  ok` lines.
- **RTL-1 / RTL-2:** `make net`, `make sim`; 400 held-out `optdigits` images, the same fixture
  every run, no resampling.
- **PHY-1 … PHY-4:** `python3 experiments/phase16_pnr.py`; OpenROAD and the sky130A PDK from
  `~/.cache/mamba/envs/pnr` (outside the repository, not in snapshots — re-provision before
  relying on a number). Wall clock and peak memory are recorded per stage because a route that
  died of memory is not a route that failed.
- **PRB-1 … PRB-3:** `make bl-probe` (3 configurations) and `python3 experiments/bl_probe.py`
  (full 51). Simulation only; the report says `tier: rtl_sim` and lists what silicon adds.
- **WEB-1:** `make sitebrowser`; the mover guard samples every non-canvas element in the panels
  and the transport bar before and after drawing a digit and running a pass.
- **WS-1:** `make space`.

## Latest measurements

| ID | Value | Date | Commit | Result |
| --- | --- | --- | --- | --- |
| G-1 | 13 verified numbers, 0 unlabelled | 2026-12-29 | `8291774` | met |
| G-2 | 251 + 87 checks passing | 2026-12-29 | `8291774` | met |
| RTL-1 | 98.75 %, bit exact, 3,406 cycles/batch | 2026-12-27 | `074cb62` | met |
| RTL-2 | 1.00 cycles/tap, 12 configurations | 2026-12-27 | `074cb62` | met |
| PHY-1 | N = 4 routed: 103.6 MHz tt / 45.7 MHz ss, 0/1000 mismatches (N = 8 still `rc = -9`) | 2026-12-29 | working tree | met at N = 4 |
| PHY-2 | ss/tt median 0.449 over 8 blocks (pre-layout); routed median 2.15x path delay (0.465 frequency) | 2026-12-29 | working tree | met (routed, three corners) |
| PHY-5 | array 42.2 MHz at ss, 96.6 at tt | 2026-12-29 | `8291774` | met |
| PHY-3 | activity from a recorded frame: 1.81 mW, same as the assumption (clock-dominated) | 2026-12-29 | working tree | met (activity source recorded) |
| PHY-7 | known-answer CRC-8 0x39 on the probe, match bit verified | 2026-12-29 | working tree | met (simulation) |
| PHY-6 | 82 bit transitions per frame at N=4/MB=32 | 2026-12-29 | `3b4635a` | met (arithmetic) |
| PHY-4 | no PDN, reported | 2026-12-27 | `074cb62` | met |
| PRB-1 | 51 / 51 | 2026-12-29 | `8291774` | met |
| PRB-2 | pre-registered, `tier: rtl_sim` | 2026-12-29 | `8291774` | met |
| PRB-3 | 74.4 % readout share at MB = 32 | 2026-12-29 | `8291774` | simulation only |
| PRB-4 | 7 / 7 interface configurations, no internal divider | 2026-12-29 | `38f0e80` | met |
| PRB-5 | 4 tiles at N=2, 12 at N=4 | 2026-12-29 | `8291774` | met |
| WEB-1 | 0 movers at 390 / 768 / 1440 | 2026-12-29 | `8319c16` | met |
| WEB-2 | 0 third-party hosts | 2026-12-29 | `8319c16` | met |
| WS-1 | 19.5 MB, 546 files | 2026-12-29 | `8291774` | met |
| G-3 | 0 paid dependencies | 2026-12-29 | `38f0e80` | met |
| PHY-0 | probe_n2 routed with a clock tree and a known-answer test: 84.0 MHz tt / 39.9 MHz ss, DRC 0, 0/1000 mismatches | 2026-12-29 | working tree | met |
| PHY-2 | routed corner STA: 8 blocks, ss/tt median 2.15x path delay | 2026-12-29 | working tree | met |
