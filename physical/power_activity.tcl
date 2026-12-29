# OpenSTA: power with the design's own activity, not the default assumption.
# Driven by experiments/activity_power.py
#
# The route stage reports power vectorless: OpenSTA assumes an activity for every input and
# propagates it. That is a guess about the pins. This file measures the guess instead -- the
# driver records the probe running one real frame, counts the transitions on every top-level port
# in the recording, and writes them out as `set_power_activity` calls. The two power reports below
# are the same netlist, the same extracted wire RC and the same liberty, differing only in whether
# the pins are told what they actually do.
#
# Environment: DESIGN OUT LEF_TECH LEF_CELLS LIB PERIOD_NS RCX EXT_NAME ACT_FILE

set design $::env(DESIGN)
set out    $::env(OUT)
set period $::env(PERIOD_NS)

read_lef $::env(LEF_TECH)
read_lef $::env(LEF_CELLS)
read_liberty $::env(LIB)
read_def $out/$design.routed.def

proc pick_port {patterns} {
    foreach p $patterns {
        if {![catch {get_ports $p} r] && [llength $r]} { return [lindex $r 0] }
    }
    return ""
}
set clk_port [pick_port {clk clk_i CLK clk_in clock clk_pad}]
if {$clk_port eq ""} { set clk_port [pick_port {*clk*}] }
if {$clk_port eq ""} { puts "NO_CLOCK_PORT"; exit 1 }
create_clock -name core_clock -period $period $clk_port
set ins [lsearch -all -inline -not -glob [all_inputs] $clk_port]
set_input_delay  -clock core_clock [expr {$period * 0.25}] $ins
set couts {}
foreach p [all_outputs] {
    catch {get_full_name $p} n
    if {[regexp {clk_mon|clk_o|^clk$} $n]} { lappend couts $p }
}
set outs {}
foreach p [all_outputs] {
    if {[lsearch -exact $couts $p] < 0} { lappend outs $p }
}
if {[llength $couts]} { set_false_path -to $couts }
set_output_delay -clock core_clock [expr {$period * 0.25}] $outs
set_load 0.05 $outs
set rst [pick_port {rst_n rst_n_i rst_ni rst arst_n reset_n}]
if {$rst eq ""} { set rst [pick_port {*rst*}] }
if {$rst ne ""} { catch {set_false_path -from $rst} }
set_propagated_clock [all_clocks]

define_process_corner -ext_model_index 0 $::env(EXT_NAME)
if {[catch {extract_parasitics -ext_model_file $::env(RCX)} err]} {
    puts "PARASITICS fell back to the placement model: $err"
    estimate_parasitics -placement
}

# ---- the guess
puts "POWER baseline vectorless"
report_power

# ---- the measurement
puts "POWER annotating from the recorded frame"
source $::env(ACT_FILE)
puts "POWER annotated"
report_power
exit
