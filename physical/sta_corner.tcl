# OpenSTA: time a routed block at one process corner. Driven by experiments/routed_sta.py
#
# The route stage times a block once, at tt, with `estimate_parasitics -global_routing`. This
# script re-reads the routed DEF that stage wrote and times the *same geometry* at a chosen
# liberty, extracting wire RC from the actual routed wires with OpenRCX rather than modelling
# them. Nothing is re-placed, re-routed or re-mapped, so the only thing that changes between
# two runs of this file is the corner.
#
# Environment:
#   DESIGN OUT LEF_TECH LEF_CELLS LIB PERIOD_NS RCX EXT_NAME
#
# Prints the paths for the worst eight endpoint groups and one machine readable line,
# `SLACK <seconds>`, which the driver parses. Two lines are printed because the worst group of
# all is often the asynchronous reset's recovery group, and the number a clock target may be
# set from is the clocked one.

set design $::env(DESIGN)
set out    $::env(OUT)
set period $::env(PERIOD_NS)

read_lef $::env(LEF_TECH)
read_lef $::env(LEF_CELLS)
read_liberty $::env(LIB)
read_def $out/$design.routed.def

# the clock port is whatever the block called it: `clk` in chip/rtl, `clk_i` on the probe wrapper
proc pick_port {patterns} {
    foreach p $patterns {
        if {![catch {get_ports $p} r] && [llength $r]} { return [lindex $r 0] }
    }
    return ""
}
set clk_port [pick_port {clk clk_i CLK clk_in clock clk_pad}]
if {$clk_port eq ""} { set clk_port [pick_port {*clk*}] }
if {$clk_port eq ""} { puts "NO_CLOCK_PORT"; exit 1 }
catch {get_full_name $clk_port} clk_name
puts "CLOCK_PORT $clk_name"
create_clock -name core_clock -period $period $clk_port
set ins [lsearch -all -inline -not -glob [all_inputs] $clk_port]
set_input_delay  -clock core_clock [expr {$period * 0.25}] $ins
# a clock brought out on a pin is declared as a clock, exactly as the route stage now does it
set couts {}
foreach p [all_outputs] {
    catch {get_full_name $p} n
    if {[regexp {clk_mon|clk_o|^clk$} $n]} { lappend couts $p }
}
set outs {}
foreach p [all_outputs] {
    if {[lsearch -exact $couts $p] < 0} { lappend outs $p }
}
if {[llength $couts]} {
    # same treatment as the route stage: false pathed rather than declared a clock, so the two
    # flows constrain the same pins the same way and their numbers are comparable
    set_false_path -to $couts
}
set_output_delay -clock core_clock [expr {$period * 0.25}] $outs
set_load 0.05 $outs
# the same exclusion the route stage makes: reset recovery is not a data path
set rst [pick_port {rst_n rst_n_i rst_ni rst arst_n reset_n}]
if {$rst eq ""} { set rst [pick_port {*rst*}] }
if {$rst ne ""} { catch {set_false_path -from $rst} }
set_propagated_clock [all_clocks]

define_process_corner -ext_model_index 0 $::env(EXT_NAME)
if {[catch {extract_parasitics -ext_model_file $::env(RCX)} err]} {
    puts "PARASITICS fell back to the placement model: $err"
    estimate_parasitics -placement
} else {
    puts "PARASITICS extracted from the routed geometry, $::env(EXT_NAME) rules"
}

report_checks -path_delay max -digits 4 -fields {slew cap input transition} \
    -group_count 8 -endpoint_count 1

# worst_slack is reported by the timing engine over every constrained path, which on these
# blocks is the reset recovery group; the clocked answer is the smallest slack among the
# groups printed above and the driver takes it from there. Both are printed so a disagreement
# is visible rather than silent.
if {[catch {puts "SLACK [sta::worst_slack -max]"} err]} {
    puts "SLACK unavailable: $err"
}
exit
