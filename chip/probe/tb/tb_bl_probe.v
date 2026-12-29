`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// tb_bl_probe.v -- self-checking testbench for the boundary-law probe.
//
// The golden answer is computed here from the same closed-form stimulus the
// probe generates, so a pass means the mesh really multiplied and the readout
// bus really carried C out of the block. The beats come back through dout, are
// reassembled MSB-justified per beat, and compared element by element against
// the integer reference -- the readout path is checked, not assumed.
//
// It prints one CSV line per frame:
//   CSV,<N>,<MB>,<KLEN>,<cyc_total>,<cyc_drain>,<beats>,<macs>,<ok>
//
// Parameters are overridden by the sweep driver with iverilog -P; defaults make
// the file runnable on its own.
// -----------------------------------------------------------------------------
module tb_bl_probe;
    parameter integer N    = 4;
    parameter integer W    = 8;
    parameter integer ACCW = 32;
    parameter integer MB   = 32;
    parameter integer KLEN = 8;

    localparam integer AW    = N*N*ACCW;
    localparam integer NBEAT = AW / MB;

    reg              clk = 0;
    reg              rst_n = 0;
    reg              start = 0;
    wire [MB-1:0]    dout;
    wire             dout_valid, busy, done;
    wire [15:0]      cyc_total, cyc_drain, beats;

    always #0.5 clk = ~clk;                       // 1 ns period: sim only

    bl_probe #(.N(N), .W(W), .ACCW(ACCW), .MB(MB), .KLEN(KLEN)) dut (
        .clk(clk), .rst_n(rst_n), .start(start),
        .dout(dout), .dout_valid(dout_valid), .busy(busy), .done(done),
        .cyc_total(cyc_total), .cyc_drain(cyc_drain), .beats(beats)
    );

    function signed [W-1:0] a_val(input integer i, input integer k);
        a_val = (i*3 + k*5 + 1);
    endfunction

    function signed [W-1:0] b_val(input integer k, input integer j);
        b_val = (k*7 - j*2 - 3);
    endfunction

    function integer signed golden(input integer i, input integer j);
        integer k, acc;
        begin
            acc = 0;
            for (k = 0; k < KLEN; k = k + 1)
                acc = acc + a_val(i, k) * b_val(k, j);
            golden = acc;
        end
    endfunction

    reg [AW-1:0] got;          // reassembled readout
    integer beats_seen, errors, i, j, idx, n;

    // reassemble: beat 0 lands at the bottom of cap, so beat b occupies
    // [b*MB +: MB] of the word exactly as the probe slices it
    always @(posedge clk) begin
        if (dout_valid) begin
            got[beats_seen*MB +: MB] <= dout;
            beats_seen <= beats_seen + 1;
        end
    end

    initial begin
        got = {AW{1'b0}};
        beats_seen = 0;
        errors = 0;

        repeat (3) @(posedge clk);
        rst_n <= 1'b0;
        repeat (3) @(posedge clk);
        rst_n <= 1'b1;
        repeat (2) @(posedge clk);

        @(negedge clk);
        start <= 1'b1;
        @(negedge clk);
        start <= 1'b0;

        // wait for the frame to finish, with a bound well beyond any legal length
        n = 0;
        while (!done && n < 4000) begin
            @(posedge clk);
            n = n + 1;
        end
        if (!done) begin
            $display("TIMEOUT after %0d cycles", n);
            errors = errors + 1;
        end
        repeat (2) @(posedge clk);

        if (beats_seen != NBEAT) begin
            $display("BEATS %0d expected %0d", beats_seen, NBEAT);
            errors = errors + 1;
        end

        for (i = 0; i < N; i = i + 1) begin
            for (j = 0; j < N; j = j + 1) begin
                idx = i*N + j;
                if ($signed(got[idx*ACCW +: ACCW]) !== golden(i, j)) begin
                    errors = errors + 1;
                    if (errors < 6)
                        $display("MISMATCH c[%0d][%0d] got %0d want %0d",
                                 i, j, $signed(got[idx*ACCW +: ACCW]), golden(i, j));
                end
            end
        end

        $display("CSV,%0d,%0d,%0d,%0d,%0d,%0d,%0d,%0d",
                 N, MB, KLEN, cyc_total, cyc_drain, beats, N*N*KLEN,
                 (errors == 0) ? 1 : 0);
        $finish;
    end
endmodule
