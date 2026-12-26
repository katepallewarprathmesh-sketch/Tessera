`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_systolic_array.v -- self-checking testbench for a 4x4 INT8 systolic array.
//
// Feed protocol (what the skew logic expects):
//   cycle k (k = 0..N-1):  a_col = k-th COLUMN of A ,  b_row = k-th ROW of B
// The skew registers stagger the two streams so A[i][k] and B[k][j] land on
// PE(i,j) together on cycle k+i+j.  C is valid LAT = 3N-2 cycles after start.
//
// Run:  make sim        (needs Icarus Verilog: apt install iverilog)
// -----------------------------------------------------------------------------
module tb_systolic_array;
    localparam integer N    = 4;
    localparam integer W    = 8;
    localparam integer ACCW = 32;
    localparam integer LAT  = 3*N - 2;

    // ---- stimulus, flat row-major matrices --------------------------------
    localparam [N*N*W-1:0] A_VEC = {
        8'sd8, 8'sd2, 8'sd3, 8'sd8,
        8'sd1, 8'sd5, 8'sd6, -8'sd5,
        -8'sd8, -8'sd4, -8'sd4, 8'sd7,
        8'sd8, -8'sd9, 8'sd0, 8'sd6
    };
    localparam [N*N*W-1:0] B_VEC = {
        -8'sd7, 8'sd6, -8'sd7, -8'sd1,
        8'sd6, -8'sd4, -8'sd3, -8'sd4,
        8'sd4, -8'sd5, 8'sd9, -8'sd1,
        8'sd0, 8'sd0, 8'sd2, 8'sd1
    };
    // ---- golden result C = A*B -------------------------------------------
        // C row 0: [-32, 25, -19, -11]
        // C row 1: [47, -44, 22, -32]
        // C row 2: [16, -12, 46, 35]
        // C row 3: [-110, 84, -17, 34]
    localparam [N*N*ACCW-1:0] C_VEC = {
        -32'sd32, 32'sd25, -32'sd19, -32'sd11,
        32'sd47, -32'sd44, 32'sd22, -32'sd32,
        32'sd16, -32'sd12, 32'sd46, 32'sd35,
        -32'sd110, 32'sd84, -32'sd17, 32'sd34
    };

    reg                     clk = 0;
    reg                     rst_n = 0;
    reg                     start = 0;
    reg                     in_valid = 0;
    reg  [N*W-1:0]          a_col = 0;
    reg  [N*W-1:0]          b_row = 0;
    wire [N*N*ACCW-1:0]     c_flat;
    wire                    out_valid;

    integer k, i, j, idx, errors = 0;

    always #0.5 clk = ~clk;      // 1 GHz

    systolic_array #(.N(N), .W(W), .ACCW(ACCW)) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .in_valid(in_valid),
        .a_col(a_col), .b_row(b_row), .c_flat(c_flat), .out_valid(out_valid)
    );

    initial begin
        rst_n = 0;
        for (k = 0; k < 3; k = k + 1) @(posedge clk);
        rst_n = 1;

        @(negedge clk);
        start = 1;
        @(negedge clk);
        start = 0;

        // ---- feed phase: k-th column of A , k-th row of B -----------------
        for (k = 0; k < N; k = k + 1) begin
            in_valid = 1;
            for (i = 0; i < N; i = i + 1)
                a_col[i*W +: W] = A_VEC[(i*N + k)*W +: W];     // A[i][k]
            for (j = 0; j < N; j = j + 1)
                b_row[j*W +: W] = B_VEC[(k*N + j)*W +: W];     // B[k][j]
            @(negedge clk);
        end
        in_valid = 0;

        // ---- drain: wait for the wavefront to leave the mesh --------------
        while (out_valid !== 1'b1) @(negedge clk);
        @(negedge clk);

        // ---- check every accumulator against the golden tile -------------
        $display("C (from RTL) =");
        for (i = 0; i < N; i = i + 1) begin
            $write("   ");
            for (j = 0; j < N; j = j + 1) begin
                idx = i*N + j;
                $write("%6d ", $signed(c_flat[idx*ACCW +: ACCW]));
                if (c_flat[idx*ACCW +: ACCW] !== C_VEC[idx*ACCW +: ACCW]) begin
                    $display("\n  MISMATCH C[%0d][%0d] = %0d (expected %0d)",
                             i, j, $signed(c_flat[idx*ACCW +: ACCW]),
                             $signed(C_VEC[idx*ACCW +: ACCW]));
                    errors = errors + 1;
                end
            end
            $write("\n");
        end

        $display("latency = %0d cycles for %0d MACs", LAT, N*N*N);
        if (errors == 0) $display("RESULT: PASS");
        else             $display("RESULT: FAIL (%0d mismatches)", errors);
        $finish;
    end

    initial begin
        #10000;
        $display("RESULT: TIMEOUT -- out_valid never asserted");
        $finish;
    end
endmodule
