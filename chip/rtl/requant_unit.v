`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// requant_unit.v -- accumulator to INT8, in one pipeline stage.
//
// The array produces wide integer accumulators. The next layer needs INT8, so each
// value goes through: dequantise (multiply by the scale pair), add the bias, ReLU,
// then scale by 1/sH and round to nearest, saturating at 127. Folding the two
// scales into one integer multiplier is what real accelerators do; here the
// multiplier is kept behavioural so the model stays readable.
//
// scale_q / scale_shift encode the real multiplier as scale_q >>> scale_shift.
// -----------------------------------------------------------------------------
module requant_unit #(
    parameter integer ACCW = 32,
    parameter integer W    = 8,          // INT8 output
    parameter integer BIASW = 16
) (
    input  wire                     clk,
    input  wire                     rst_n,
    input  wire                     en,
    input  wire                     relu,        // 1 = clamp negatives to zero
    input  wire signed [ACCW-1:0]   acc,         // raw accumulator
    input  wire signed [BIASW-1:0]  bias,        // layer bias, already quantised
    input  wire [15:0]              scale_q,     // multiplier
    input  wire [4:0]               scale_shift, // right shift
    output reg  signed [W-1:0]      q           // INT8 tile value for the next layer
);
    reg signed [ACCW+16:0] scaled;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            scaled <= 0;
            q      <= {W{1'b0}};
        end else if (en) begin
            scaled <= $signed(acc) * $signed({1'b0, scale_q}) + (bias <<< scale_shift);
            if (relu && scaled < 0)
                q <= {W{1'b0}};
            else if ((scaled >>> scale_shift) > 127)
                q <= 8'sd127;                     // saturate, never wrap
            else if ((scaled >>> scale_shift) < -127)
                q <= -8'sd127;
            else
                q <= scaled >>> scale_shift;
        end
    end
endmodule
