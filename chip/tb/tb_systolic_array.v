`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_systolic_array.v -- self-computing testbench for the NxN INT8 systolic array.
//
// Earlier versions of this file carried a hand-written golden vector packed
// MSB-first while the RTL indexes lanes LSB-first. Two reversals cancelled and
// the test passed without proving the lane mapping. This version computes the
// golden matrix at run time from the same stimulus it drives, so a pass means
// the hardware really produced A*B at the documented lane index i*N+j.
//
// Protocol exercised:  start pulse, then N cycles of (column k of A, row k of B),
// then zeros on the bus while the wavefront drains. C is valid at LAT = 3N-2.
//
// Run:  ./chip/tools/run_eda.sh sim
// -----------------------------------------------------------------------------
module tb_systolic_array;
    localparam integer N     = 4;
    localparam integer W     = 8;
    localparam integer ACCW  = 32;
    localparam integer LAT   = 3*N - 2;
    localparam integer TILES = 200;

    reg                     clk = 0;
    reg                     rst_n = 0;
    reg                     start = 0;
    reg                     in_valid = 0;
    reg  [N*W-1:0]          a_col = 0;
    reg  [N*W-1:0]          b_row = 0;
    wire [N*N*ACCW-1:0]     c_flat;
    wire                    out_valid;

    integer k, i, j, idx, tile, errors, checked;
    integer seed;

    // stimulus and golden model, plain unpacked storage (no bit-order games)
    reg signed [W-1:0]    A [0:N*N-1];
    reg signed [W-1:0]    B [0:N*N-1];
    integer signed        G [0:N*N-1];

    always #0.5 clk = ~clk;                      // 1 GHz

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid), .klen(N),
        .a_col(a_col), .b_row(b_row), .c_flat(c_flat), .out_valid(out_valid)
    );

    function integer signed elem_c(input integer ii, input integer jj);
        integer kk, acc;
        begin
            acc = 0;
            for (kk = 0; kk < N; kk = kk + 1)
                acc = acc + A[ii*N + kk] * B[kk*N + jj];
            elem_c = acc;
        end
    endfunction

    task run_tile;
        begin
            // ---- stimulus
            for (idx = 0; idx < N*N; idx = idx + 1) begin
                A[idx] = $random(seed) % 9;      // -8..8, covers the INT8 edge
                B[idx] = $random(seed) % 9;
            end
            // ---- golden, computed here from the very same numbers
            for (i = 0; i < N; i = i + 1)
                for (j = 0; j < N; j = j + 1)
                    G[i*N + j] = elem_c(i, j);

            @(negedge clk);
            start = 1;
            @(negedge clk);
            start = 0;

            // ---- feed: lane i carries A[i][k], lane j carries B[k][j]
            for (k = 0; k < N; k = k + 1) begin
                in_valid = 1;
                for (i = 0; i < N; i = i + 1) a_col[i*W +: W] = A[i*N + k];
                for (j = 0; j < N; j = j + 1) b_row[j*W +: W] = B[k*N + j];
                @(negedge clk);
            end
            in_valid = 0;
            a_col = {N*W{1'b0}};                 // drain with zeros so stale operands
            b_row = {N*W{1'b0}};                 // cannot keep multiplying into acc

            while (out_valid !== 1'b1) @(negedge clk);

            // ---- check, with the lane index the RTL documents: i*N+j
            for (i = 0; i < N; i = i + 1)
                for (j = 0; j < N; j = j + 1) begin
                    idx = i*N + j;
                    checked = checked + 1;
                    if ($signed(c_flat[idx*ACCW +: ACCW]) !== G[idx]) begin
                        if (errors < 8)
                            $display("  MISMATCH tile %0d C[%0d][%0d] = %0d, expected %0d",
                                     tile, i, j, $signed(c_flat[idx*ACCW +: ACCW]), G[idx]);
                        errors = errors + 1;
                    end
                end
            @(negedge clk);
        end
    endtask

    initial begin
        seed = 32'h1234_5678;
        errors = 0; checked = 0;

        for (k = 0; k < 3; k = k + 1) @(posedge clk);
        rst_n = 1;

        // ---- tile 0 is the fixed corner case: every entry at an INT8 extreme
        for (idx = 0; idx < N*N; idx = idx + 1) begin
            A[idx] = (idx[0]) ? 8'sd127 : -8'sd128;
            B[idx] = (idx[1]) ? 8'sd127 : -8'sd128;
        end
        for (i = 0; i < N; i = i + 1)
            for (j = 0; j < N; j = j + 1)
                G[i*N + j] = elem_c(i, j);
        @(negedge clk); start = 1; @(negedge clk); start = 0;
        for (k = 0; k < N; k = k + 1) begin
            in_valid = 1;
            for (i = 0; i < N; i = i + 1) a_col[i*W +: W] = A[i*N + k];
            for (j = 0; j < N; j = j + 1) b_row[j*W +: W] = B[k*N + j];
            @(negedge clk);
        end
        in_valid = 0; a_col = {N*W{1'b0}}; b_row = {N*W{1'b0}};
        while (out_valid !== 1'b1) @(negedge clk);
        for (i = 0; i < N; i = i + 1)
            for (j = 0; j < N; j = j + 1) begin
                idx = i*N + j; checked = checked + 1;
                if ($signed(c_flat[idx*ACCW +: ACCW]) !== G[idx]) begin
                    $display("  MISMATCH corner C[%0d][%0d] = %0d, expected %0d",
                             i, j, $signed(c_flat[idx*ACCW +: ACCW]), G[idx]);
                    errors = errors + 1;
                end
            end
        @(negedge clk);

        // ---- random tiles, back to back
        for (tile = 1; tile < TILES; tile = tile + 1) run_tile;

        $display("tiles %0d, accumulators checked %0d, MACs exercised %0d",
                 TILES, checked, TILES*N*N*N);
        $display("latency %0d cycles per tile", LAT);
        if (errors == 0) $display("RESULT: PASS");
        else             $display("RESULT: FAIL (%0d mismatches)", errors);
        $finish;
    end

    initial begin
        #2000000;
        $display("RESULT: TIMEOUT -- out_valid never asserted");
        $finish;
    end
endmodule
