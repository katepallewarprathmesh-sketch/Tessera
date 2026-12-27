# Tessera — top level targets
#
# The hardware lives in chip/; this file exists so the commands in the documents
# work from the repository root. Everything forwards.

CHIP ?= chip
PY   ?= python3

.PHONY: help sim net netbanked membuf mem synth p7 p7-cal p7-synth p7-policy \
        tests all clean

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

tests:
	$(PY) tests/test_all.py

all: tests
