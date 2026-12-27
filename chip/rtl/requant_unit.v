`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// requant_unit.v -- accumulator to the next layer's representation.
//
// The version this replaces was wrong in four ways, each of which the full
// network test would have failed on:
//
//   1. it truncated (>>> ) where the model rounds half up: floor(x + 0.5). On
//      activations around 40 that is a one unit error on half of all elements.
//   2. it added the bias after the shift, so the bias was in output units. The
//      model adds it before, so the bias is in the same units as the product.
//   3. one scale for the whole tensor. The model's biases and scales are per
//      filter, eight of them on each convolution.
//   4. everything was clamped to INT8, so the ten logits of the final layer
//      could not be read at all.
//
// The arithmetic is one multiply and one add in a fixed point domain:
//
//     whole = acc * scale_q + bias_q          (scale_q is unsigned, bias signed)
//     q     = clamp((whole + 2^(shift-1)) >> shift)
//
// which is floor(whole / 2^shift + 0.5) for every sign of whole, because an
// arithmetic right shift floors. With no_shift set the value is passed through
// unrounded, which is what the classifier needs: rounding a logit to a whole
// number creates ties between classes that the network never had.
// -----------------------------------------------------------------------------
module requant_unit #(
    parameter integer ACCW  = 32,
    parameter integer W     = 8,      // INT8 activation width, kept for compatibility
    parameter integer BIASW = 32,
    parameter integer SCW   = 20,     // scale_q field width, unsigned
    parameter integer OW    = 8       // output width; 48 for the classifier
) (
    input  wire                       clk,
    input  wire                       rst_n,
    input  wire                       en,
    input  wire                       relu,       // clamp negatives to zero
    input  wire                       no_shift,   // classifier: keep the fraction
    input  wire signed [ACCW-1:0]     acc,
    input  wire signed [BIASW-1:0]    bias,
    input  wire        [SCW-1:0]      scale_q,
    input  wire        [5:0]          scale_shift,
    input  wire signed [OW-1:0]       sat,        // clamp high, 127 for activations
    output reg  signed [OW-1:0]       q
);
    localparam integer PW = ACCW + SCW + 1;        // product, one guard bit
    localparam integer WW = PW + 2;                // room for the bias and the round

    wire signed [PW-1:0] prod = $signed(acc) * $signed({1'b0, scale_q});
    wire signed [WW-1:0] whole = prod + $signed(bias);
    // half an ulp, added before the flooring shift
    wire signed [WW-1:0] round_const = (scale_shift == 6'd0) ? {WW{1'b0}}
                                     : ($signed({{(WW-1){1'b0}}, 1'b1}) <<< (scale_shift - 6'd1));
    wire signed [WW-1:0] with_round = whole + round_const;
    wire signed [WW-1:0] shifted = with_round >>> scale_shift;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            q <= {OW{1'b0}};
        end else if (en) begin
            if (no_shift) begin
                // the classifier's fixed point value, sign extended and not clamped
                q <= whole[OW-1:0];
            end else if (relu && whole < 0) begin
                q <= {OW{1'b0}};
            end else if (shifted > $signed({{(WW-OW){1'b0}}, sat})) begin
                q <= sat;
            end else begin
                q <= shifted[OW-1:0];
            end
        end
    end
endmodule
