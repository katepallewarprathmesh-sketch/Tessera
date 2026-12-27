# Yosys: RTL to a sky130_fd_sc_hd gate netlist, timing driven.
#
#   yosys -c physical/synth.tcl -p ...   (driven by experiments/phase16_pnr.py)
#
# The three variables are set by the driver before this file runs:
#   TOP     top module name
#   LIB     sky130_fd_sc_hd liberty, the tt corner
#   NETLIST output verilog
#   CONSTR  physical/dont_use.txt: cells abc may not use
#
# -D makes abc map against a target period rather than for area alone, so the netlist
# OpenROAD starts from already knows the clock is 5 ns and not infinite.

yosys -import

# one read per file: read_verilog takes a single path, not a space separated list
foreach f [split $::env(RTL_FILES) " "] {
    if {$f ne ""} { read_verilog $f }
}
hierarchy -check -top $::env(TOP)
synth -top $::env(TOP) -flatten
dfflibmap -liberty $::env(LIB)
setundef -zero -undriven
hilomap -hicell sky130_fd_sc_hd__conb_1 HI -locell sky130_fd_sc_hd__conb_1 LO
abc -liberty $::env(LIB) -D $::env(PERIOD_PS) -constr $::env(CONSTR)
opt_clean -purge
opt -full
stat -liberty $::env(LIB)
write_verilog -noattr -noexpr -nodec $::env(NETLIST)
