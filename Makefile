# Tessera — top level targets
#
# The hardware lives in chip/; this file exists so the commands in the documents
# work from the repository root. Everything forwards.

CHIP ?= chip
PY   ?= python3

.PHONY: help sim net netbanked netsram membuf memequiv mem synth p7 p7-cal p7-synth \
        p7-policy svg-check video p71 p8 p9 p10 p11 p12 p13 p14 p14net p15 hil actstore actbench repro genesis genesis-g2 genesis-g3 genesis-g4 genesis-g5 genesis-g6 genesis-g7 genesis-g8 genesis-g9 self-learner learn-from-mistakes extropic-probe spike-probe genesis-g10 genesis-contracts genesis-verify bl-probe corners routed-sta activity-power pdn-grid bl-probe-ctrl tiles \
        readme-check \
        film-glitch \
        space \
        site \
        sitebrowser \
        tests all clean db dbcheck

help:
	@echo "make sim         mesh self check, 12 tile configurations"
	@echo "make net         whole network, register file memory path"
	@echo "make netbanked   whole network, banked buffers, weights resident"
	@echo "make membuf      streaming buffer unit bench"
	@echo "make mem         older standalone banked store, model vs RTL"
	@echo "make synth       Yosys cells and area, mesh only"
	@echo "make p7          all six memory architectures, 400 images each (~20 min)"
	@echo "make p7-cal      calibration of the model against the RTL"
	@echo "make p7-synth    cells and area of the new memory logic (~10 min)"
	@echo "make p7-policy   the memory search and its feasibility masks"
	@echo "make netsram     whole network on the macro buffer build"
	@echo "make memequiv    the two buffer builds, same stimulus (phase 8)"
	@echo "make p71         reproducibility and commit checks (phase 7.1)"
	@echo "make p8          400 images on the macro build (phase 8)"
	@echo "make p9          timing, both mappings (phase 9)"
	@echo "make p10         where the starvation is (phase 10)"
	@echo "make p11         joint PPA (phase 11)"
	@echo "make p13         two activation lines a cycle, and what it buys (phase 13A)"
	@echo "make hil         hardware in the loop: surrogate proposes, RTL decides (M4)"
	@echo "make p15         the physical milestone: what is measured, what is not (M8)"
	@echo "make pnr         place and route every block that has geometry (M8, needs OpenROAD)"
	@echo "make pnr-equiv   gate netlist against RTL, every output compared (M8)"
	@echo "make genesis     generate RTL from an architecture description, verify, measure (M10)"
	@echo "make genesis-g2  generation 2: mutate every parent structurally, measure, report"
	@echo "make genesis-g3  generation 3: one multiplier per pair of elements, measure, report"
	@echo "make genesis-g4  generation 4: the port contract instead of the silicon, decided by a generated bench"
	@echo "make genesis-g5  generation 5: the output contract, the drain phase deleted, throughput measured"
	@echo "make genesis-g6  generation 6: the same contract on the full rate fabric, one cycle per tap"
	@echo "make genesis-g7  generation 7: the burst readout, the capture registers deleted, same interval"
	@echo "make genesis-g8  generation 8: the wide port, two taps a cycle, half the interval"
	@echo "make genesis-g9  generation 9: the cut skew chains, composed and measured, storage already gone"
	@echo "make genesis-g10 gen 10: the size sweep, and the readout bus that caps it at the cube root of MACs"
	@echo "make self-learner the model that ranks what to measure next, and its training guard"
	@echo "make learn-from-mistakes  whether reading its own residuals improves anything, walked forward"
	@echo "make extropic-probe  a thermodynamic sampler, validated and priced against our front"
	@echo "make spike-probe  whether the product's own activations are sparse enough for events"
	@echo "make svg-check    that the plan drawings are minified and under budget"
	@echo "make readme-check that every number on the front page still matches its report"
	@echo "make film-glitch  that the launch film does not strobe when the shot changes"
	@echo "make routed-sta   the routed DEF timed at tt, ss and ff, wire RC from OpenRCX"
	@echo "make activity-power  power from a recorded frame instead of an assumption"
	@echo "make pdn-grid     the probe's tap cells, rails and straps, and their check"
	@echo "make video        render the launch film from media/motion.js"
	@echo "make genesis-contracts  a generated bench per contract: every candidate at its own size, over a klen sweep"
	@echo "make genesis-verify  sign the evidence for every candidate, then verify every claim"
	@echo "make p14         activation store as memory, priced and proven equivalent (phase 14)"
	@echo "make p14net      400 images with the activation store on macro banks (~4 min)"
	@echo "make actstore    what a banked activation store costs, from a recorded trace"
	@echo "make actbench    the banked store against the register file, same trace"
	@echo "make repro       p71 + p10 + p11, the quick evidence run"
	@echo "make db          rebuild the measurement database from the reports"
	@echo "make dbcheck     validate the committed database against the reports"
	@echo "make site        check the five public pages before a deploy"
	@echo "make sitebrowser the same, driven through a headless browser"
	@echo "make p12         pipeline the mesh, measure it, keep it off by default"
	@echo "make space       what the workspace costs against its budget"
	@echo "make tests       the whole test suite"
	@echo ""
	@echo "Needs the OSS CAD Suite on PATH:"
	@echo "  export PATH=\$$HOME/.cache/eda/oss-cad-suite/bin:\$$PATH"

sim:
	$(MAKE) -C $(CHIP) sim

