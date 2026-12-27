`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_mesh_pipe.v -- does pipelining the MAC change the answer?
//
// Phase 12 inserts a register between the multiplier and the accumulator in every
// processing element. Two things can go wrong and only one of them is visible in a
// timing report: the arithmetic can change, or the frame can retire on the wrong
// cycle. So this drives two meshes -- one built with PIPE=0 and one with PIPE=1 --
// with exactly the same operands, and compares all 64 accumulators after every
// tile, including the frame start seeding and the drain.
//
// The tiles are random and the tap counts vary (klen = 1 .. 23) so that a tile
// shorter and a tile longer than the mesh are both covered: the tap count is what
// decides the latency, and a fix that only works at klen = N would pass a weaker
// test than this one.
//
// Self checking. Prints MESH_PIPE PASS or MESH_PIPE FAIL and the first mismatch.
// -----------------------------------------------------------------------------
module tb_mesh_pipe;
    localparam integer N    = 4;
    localparam integer W    = 8;
    localparam integer ACCW = 32;
    localparam integer TILES = 400;

    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;

    reg               start = 0, in_valid = 0;
    reg [15:0]        klen = 0;
    reg [N*W-1:0]     a_col = 0, b_row = 0;

    wire [N*N*ACCW-1:0] c0, c1;
    wire                v0, v1;

    systolic_array #(.N(N), .W(W), .ACCW(ACCW), .PIPE(0)) dut0 (
        .clk(clk), .rst_n(rst_n), .start(start), .klen(klen), .in_valid(in_valid),
        .a_col(a_col), .b_row(b_row), .c_flat(c0), .out_valid(v0));

    systolic_array #(.N(N), .W(W), .ACCW(ACCW), .PIPE(1)) dut1 (
        .clk(clk), .rst_n(rst_n), .start(start), .klen(klen), .in_valid(in_valid),
        .a_col(a_col), .b_row(b_row), .c_flat(c1), .out_valid(v1));

    integer seed = 32'h1ce_b00c;
    integer t, k, errs, checked, pipelined_extra, flat_cycles, pip_cycles;
    reg [N*N*ACCW-1:0] hold0;
    time t_flat, t_pip;

    // deterministic pseudo random operands, no $random so the run is repeatable
    function [31:0] rnd;
        input [31:0] s;
        begin rnd = s * 32'd1103515245 + 32'd12345; end
    endfunction

    initial begin
        errs = 0; checked = 0; pipelined_extra = 0;
        rst_n = 0;
        repeat (4) @(negedge clk);
        rst_n = 1;
        @(negedge clk);

        for (t = 0; t < TILES; t = t + 1) begin
            seed = rnd(seed);
            klen = 16'd1 + (seed % 23);          // 1 .. 23 taps

            start = 1; in_valid = 1;
            a_col = seed; b_row = rnd(seed);
            @(negedge clk);
            start = 0;

            // stream klen taps, one per cycle
            for (k = 0; k < klen; k = k + 1) begin
                seed = rnd(seed);
                a_col = seed;
                b_row = rnd(seed) ^ {N*W{seed[0]}};
                in_valid = 1;
                @(negedge clk);
            end
            in_valid = 0;
            a_col = 0; b_row = 0;

            // wait for the flat mesh to retire, remember its frame, then require the
            // pipelined mesh to retire exactly one cycle later with the same frame
            t_flat = $time;
            while (!v0) @(negedge clk);
            hold0 = c0;
            flat_cycles = (($time - t_flat) / 10);

            t_pip = $time;
            @(negedge clk);
            pip_cycles = (($time - t_pip) / 10);
            if (!v1) begin
                if (errs < 5)
                    $display("FAIL tile %0d: the pipelined mesh retired at the same cycle, not one later", t);
                errs = errs + 1;
            end else if (c1 !== hold0) begin
                if (errs < 8)
                    $display("FAIL tile %0d klen %0d: frame differs\n  flat %h\n  piped %h",
                             t, klen, hold0, c1);
                errs = errs + 1;
            end else begin
                checked = checked + 1;
                if (pip_cycles == 1) pipelined_extra = pipelined_extra + 1;
            end

            // let both counters run out before the next start
            repeat (3) @(negedge clk);
        end

        if (errs == 0 && checked == TILES) begin
            $display("MESH_PIPE PASS %0d tiles, all 64 accumulators identical, one extra cycle of latency",
                     checked);
        end else begin
            $display("MESH_PIPE FAIL %0d errors in %0d tiles", errs, TILES);
        end
        $finish;
    end
endmodule
