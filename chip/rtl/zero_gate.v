`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// zero_gate.v -- sparsity gate in front of one PE multiplier.
//
// 38% of the activation values in this network are exactly zero after ReLU, and
// zeros contribute nothing to a sum. Gating the multiplier on a zero operand does
// not make the wavefront shorter (the operand still has to travel through the
// mesh), but it removes the toggling inside 64 multipliers, which is where the
// dynamic power goes. The counter reports how many multiplies were gated so the
// saving is measurable instead of assumed.
// -----------------------------------------------------------------------------
module zero_gate #(
    parameter integer W = 8
) (
    input  wire                clk,
    input  wire                rst_n,
    input  wire                clr,        // clear the counter at tile start
    input  wire signed [W-1:0] a_in,
    input  wire signed [W-1:0] b_in,
    input  wire                en,         // PE is active this cycle
    output wire                a_zero,     // operand A is zero (or B is)
    output wire                mul_en,     // multiplier clock enable
    output reg  [31:0]         gated       // multiplies gated since clr
);
    assign a_zero = (a_in == {W{1'b0}}) || (b_in == {W{1'b0}});
    assign mul_en = en & ~a_zero;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)      gated <= 32'd0;
        else if (clr)    gated <= 32'd0;
        else if (en && a_zero) gated <= gated + 32'd1;
    end
endmodule