net:
	$(MAKE) -C $(CHIP) net

netbanked:
	$(MAKE) -C $(CHIP) netbanked

membuf:
	$(MAKE) -C $(CHIP) membuf

mem:
	$(MAKE) -C $(CHIP) mem

synth:
	$(MAKE) -C $(CHIP) synth

p7:
	$(PY) hardware/phase7_rtl.py

p7-cal:
	$(PY) hardware/phase7_calibrate.py

p7-synth:
	$(PY) hardware/phase7_synth.py

p7-policy:
	$(PY) optimizer/memory_policy7.py

p71:
	$(PY) hardware/reproducibility.py

netsram:
	$(MAKE) -C $(CHIP) netsram

memequiv:
	$(MAKE) -C $(CHIP) memequiv

p8:
	$(PY) hardware/phase7_rtl.py --images 400 --configs banked_double_wres_sram \
	      --out reports/phase8_rtl.json

p9:
	$(PY) hardware/phase9_timing.py

p10:
	$(PY) hardware/phase10_starvation.py

p11:
	$(PY) hardware/phase11_ppa.py

genesis:
	$(PY) experiments/genesis_g1.py --out reports/genesis/generation1.json

genesis-g2:
	$(PY) experiments/genesis_g2.py

genesis-g3:
	$(PY) experiments/genesis_g3.py

genesis-g4:
	$(PY) experiments/genesis_g4.py

genesis-g5:
	$(PY) experiments/genesis_g5.py

genesis-g6:
	$(PY) experiments/genesis_g6.py

genesis-g7:
	$(PY) experiments/genesis_g7.py

genesis-g8:
	$(PY) experiments/genesis_g8.py

genesis-g9:
	$(PY) experiments/genesis_g9.py

genesis-g10:
	$(PY) experiments/genesis_g10.py

self-learner:
	$(PY) experiments/self_learner.py

learn-from-mistakes:
	$(PY) experiments/learn_from_mistakes.py

extropic-probe:
	$(PY) experiments/extropic_probe.py

spike-probe:
	$(PY) experiments/spike_probe.py

# the boundary-law probe: cycle counts for the die that has not been built
bl-probe:
	$(PY) experiments/bl_probe.py

# the slow corner, against the typical one: why a tt number is not a clock target
corners:
	$(PY) experiments/corner_sta.py

# the routed DEF re-timed at tt, ss and ff with wire RC extracted from the routed geometry
routed-sta:
	$(PY) experiments/routed_sta.py

# power with the probe's measured activity from a recorded frame, against the tool's assumption
activity-power:
	$(PY) experiments/activity_power.py

# the probe's power grid: tap cells, rails, straps, and the check that they are connected
pdn-grid:
	$(PY) experiments/pdn_grid.py

# the probe over its eight-pin interface, on the pin clock
bl-probe-ctrl:
	$(PY) experiments/bl_probe.py --ctrl

# how many shared-shuttle tiles the probe would need, from mapped area
tiles:
	$(PY) experiments/bl_probe.py --tiles

# check that the plan drawings are still the minified ones, and that none is over budget
svg-check:
	$(PY) tools/svg_minify.py --check "docs/plan_*.svg"

# the front page is the one document read without a report beside it, so its numbers are recomputed
readme-check:
	$(PY) tools/check_readme.py

# the film is an edit of five shots; a cut may read as a new shot, never as a flash of light
film-glitch:
	$(PY) tools/film_glitch.py

# the launch film, drawn from the page's own animation code and encoded at 1920x1080
video:
	$(PY) tools/make_video.py film

genesis-contracts:
	$(PY) experiments/genesis_contracts.py

genesis-verify:
	$(PY) -m genesis bundle
	$(PY) -m genesis verify
	$(PY) -m genesis front

repro: p71 p10 p11

# phase 12: the pipelined mesh. Equivalence, 400 images twice, synthesis, timing.
p12:
	$(PY) hardware/phase12_pipeline.py --images 400

# phase 12's focused mesh testbench, on its own
meshp:
	mkdir -p build/phase12
	iverilog -g2012 -o build/phase12/mesh_pipe.vvp chip/tb/tb_mesh_pipe.v \
	  chip/rtl/mac_pe.v chip/rtl/systolic_array.v
	vvp build/phase12/mesh_pipe.vvp

# the measurement database: rebuild it from the reports, or validate what is committed
p13:
	$(PY) experiments/phase13_wider_fill.py

hil:
	$(PY) experiments/hil_loop.py

p15:
	$(PY) experiments/phase15_physical.py

# real place and route: needs an OpenROAD and a sky130A PDK outside the repo, see VERIFY
pnr:
	$(PY) experiments/phase16_pnr.py

pnr-plans:
	$(PY) experiments/phase16_pnr.py --render

pnr-equiv:
	$(PY) experiments/phase16_pnr.py --equiv

p14:
	$(PY) experiments/phase14_act_store.py

p14net:
	$(PY) experiments/phase14_network.py

actstore:
	$(PY) hardware/act_store.py

actbench:
	$(PY) experiments/phase14_act_store.py

db:
	$(PY) experiments/measure_db.py --build

dbcheck:
	$(PY) experiments/measure_db.py --check

site:
	$(PY) tools/check_site.py

sitebrowser:
	$(PY) tools/check_site.py --browser

# the workspace budget, measured the way the snapshot measures it
space:
	$(PY) tools/workspace_report.py

tests:
	$(PY) tests/test_all.py

all: tests
