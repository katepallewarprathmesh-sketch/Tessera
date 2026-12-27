# SYSTOLIC-8 — build/verify targets
IV      ?= iverilog
VVP     ?= vvp
RTL      = rtl/mac_pe.v rtl/systolic_array.v
TB       = tb/tb_systolic_array.v
TB_NET   = tb/tb_network.v
BUILD    = build
N       ?= 4

.PHONY: all sim wave lint model synth net netbanked netsram mem membuf memequiv p7 clean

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
# BANKED=0 is the register file path, BANKED=1 puts the banked streaming buffers in.
BANKED  ?= 0
DBUF    ?= 1
BANKS   ?= 16
WRES    ?= 0
SRAM    ?= 0
SIMFLAGS = -P tb_network.BANKED=$(BANKED) -P tb_network.DBUF=$(DBUF) \
           -P tb_network.BANKS=$(BANKS) -P tb_network.WRES=$(WRES) \
           -P tb_network.SRAM=$(SRAM)

NETRTL   = rtl/mac_pe.v rtl/skew_fifo.v rtl/systolic_array.v rtl/deep_acc.v \
           rtl/requant_unit.v rtl/act_mem.v rtl/act_mem_sram.v rtl/act_store_any.v \
           rtl/layer_seq.v rtl/bank_buf_any.v \
           rtl/bank_buf.v rtl/bank_buf_sram.v rtl/sram_1r1w.v rtl/dma_ctrl.v \
           rtl/npu_top.v
net: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_network.vvp $(SIMFLAGS) $(TB_NET) $(NETRTL)
	$(VVP) $(BUILD)/tb_network.vvp

# the same network with the banked memory system, ping pong, weights resident
netbanked: | $(BUILD)
	$(MAKE) net BANKED=1 DBUF=1 BANKS=16 WRES=1

# the streaming buffer unit bench: the three real fetch patterns, hand computed
# conflict counts, and a check that the shift and mask bank maths matches the
# divide and modulo definition it replaced
membuf: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_bank_buf.vvp tb/tb_bank_buf.v rtl/bank_buf.v
	$(VVP) $(BUILD)/tb_bank_buf.vvp

# Phase 7 reports: six architectures, the calibration, the synthesis, the policy
p7: | $(BUILD)
	python3 ../hardware/phase7_rtl.py
	python3 ../hardware/phase7_calibrate.py
	python3 ../hardware/phase7_synth.py
	python3 ../optimizer/memory_policy7.py

# the same network with the buffers built out of single port macro instances
netsram: | $(BUILD)
	$(MAKE) net BANKED=1 DBUF=1 BANKS=16 WRES=1 SRAM=1

# the buffer as simulated against the buffer as built
memequiv: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_sram_equiv.vvp tb/tb_sram_equiv.v rtl/bank_buf.v \
	        rtl/bank_buf_sram.v rtl/sram_1r1w.v
	$(VVP) $(BUILD)/tb_sram_equiv.vvp

# the older standalone banked store, model and hardware agreeing on conflict counts
mem: | $(BUILD)
	$(IV) -g2012 -o $(BUILD)/tb_bank.vvp tb/tb_bank_mem.v rtl/bank_mem.v
	$(VVP) $(BUILD)/tb_bank.vvp

# coarse area/utilisation estimate if you have yosys
synth: | $(BUILD)
	yosys -q -p "read_verilog $(RTL); hierarchy -top systolic_array; proc; opt; stat" | tail -40

clean:
	rm -rf $(BUILD)
