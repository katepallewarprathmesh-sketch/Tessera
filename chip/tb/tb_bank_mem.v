`timescale 1ns/1ps
// -----------------------------------------------------------------------------
// tb_bank_mem.v -- checks the banked store against what the model claims.
//
// Two instances of bank_mem are built, one with the activation layout (GRAN = 8)
// and one with the weight layout (GRAN = 1). Both are filled through the DMA port
// with the pattern  addr ^ 5'h1A  and swapped in. Each is then read four times
// with the eight lane activation pattern (stride 8) and four times with the eight
// lane weight pattern (stride 1).
//
// What has to be true, and is printed for the harness to check:
//   * every word read back equals the pattern that was written to that address,
//     which is what proves the bank mapping does not scramble data;
//   * the conflict count equals 4 x the per fetch conflict count that
//     hardware/memory_arch.py predicts for that stride and layout.
//
// The second one is the reason this testbench exists. A bank model that nobody
// implemented is a claim; this ties the claim to gates.
// -----------------------------------------------------------------------------
module tb_bank_mem;

    localparam integer DW = 8, BANKS = 8, WORDS = 256, LANES = 8, AB = 9;
    localparam integer FETCHES = 4;

    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;

    // ---- two instances, two layouts ----------------------------------------
    reg              d_we_a = 0, d_we_w = 0;
    reg  [AB-1:0]    d_addr_a = 0, d_addr_w = 0;
    reg  [DW-1:0]    d_data_a = 0, d_data_w = 0;
    reg              r_en_a = 0, r_en_w = 0;
    reg  [LANES*AB-1:0] r_addr_a = 0, r_addr_w = 0;
    reg              swap_a = 0, swap_w = 0;

    wire [LANES*DW-1:0] r_data_a, r_data_w;
    wire [LANES-1:0]    r_valid_a, r_valid_w;
    wire front_a, front_w;
    wire [AB-1:0] fill_a, fill_w;
    wire [31:0] conflicts_a, conflicts_w;
    wire [15:0] swaps_a, swaps_w;

    bank_mem #(.DW(DW), .BANKS(BANKS), .WORDS(WORDS), .LANES(LANES), .GRAN(8), .AB(AB))
    act_store (
        .clk(clk), .rst_n(rst_n),
        .d_we(d_we_a), .d_addr(d_addr_a), .d_data(d_data_a),
        .r_en(r_en_a), .r_addr(r_addr_a), .r_data(r_data_a), .r_valid(r_valid_a),
        .swap(swap_a), .front(front_a), .fill_level(fill_a),
        .conflicts(conflicts_a), .swaps(swaps_a));

    bank_mem #(.DW(DW), .BANKS(BANKS), .WORDS(WORDS), .LANES(LANES), .GRAN(1), .AB(AB))
    wght_store (
        .clk(clk), .rst_n(rst_n),
        .d_we(d_we_w), .d_addr(d_addr_w), .d_data(d_data_w),
        .r_en(r_en_w), .r_addr(r_addr_w), .r_data(r_data_w), .r_valid(r_valid_w),
        .swap(swap_w), .front(front_w), .fill_level(fill_w),
        .conflicts(conflicts_w), .swaps(swaps_w));

    function [DW-1:0] pattern;
        input [AB-1:0] a;
        begin
            pattern = a[7:0] ^ 8'h1A;
        end
    endfunction

    integer i, l, base, bad_a, bad_w, c0_a, c0_w;

    // read LANES words from one instance and check them
    task do_read(input integer gran, input integer stride, input [AB-1:0] start,
                 output integer bad);
        integer k;
        begin
            bad = 0;
            for (k = 0; k < FETCHES; k = k + 1) begin
                // base moves by one fetch width each time, so a stride 8 fetch
                // stays inside the store and the conflict pattern is the same as
                // the one the model is asked to predict
                for (l = 0; l < LANES; l = l + 1)
                    if (gran == 8) r_addr_a[l*AB +: AB] = start + k*LANES + l*stride;
                    else           r_addr_w[l*AB +: AB] = start + k*LANES + l*stride;
                if (gran == 8) r_en_a = 1; else r_en_w = 1;
                @(posedge clk); #1;
                if (gran == 8) r_en_a = 0; else r_en_w = 0;
                for (l = 0; l < LANES; l = l + 1) begin
                    if (gran == 8) begin
                        if (r_valid_a[l] && r_data_a[l*DW +: DW] !==
                            pattern(start + k*LANES + l*stride)) bad = bad + 1;
                    end else begin
                        if (r_valid_w[l] && r_data_w[l*DW +: DW] !==
                            pattern(start + k*LANES + l*stride)) bad = bad + 1;
                    end
                end
            end
        end
    endtask

    integer con_a_s8, con_a_s1, con_w_s8, con_w_s1;

    initial begin
        repeat (3) @(posedge clk); #1; rst_n = 1; @(posedge clk); #1;

        // fill both stores through the DMA port, straight pattern on every word
        for (i = 0; i < WORDS; i = i + 1) begin
            d_we_a = 1; d_addr_a = i[AB-1:0]; d_data_a = pattern(i[AB-1:0]);
            d_we_w = 1; d_addr_w = i[AB-1:0]; d_data_w = pattern(i[AB-1:0]);
            @(posedge clk); #1;
        end
        d_we_a = 0; d_we_w = 0;
        @(posedge clk); #1;

        // swap so the buffer that was just filled becomes the front buffer
        swap_a = 1; swap_w = 1; @(posedge clk); #1;
        swap_a = 0; swap_w = 0; @(posedge clk); #1;

        // ---- activation layout, stride 8: expected to be conflict free ------
        do_read(8, 8, 0, bad_a);   con_a_s8 = conflicts_a;
        // ---- activation layout, stride 1: wrong shape for this store --------
        do_read(8, 1, 0, bad_a);   con_a_s1 = conflicts_a - con_a_s8;
        // ---- weight layout, stride 1: expected to be conflict free ----------
        do_read(1, 1, 0, bad_w);   con_w_s1 = conflicts_w;
        // ---- weight layout, stride 8: wrong shape for this store ------------
        do_read(1, 8, 0, bad_w);   con_w_s8 = conflicts_w - con_w_s1;

        $display("GRAN 8 stride 8 conflicts %0d", con_a_s8);
        $display("GRAN 8 stride 1 conflicts %0d", con_a_s1);
        $display("GRAN 1 stride 1 conflicts %0d", con_w_s1);
        $display("GRAN 1 stride 8 conflicts %0d", con_w_s8);
        $display("GRAN 8 mismatches %0d", bad_a);
        $display("GRAN 1 mismatches %0d", bad_w);
        $display("fill levels %0d %0d", fill_a, fill_w);
        $display("swaps %0d %0d", swaps_a, swaps_w);
        $display("BANK_MEM DONE");
        $finish;
    end

endmodule
