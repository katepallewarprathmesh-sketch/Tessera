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
# PDN=1 gives the block tap cells and a supply grid; without it the flow is signal only, which is
# what every report before the probe was: a routed circuit with nothing to route power on
set pdn    [expr {[info exists ::env(PDN)] ? $::env(PDN) : "0"}]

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

    # ---- power and testability, which the signal routing alone never had
    #
    # A DEF with no rails is not a design a shuttle can accept, and it is also not a design that
    # can be checked: every "no DRC violations" run before this one was of a circuit with nothing
    # to violate on the supply layers. Order matters -- cells are placed first so the tap cells and
    # the rails land on legal sites, then the grid is built, and only then is signal routing asked
    # to work around it. `PDN=1` turns it on, so a block can be measured either way.
    if {$pdn} {
        stage tapcell {
            # one tap per ~13 um: the rule is about latch-up, and a row of stdcells longer than
            # that without a tap to the substrate is a rule violation no router will report
            tapcell -distance 13 -tapcell_master sky130_fd_sc_hd__tapvpwrvgnd_1
            puts "STAGE taps [llength [get_cells TAP_*]] tap cells placed"
        }
        stage pdn {
            # `add_global_connection` is what ties every stdcell's VPWR/VGND pin to the nets: it
            # writes the `( * VPWR )` global connection into the DEF. This build has no separate
            # `global_connect` command, which is what the first attempt at this stage called.
            add_global_connection -net VPWR -pin_pattern {^VPWR$} -power
            add_global_connection -net VGND -pin_pattern {^VGND$} -ground
            set_voltage_domain -name CORE -power VPWR -ground VGND
            define_pdn_grid -name stdcell -starts_with POWER -voltage_domains CORE
            # met1 rails on the stdcell row pitch, then met4 and met5 straps at 27 um: met1 for the
            # cells, met4/met5 for the current. Signal routing is kept off met4 and met5 when the
            # grid is on, so it is this grid and not a signal wire that owns them.
            add_pdn_stripe -grid stdcell -layer met1 -width 0.48 -pitch 2.72 -offset 0
            add_pdn_stripe -grid stdcell -layer met4 -width 1.6 -pitch 27.0 -offset 8.0
            add_pdn_stripe -grid stdcell -layer met5 -width 1.6 -pitch 27.0 -offset 8.0
            add_pdn_connect -grid stdcell -layers {met1 met4}
            add_pdn_connect -grid stdcell -layers {met4 met5}
            pdngen
            puts "STAGE grid [llength [get_nets *]] nets after the grid"
            # the grid is only real if it is connected: this is OpenROAD's own consistency check
            # over the supply shapes, and it is run here rather than trusted
            if {![catch {check_power_grid -net VPWR} pg]} {
                puts "STAGE powergrid_check VPWR $pg"
            } else {
                puts "STAGE powergrid_check FAILED $pg"
            }
        }
    }

    stage place {
        # with a grid and tap cells already in the rows there is less legal area free than the
        # utilisation target assumes, and OpenROAD says so: GPL-0302, "use a higher -density",
        # which is the opposite of the usual advice and exactly right -- the taps are fixed, so
        # the placer has to pack tighter around them, not looser
        global_placement -density [expr {$pdn ? 0.65 : $util + 0.1}]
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
    # With a grid on met4 and met5 the router is given met1-met3 as its default, because the supply
    # straps are on the other two. `SIG_LAYERS` overrides it, which is how the alternative -- let
    # the router have every layer and treat the grid as an obstruction -- gets measured.
    if {[info exists ::env(SIG_LAYERS)]} {
        set_routing_layers -signal $::env(SIG_LAYERS) -clock met3-met5
        puts "STAGE routing layers $::env(SIG_LAYERS) from SIG_LAYERS"
    } elseif {$pdn} {
        set_routing_layers -signal met1-met3 -clock met1-met3
    } else {
        set_routing_layers -signal met1-met5 -clock met3-met5
    }
    global_route -guide_file $out/$design.guide
    # buffer the long nets before they are pinned down by detailed routing
    estimate_parasitics -global_routing
    catch {repair_design -verbose 0}
    global_route -guide_file $out/$design.guide
    # antenna repair has to happen when there is still room to add a wire to the diode: after
    # detailed routing it answers GRT-0221, "cannot create wire for net busy_o", because every
    # track on that net is taken. So the diodes go in after global routing and the detailed router
    # then routes them along with everything else.
    check_antennas -report_file $out/antenna_before.rpt
    if {[catch {repair_antennas sky130_fd_sc_hd__diode_2/DIODE -iterations 8} err]} {
        puts "STAGE antenna_repair error $err"
    } else {
        puts "STAGE antenna_repair inserted diodes"
    }
    global_route -guide_file $out/$design.guide
    detailed_route -output_drc $out/drc.rpt -verbose 0
}]} {
    puts "STAGE route gave up, keeping the global route for timing"
}

stage finish {
    filler_placement "sky130_fd_sc_hd__fill_8 sky130_fd_sc_hd__fill_4 sky130_fd_sc_hd__fill_2 sky130_fd_sc_hd__fill_1"
    detailed_placement
}

# Antenna rules are a fabrication rule the router's own DRC count does not cover: a long wire landing
# on a gate collects charge during the etch and damages the gate. The probe has five such nets and
# nothing in this flow used to ask. The check runs before the repair (in the route stage, while there
# is still room for a diode) and again here, and both counts are printed -- "clean after repair" and
# "clean because nobody asked" are different claims.
stage antenna_check {
    check_antennas -report_file $out/antenna_after.rpt
}

stage timing { post_route_reports $out }

stage write {
    write_def $out/$design.routed.def
}
puts "STAGE flow complete"
