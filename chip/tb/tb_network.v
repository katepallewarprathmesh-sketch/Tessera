`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_network.v -- runs the whole network on npu_top and dumps everything.
//
// Input, conv1, conv2, dense, output, in one simulation, using the shipped INT8
// weights and the shipped quantisation constants, with the eight digit images the
// generator chose. Nothing is compared in Verilog: the dump goes back to Python,
// which computes the same arithmetic independently and compares every layer. A
// testbench that checks itself against itself proves nothing.
//
// Files in, all hex, all written by hardware/rtl_network.py:
//   w.hex      weight store, conv1 block, conv2 block, two dense blocks
//   a.hex      the eight input images, 64 bytes each
//   pb.hex     per channel fixed point bias, 64 entries
//   ps.hex     per channel multiplier
//   psh.hex    per channel shift
//   prelu.hex  one flag per layer
//   pnosh.hex  one flag per layer: the classifier is not rounded
//   psat.hex   one clamp per layer
//
// Files out:
//   a_dump.txt activation store after the run: conv1 output and conv2 output
//   lo_dump.txt the ten logits per image, full fixed point width
//   stats.txt  cycles, tiles, zero operand count
// -----------------------------------------------------------------------------
module tb_network;
    // architecture select: 1 = fetch through the banked streaming buffers,
    // DBUF = 0 gives one buffer, DBUF = 1 ping pong
    parameter integer BANKED = 0;
    parameter integer DBUF   = 1;
    parameter integer BANKS  = 16;
    parameter integer WRES   = 0;
    parameter integer SRAM   = 0;
    parameter integer PIPE   = 0;   // 1 = registered product inside every PE
    parameter integer ACTSRAM = 0;  // 1 = activation store on sixteen macro banks
    parameter integer FILL2   = 0;  // 1 = two activation lines a cycle (phase 13A)
    localparam integer N = 8, W = 8, ACCW = 32, OW = 48, BIASW = 32, SCW = 20;
    localparam integer AMEM = 4096;

    reg clk = 0;
    reg rst_n = 0;
    always #5 clk = ~clk;

    reg                 w_load = 0;
    reg signed [W-1:0]  w_din = 0;
    reg [15:0]          w_addr = 0;
    reg                 a_load = 0;
    reg signed [W-1:0]  a_din = 0;
    reg [15:0]          a_addr = 0;
    reg                 p_load = 0;
    reg [5:0]           p_addr = 0;
    reg signed [BIASW-1:0] p_bias = 0;
    reg [SCW-1:0]       p_scale = 0;
    reg [5:0]           p_shift = 0;
    reg                 p_relu = 0, p_noshift = 0;
    reg signed [OW-1:0] p_sat = 0;
    reg                 run = 0;
    wire                busy, done;
    reg [5:0]           lo_addr = 0;
    wire signed [OW-1:0] lo_data;
    reg [11:0]          ba_addr = 0;
    wire signed [W-1:0] ba_data;
    wire [15:0]         ba_debug;
    wire [31:0]         cyc_total, zero_ops;
    wire [15:0]         tiles_done, tile_cycles;
    wire [95:0]         layer_cycles;
    wire [31:0]         requant_cycles;
    wire [31:0]         mem_starve, mem_fill, mem_overlap, mem_conflicts;
    wire [31:0]         mem_oob, mem_prime, mem_defer;
    wire [15:0]         buf_occupancy;
    wire [31:0]         act_conf, act_drop, mem_fill2;

    npu_top #(.N(N), .W(W), .ACCW(ACCW), .OW(OW), .BIASW(BIASW), .SCW(SCW),
              .AMEM(AMEM),
              .BANKED(BANKED), .DBUF(DBUF), .BANKS(BANKS), .WRES(WRES), .SRAM(SRAM),
              .PIPE(PIPE), .ACTSRAM(ACTSRAM), .FILL2(FILL2)) dut (
        .clk(clk), .rst_n(rst_n),
        .w_load(w_load), .w_din(w_din), .w_addr(w_addr),
        .a_load(a_load), .a_din(a_din), .a_addr(a_addr),
        .p_load(p_load), .p_addr(p_addr), .p_bias(p_bias), .p_scale(p_scale),
        .p_shift(p_shift), .p_relu(p_relu), .p_noshift(p_noshift), .p_sat(p_sat),
        .run(run), .busy(busy), .done(done),
        .lo_addr(lo_addr), .lo_data(lo_data),
        .ba_addr(ba_addr), .ba_data(ba_data), .ba_debug(ba_debug),
        .cyc_total(cyc_total), .tiles_done(tiles_done), .zero_ops(zero_ops),
        .tile_cycles(tile_cycles),
        .layer_cycles(layer_cycles), .requant_cycles(requant_cycles),
        .mem_starve(mem_starve), .mem_fill(mem_fill), .mem_overlap(mem_overlap),
        .mem_conflicts(mem_conflicts), .mem_oob(mem_oob), .mem_prime(mem_prime),
        .mem_defer(mem_defer), .buf_occupancy(buf_occupancy),
        .act_conflicts(act_conf), .act_drops(act_drop), .mem_fill2(mem_fill2));

    // ---- activation store trace, for the phase 14 banking study ----------------
    // Off by default. When the plusarg is present the bench writes one line per clock
    // with every access the store actually saw: the wide DMA read, the host load, and
    // the eight requantiser write lanes. That trace is what the banked store is
    // designed and verified against, rather than a guessed access pattern.
    integer atrace = 0;
    integer afd;
    integer tl;
    initial begin
        if ($value$plusargs("ACTTRACE=%d", atrace) && atrace != 0) begin
            afd = $fopen("act_trace.txt", "w");
            $display("ACTTRACE on");
        end
    end
    always @(posedge clk) begin
        if (atrace != 0) begin
            $fwrite(afd, "%0d %0d %0d %0d %0d %0d",
                    cyc_total, dut.u_act.d_addr, dut.u_act.h_load,
                    dut.u_act.h_addr, dut.u_act.h_data, mem_fill);   // mem_fill ticks when the DMA takes a line
            for (tl = 0; tl < N; tl = tl + 1)
                $fwrite(afd, " %0d %0d %0d", dut.u_act.we[tl],
                        dut.u_act.w_addr[tl*12 +: 12], dut.u_act.w_data[tl*W +: W]);
            $fwrite(afd, "\n");
        end
    end

    reg signed [W-1:0]     wimg [0:4095];
    reg signed [W-1:0]     aimg [0:511];
    reg signed [BIASW-1:0] pb   [0:63];
    reg [SCW-1:0]          ps   [0:63];
    reg [5:0]              psh  [0:63];
    reg                    rlu  [0:2];
    reg                    nsh  [0:2];
    reg signed [OW-1:0]    sat  [0:2];

    integer i, f, guard, last_tiles, stall_cnt;
    reg [31:0] cyc_s, tiles_s, zero_s, req_s, starve_s, fill_s, overlap_s;
    reg [31:0] conf_s, oob_s, prime_s, defer_s, conf_act_s, drop_act_s, fill2_s;
    reg [95:0] layer_s;
    reg [15:0] occ_s;
    reg seen_done;

    // schedule trace and deadlock report. The hierarchical references only exist
    // when the banked path was elaborated, so the whole block lives in a generate.
    integer tr = 0;
    integer n_mstart = 0, n_mvalid = 0, n_tstart = 0, n_tdone = 0;
    reg settled_d = 0;
    reg prev_ts = 0, prev_td = 0;
    reg stall_now = 0;

    generate
        if (BANKED != 0) begin : g_trace
            always @(posedge clk) begin
                settled_d <= dut.g_banked.u_dma.fill_settled;
                if (tr < 3000) begin
                    if (dut.mesh_start) n_mstart = n_mstart + 1;
                    if (dut.mesh_valid) n_mvalid = n_mvalid + 1;
                    if (dut.t_start)    n_tstart = n_tstart + 1;
                    if (dut.tile_done)  n_tdone  = n_tdone  + 1;
                    if (dut.t_start && prev_ts) $display("DOUBLE t_start at %0d", cyc_total);
                    if (dut.tile_done && prev_td) $display("DOUBLE tile_done at %0d", cyc_total);
                    prev_ts = dut.t_start;
                    prev_td = dut.tile_done;
                    if (dut.t_start) begin
                        $display("SEQ    cyc %0d want %0d L%0d ready %0d rv %0d front %0d oob %0d conf %0d occ %0d wl %0d live %0d",
                                 cyc_total, dut.g_banked.u_dma.want_id, dut.layer_id,
                                 dut.g_banked.u_dma.ready_id, dut.g_banked.u_dma.ready_v,
                                 dut.g_banked.u_dma.front_id, mem_oob, mem_conflicts,
                                 buf_occupancy, dut.win_len, dut.tile_live);
                        tr = tr + 1;
                    end
                    if (dut.mesh_start)
                        $display("LIVE cyc %0d tile_live %0d busy %0d", cyc_total,
                                 dut.tile_live, dut.mesh_busy);
                    if (dut.g_banked.u_dma.promote) begin
                        $display("PROMO  cyc %0d id %0d", cyc_total,
                                 dut.g_banked.u_dma.want_id);
                        tr = tr + 1;
                    end
                    if (dut.g_banked.u_dma.q_pop) begin
                        $display("POP    cyc %0d id %0d", cyc_total,
                                 dut.g_banked.u_dma.q_id[dut.g_banked.u_dma.q_head]);
                        tr = tr + 1;
                    end
                    if (dut.g_banked.u_dma.fill_settled && !settled_d) begin
                        $display("SETTLE cyc %0d fill_id %0d", cyc_total,
                                 dut.g_banked.u_dma.fill_id);
                        tr = tr + 1;
                    end
                end
                if (stall_now) begin
                    $display("STALL pulses mesh_start %0d mesh_valid %0d t_start %0d tile_done %0d",
                             n_mstart, n_mvalid, n_tstart, n_tdone);
                    $display("STALL dma want %0d ready %0d rv %0d swap %0d front %0d q_cnt %0d head %0d dep %0d retired %0d",
                             dut.g_banked.u_dma.want_id, dut.g_banked.u_dma.ready_id,
                             dut.g_banked.u_dma.ready_v, dut.g_banked.u_dma.need_swap,
                             dut.g_banked.u_dma.front_id, dut.g_banked.u_dma.q_cnt,
                             dut.g_banked.u_dma.q_id[dut.g_banked.u_dma.q_head],
                             dut.g_banked.u_dma.q_dep[dut.g_banked.u_dma.q_head],
                             dut.g_banked.u_dma.retired_cnt);
                    $display("STALL dma a_act %0d w_act %0d af %0d wf %0d prime %0d wait_prime %0d mesh_busy %0d t_start %0d",
                             dut.g_banked.u_dma.a_act, dut.g_banked.u_dma.w_act,
                             dut.g_banked.u_dma.a_filled, dut.g_banked.u_dma.w_filled,
                             dut.g_banked.u_dma.priming, dut.g_banked.u_dma.wait_prime,
                             dut.mesh_busy, dut.t_start);
                    stall_now = 0;
                end
            end
        end
    endgenerate

    initial begin
        $readmemh("w.hex", wimg);
        $readmemh("a.hex", aimg);
        $readmemh("pb.hex", pb);
        $readmemh("ps.hex", ps);
        $readmemh("psh.hex", psh);
        $readmemh("prelu.hex", rlu);
        $readmemh("pnosh.hex", nsh);
        $readmemh("psat.hex", sat);

        repeat (4) @(posedge clk);
        rst_n = 1;
        @(posedge clk);

        for (i = 0; i < 4096; i = i + 1) begin
            w_load = 1; w_addr = i[15:0]; w_din = wimg[i];
            @(posedge clk); #1;
        end
        w_load = 0;

        for (i = 0; i < 512; i = i + 1) begin
            a_load = 1; a_addr = i[15:0]; a_din = aimg[i];
            @(posedge clk); #1; #1;
        end
        a_load = 0;

        for (i = 0; i < 64; i = i + 1) begin
            p_load = 1; p_addr = i[5:0];
            p_bias = pb[i]; p_scale = ps[i]; p_shift = psh[i];
            p_relu = rlu[i/16]; p_noshift = nsh[i/16]; p_sat = sat[i/16];
            @(posedge clk); #1;
        end
        p_load = 0;
        @(posedge clk);

        run = 1;
        @(posedge clk); #1;
        run = 0;

        guard = 0;
        last_tiles = 0;
        stall_cnt = 0;
        seen_done = 0;
        while (seen_done !== 1'b1 && guard < 1000000) begin
            @(posedge clk);
            if (done === 1'b1) seen_done = 1;
            guard = guard + 1;
            if (tiles_done != last_tiles) begin
                last_tiles = tiles_done;
                stall_cnt  = 0;
            end else begin
                stall_cnt = stall_cnt + 1;
            end
            // 4000 cycles without a tile retiring is a deadlock, not a stall
            if (BANKED != 0 && stall_cnt > 4000) begin
                $display("WATCHDOG: no tile retired for %0d cycles, %0d done, cyc %0d",
                         stall_cnt, last_tiles, guard);
                stall_now = 1;
                repeat (2) @(posedge clk);
                $finish;
            end
        end
        repeat (4) @(posedge clk);

        // Freeze the counters before reading the store back. Walking 3,840 words
        // through the store's own port takes cycles, and those cycles must not end up
        // in a cycle count.
        cyc_s = cyc_total; tiles_s = tiles_done; zero_s = zero_ops;
        layer_s = layer_cycles; req_s = requant_cycles;
        starve_s = mem_starve; fill_s = mem_fill; overlap_s = mem_overlap;
        conf_s = mem_conflicts; oob_s = mem_oob; prime_s = mem_prime; defer_s = mem_defer;
        occ_s = buf_occupancy; conf_act_s = act_conf; drop_act_s = act_drop;
        fill2_s = mem_fill2;

        // Read the activation store back through its own port, one word at a time,
        // two clocks apart: on the macro store the word leaves a registered read.
        f = $fopen("a_dump.txt", "w");
        for (i = 0; i < 3840; i = i + 1) begin
            ba_addr = i[11:0];
            @(posedge clk); @(posedge clk); #1;
            $fwrite(f, "%0d\n", $signed(ba_data));
        end
        $fclose(f);

        f = $fopen("lo_dump.txt", "w");
        for (i = 0; i < 80; i = i + 1)
            $fwrite(f, "%0d\n", $signed(dut.logit[i]));
        $fclose(f);

        f = $fopen("stats.txt", "w");
        $fwrite(f, "cycles %0d\n", cyc_s);
        $fwrite(f, "tiles %0d\n", tiles_s);
        $fwrite(f, "zero_ops %0d\n", zero_s);
        $fwrite(f, "layer0_cycles %0d\n", layer_s[31:0]);
        $fwrite(f, "layer1_cycles %0d\n", layer_s[63:32]);
        $fwrite(f, "layer2_cycles %0d\n", layer_s[95:64]);
        $fwrite(f, "requant_cycles %0d\n", req_s);
        $fwrite(f, "mem_starve %0d\n", starve_s);
        $fwrite(f, "mem_fill %0d\n", fill_s);
        $fwrite(f, "mem_overlap %0d\n", overlap_s);
        $fwrite(f, "mem_conflicts %0d\n", conf_s);
        $fwrite(f, "mem_oob %0d\n", oob_s);
        $fwrite(f, "mem_prime %0d\n", prime_s);
        $fwrite(f, "mem_defer %0d\n", defer_s);
        $fwrite(f, "buf_occupancy %0d\n", occ_s);
        $fwrite(f, "act_conflicts %0d\n", conf_act_s);
        $fwrite(f, "act_drops %0d\n", drop_act_s);
        $fwrite(f, "mem_fill2 %0d\n", fill2_s);
        $fwrite(f, "done_seen %0d\n", seen_done);
        $fwrite(f, "guard %0d\n", guard);
        $fclose(f);

        $display("RESULT %s", (seen_done === 1'b1) ? "COMPLETED" : "TIMEOUT");
        $finish;
    end
endmodule
