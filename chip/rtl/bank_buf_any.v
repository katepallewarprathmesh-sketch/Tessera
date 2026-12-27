`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bank_buf_any.v -- one port list, two implementations.
//
// SRAM=0 selects the behavioural array in bank_buf.v, which is what the network was
// measured on through Phase 7. SRAM=1 selects bank_buf_sram.v, which is the same
// machine built out of single port macro instances and no storage flops.
//
// The two are not claimed to be equivalent on the strength of looking similar:
// chip/tb/tb_sram_equiv.v drives both with the same fills, swaps and all three real
// fetch patterns and compares every granted lane every cycle, including the conflict
// and out of range counters. That bench passes with 235 lane reads and no error, and
// it is part of the test suite.
// -----------------------------------------------------------------------------
module bank_buf_any #(
    parameter integer DBG_READ = 0,
    parameter integer W     = 8,
    parameter integer LINE  = 8,
    parameter integer BANKS = 16,
    parameter integer LINES = 128,
    parameter integer LANES = 8,
    parameter integer DBUF  = 1,
    parameter integer AB    = 16,
    parameter integer SRAM  = 0
) (
    input  wire                    clk,
    input  wire                    rst_n,
    input  wire                    f_we,
    input  wire [AB-1:0]           f_line,
    input  wire [LINE*W-1:0]       f_data,
    input  wire                    f2_we,
    input  wire [AB-1:0]           f2_line,
    input  wire [LINE*W-1:0]       f2_data,
    output wire                    f2_ok,
    input  wire                    f_done,
    input  wire                    r_en,
    input  wire                    cnt_en,
    input  wire [LANES*AB-1:0]     r_addr,
    output wire [LANES*W-1:0]      r_data,
    output wire [LANES-1:0]        r_valid,
    input  wire [2:0]              shift_sel,
    input  wire                    swap,
    input  wire                    prime,
    output wire                    front,
    output wire [AB-1:0]           fill_lines,
    output wire                    ready,
    output wire [31:0]             conflicts,
    output wire [31:0]             oob,
    output wire [31:0]             reads
);

    generate
        if (SRAM == 1) begin : g_sram
            bank_buf_sram #(.DBG_READ(DBG_READ), .W(W), .LINE(LINE), .BANKS(BANKS),
                            .LINES(LINES), .LANES(LANES), .DBUF(DBUF), .AB(AB)) u (
                .clk(clk), .rst_n(rst_n), .f_we(f_we), .f_line(f_line), .f_data(f_data),
                .f2_we(f2_we), .f2_line(f2_line), .f2_data(f2_data), .f2_ok(f2_ok),
                .f_done(f_done), .r_en(r_en), .cnt_en(cnt_en), .r_addr(r_addr),
                .r_data(r_data), .r_valid(r_valid), .shift_sel(shift_sel), .swap(swap),
                .prime(prime), .front(front), .fill_lines(fill_lines), .ready(ready),
                .conflicts(conflicts), .oob(oob), .reads(reads));
        end else begin : g_beh
            bank_buf #(.DBG_READ(DBG_READ), .W(W), .LINE(LINE), .BANKS(BANKS),
                       .LINES(LINES), .LANES(LANES), .DBUF(DBUF), .AB(AB)) u (
                .clk(clk), .rst_n(rst_n), .f_we(f_we), .f_line(f_line), .f_data(f_data),
                .f2_we(f2_we), .f2_line(f2_line), .f2_data(f2_data), .f2_ok(f2_ok),
                .f_done(f_done), .r_en(r_en), .cnt_en(cnt_en), .r_addr(r_addr),
                .r_data(r_data), .r_valid(r_valid), .shift_sel(shift_sel), .swap(swap),
                .prime(prime), .front(front), .fill_lines(fill_lines), .ready(ready),
                .conflicts(conflicts), .oob(oob), .reads(reads));
        end
    endgenerate

endmodule
