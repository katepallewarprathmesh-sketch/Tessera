# SYSTOLIC-8 — build/verify targets
IV      ?= iverilog
VVP     ?= vvp
RTL      = rtl/mac_pe.v rtl/systolic_array.v
TB       = tb/tb_systolic_array.v
BUILD    = build
N       ?= 4

.PHONY: all sim wave lint model synth clean

all: sim

$(BUILD):
	mkdir -p $(BUILD)

# run the self-checking testbench (prints C, latency, PASS/FAIL)
sim: | $(BUILD)
	$(IV) -g2005-sv -o $(BUILD)/tb.vvp -s tb_systolic_array $(TB) $(RTL)
	$(VVP) $(BUILD)/tb.vvp

# same run plus a VCD for GTKWave
wave: | $(BUILD)
	$(IV) -g2005-sv -o $(BUILD)/tb_wave.vvp -s tb_systolic_array $(TB) $(RTL)
	$(VVP) $(BUILD)/tb_wave.vvp +vcd
	@echo "waveform: $(BUILD)/tb.vcd"

# grammar-level check of every Verilog file (no simulator needed)
lint:
	python3 tools/parsecheck.py $(RTL) $(TB)

# cycle-accurate software model: proves C == A@B and derives every number
model:
	python3 model/probe.py

# coarse area/utilisation estimate if you have yosys
synth: | $(BUILD)
	yosys -q -p "read_verilog $(RTL); hierarchy -top systolic_array; proc; opt; stat" | tail -40

clean:
	rm -rf $(BUILD)
