# SYSTOLIC-8 — build/verify targets
IV      ?= iverilog
VVP     ?= vvp
RTL      = rtl/mac_pe.v rtl/systolic_array.v
TB       = tb/tb_systolic_array.v
TB_NET   = tb/tb_network.v
BUILD    = build
N       ?= 4

.PHONY: all sim wave lint model synth net mem clean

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

# the whole network in one simulation, then every layer compared to the integer
# reference. Needs the EDA suite on PATH and the hex inputs in the working dir;
# hardware/rtl_network.py builds those and runs it, so use that instead of this
# unless you are debugging the testbench itself.
NETRTL   = rtl/mac_pe.v rtl/skew_fifo.v rtl/systolic_array.v rtl/deep_acc.v \
           rtl/requant_unit.v rtl/act_mem.v rtl/layer_seq.v rtl/npu_top.v
net: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_network.vvp $(TB_NET) $(NETRTL)
	$(VVP) $(BUILD)/tb_network.vvp

# the banked store, model and hardware agreeing on conflict counts
mem: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_bank.vvp tb/tb_bank_mem.v rtl/bank_mem.v
	$(VVP) $(BUILD)/tb_bank.vvp

# coarse area/utilisation estimate if you have yosys
synth: | $(BUILD)
	yosys -q -p "read_verilog $(RTL); hierarchy -top systolic_array; proc; opt; stat" | tail -40

clean:
	rm -rf $(BUILD)
