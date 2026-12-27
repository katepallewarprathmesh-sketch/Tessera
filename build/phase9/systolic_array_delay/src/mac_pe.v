`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// mac_pe.v -- single processing element (PE) of the systolic array.
//
// Output-stationary MAC:
//   * every clock the PE consumes one (a,b) operand pair arriving from its
//     left / top neighbour,
//   * multiplies them and accumulates into a local register,
//   * forwards both operands unchanged to its right / bottom neighbour.
//
// That "compute in place, pass it on" behaviour is what makes the array
// *systolic*: no global buses, every wire is one cell long, and each operand is
// loaded from memory once but reused N times.
// -----------------------------------------------------------------------------
module mac_pe #(
    parameter integer W    = 8,   // operand width  (8 = INT8)
    parameter integer ACCW = 32    // accumulator width
) (
    input  wire                   clk,
    input  wire                   rst_n,    // async active-low reset
    input  wire                   en,       // clock-enable (stall the array)
    input  wire                   clear,    // start of frame: seed acc with a*b
    input  wire signed [W-1:0]    a_in,     // from the west
    input  wire signed [W-1:0]    b_in,     // from the north
    output reg  signed [W-1:0]    a_out,    // to the east
    output reg  signed [W-1:0]    b_out,    // to the south
    output reg  signed [ACCW-1:0] acc       // partial sum
);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            a_out <= {W{1'b0}};
            b_out <= {W{1'b0}};
            acc   <= {ACCW{1'b0}};
        end else if (en) begin
            a_out <= a_in;                       // 1-cycle hop east
            b_out <= b_in;                       // 1-cycle hop south
            acc   <= clear ? (a_in * b_in)       // frame start
                           : (acc + a_in * b_in);// accumulate
        end
    end
endmodule
