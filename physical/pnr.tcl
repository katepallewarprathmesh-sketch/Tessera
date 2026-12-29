# OpenROAD: floorplan, place, clock tree, route, time. Driven by experiments/phase16_pnr.py
#
# The flow runs as two processes rather than one, because the machine this runs on has
# about 650 MB of headroom and TritonRoute is killed by the kernel OOM reaper when it
# inherits the placement and clock tree memory. Splitting at the DEF boundary keeps the
# router's own peak down, and the split is reported rather than hidden.
#
#   MODE=place   floorplan, place, clock tree, write DEF
#   MODE=route   read DEF, global route, detailed route, fillers, post-route timing
#
# Environment:
#   DESIGN LEF_TECH LEF_CELLS LIB NETLIST PERIOD_NS UTIL CELL_AREA OUT
#
# Every stage prints "STAGE <name> <state> peak <mb>MB" so the driver can tell a
# completed flow from one that fell over at routing and still printed a number.

proc peak_mb {} {
    if {[catch {
        set fh [open /proc/self/status r]
        set d [read $fh]
        close $fh
        if {![regexp {VmHWM:[ \t]+([0-9]+)} $d m kb]} { return 0 }
        return [expr {$kb / 1024}]
    }]} { return 0 }
}

proc stage {name script} {
    puts "STAGE $name begin"
    set t0 [clock milliseconds]
    set ok [expr {![catch {uplevel 1 $script} err]}]
    set dt [expr {[clock milliseconds] - $t0}]
    if {!$ok} {
        puts "STAGE $name FAILED $err"
        return 0
    }
    puts "STAGE $name done ${dt}ms peak [peak_mb]MB"
    return 1
}

set design $::env(DESIGN)
set out    $::env(OUT)
set period $::env(PERIOD_NS)
set util   $::env(UTIL)
set mode   [expr {[info exists ::env(MODE)] ? $::env(MODE) : "place"}]

read_lef $::env(LEF_TECH)
read_lef $::env(LEF_CELLS)
read_liberty $::env(LIB)

# A block names its clock whatever its author called it. `chip/rtl` uses clk, the probe wrapper
# uses clk_i because it is the top of a chip rather than a block inside one, and this flow used to
# look only for `clk` -- so `probe_n2` was placed, routed, and timed with *no clock at all*, and the
# only sign was a STA-0337 warning between two thousand lines of log. A routed block with no clock
# tree is not a routed block, so the port is detected and its absence is fatal.
proc pick_port {patterns} {
    foreach p $patterns {
        if {![catch {get_ports $p} r] && [llength $r]} { return [lindex $r 0] }
    }
    return ""
}

proc clock_port {} {
    set p [pick_port {clk clk_i CLK clk_in clock clk_pad}]
    if {$p eq ""} { set p [pick_port {*clk*}] }
    if {$p eq ""} { error "no clock port: the flow cannot time or clock-tree a block without one" }
    return $p
}

proc reset_port {} {
    set p [pick_port {rst_n rst_n_i rst_ni rst arst_n reset_n}]
    if {$p eq ""} { set p [pick_port {*rst*}] }
    return $p
}

# A clock brought out on a pin is a clock, not data. The probe has one (`clk_mon`, so bring-up can
# see the frame clock on a scope) and the first run of this flow timed it as an output with a
# quarter period of external delay -- so the worst "clocked" path on the whole block was the clock
# pin passing signal straight to the monitor pin, and the register to register paths that decide
# the frequency sat behind it in the report. It is declared as a generated clock and false pathed
# to itself, which is what it is.
proc clock_outputs {} {
    set r {}
    foreach p [all_outputs] {
        catch {get_full_name $p} n
        if {[regexp {clk_mon|clk_o|^clk$} $n]} { lappend r $p }
    }
    return $r
}

proc constrain {period} {
    set clk_port [clock_port]
    catch {get_full_name $clk_port} clk_name
    puts "STAGE clock port $clk_name, period $period ns"
    create_clock -name core_clock -period $period $clk_port
    set ins [all_inputs]
    set ins [lsearch -all -inline -not -glob $ins $clk_port]
    set_input_delay  -clock core_clock [expr {$period * 0.25}] $ins
    set couts [clock_outputs]
    set outs {}
    foreach p [all_outputs] {
        if {[lsearch -exact $couts $p] < 0} { lappend outs $p }
    }
    if {[llength $couts]} {
        catch {get_full_name [lindex $couts 0]} cout_name
        puts "STAGE clock output $cout_name, unchecked as data: it is the frame clock on a pin"
        # No `create_generated_clock` here. Declaring the pin a clock makes TritonCTS try to buffer
        # *at* it, and on this build that is a segfault in dbInst::setSourceType -- a crash, not a
        # timing result. The pin is false pathed instead: it carries the clock the host supplies,
        # the scope reads it, and timing it against itself measured nothing.
        set_false_path -to $couts
    }
    set_output_delay -clock core_clock [expr {$period * 0.25}] $outs
    set_load 0.05 $outs
    # reset is asynchronous: recovery and removal are not data paths, and timing them
    # against the clock is how a false violation gets into a report
    set rst [reset_port]
    if {$rst ne ""} { catch {set_false_path -from $rst} }
}

proc post_route_reports {out} {
    estimate_parasitics -global_routing
    # every path group, because the worst group overall is the asynchronous reset
    # recovery group and the number that matters is the clocked one
    report_checks -path_delay max -digits 4 -fields {slew cap input transition} \
        -group_count 6 -endpoint_count 1
    report_design_area
    report_power > $out/power.rpt
    report_power
}

if {$mode eq "place"} {
    read_verilog $::env(NETLIST)
    link_design $design

    # yosys writes constant port connections as literals, and odb turns those into a net
    # named zero_ of signal type GROUND, which TritonRoute refuses (DRT-0305). They are
    # ordinary signal nets here, driven by conb cells, so they are marked as such.
    set block [ord::get_db_block]
    set re_typed 0
    foreach net [$block getNets] {
        if {[$net getSigType] != "SIGNAL"} {
            $net setSigType SIGNAL
            incr re_typed
        }
    }
    puts "STAGE constants $re_typed constant nets re-typed as signal"

    constrain $period

    # core area from the cell area yosys reported, so utilisation means something
    set core_area $::env(CELL_AREA)
    set side [expr {sqrt($core_area / $util)}]
    set die  [expr {$side + 20.0}]
    puts "STAGE cell_area ${core_area} um2, die ${die} um"

    stage floorplan {
        initialize_floorplan -die_area "0 0 $die $die" \
            -core_area "10 10 [expr {$die - 10}] [expr {$die - 10}]" \
            -site unithd
        make_tracks
        place_pins -hor_layers met3 -ver_layers met2
    }

    stage place {
        global_placement -density [expr {$util + 0.1}]
        detailed_placement
    }

    stage cts {
        set buf_list "sky130_fd_sc_hd__clkbuf_1 sky130_fd_sc_hd__clkbuf_2 sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8"
        if {[catch {clock_tree_synthesis -buf_list $buf_list -root_buf sky130_fd_sc_hd__clkbuf_8} err]} {
            clock_tree_synthesis
        }
        set_propagated_clock [all_clocks]
        catch {repair_clock_nets}
        detailed_placement
    }

    stage write {
        write_def $out/$design.placed.def
        write_sdc $out/$design.sdc
    }
    puts "STAGE flow complete"
    exit
}

# MODE=route: fresh process, DEF in, routed DEF and timing out
read_def $out/$design.placed.def
constrain $period
set_propagated_clock [all_clocks]

if {![stage route {
    set_routing_layers -signal met1-met5 -clock met3-met5
    global_route -guide_file $out/$design.guide
    # buffer the long nets before they are pinned down by detailed routing
    estimate_parasitics -global_routing
    catch {repair_design -verbose 0}
    global_route -guide_file $out/$design.guide
    detailed_route -output_drc $out/drc.rpt -verbose 0
}]} {
    puts "STAGE route gave up, keeping the global route for timing"
}

stage finish {
    filler_placement "sky130_fd_sc_hd__fill_8 sky130_fd_sc_hd__fill_4 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_1"
    detailed_placement
}

stage timing { post_route_reports $out }

stage write {
    write_def $out/$design.routed.def
}
puts "STAGE flow complete"
