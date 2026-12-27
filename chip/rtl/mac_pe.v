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
    parameter integer ACCW = 32,  // accumulator width
    parameter integer PIPE = 0    // 0: multiply and add in one cycle, 1: registered product
) (
    input  wire                   clk,
    input  wire                   rst_n,    // async active-low reset
    input  wire                   en,       // forwarding and multiply enable (stall the array)
    input  wire                   acc_en,   // accumulator enable: one cycle longer than en when pipelined
    input  wire                   clear,    // start of frame: seed acc with a*b
    input  wire signed [W-1:0]    a_in,     // from the west
    input  wire signed [W-1:0]    b_in,     // from the north
    output reg  signed [W-1:0]    a_out,    // to the east
    output reg  signed [W-1:0]    b_out,    // to the south
    output reg  signed [ACCW-1:0] acc       // partial sum
);
    generate
        if (PIPE == 0) begin : g_one_stage
            // The shipped expression, left exactly as it was. Naming an intermediate product
            // here would be tidier and would also move the synthesis mapping by a few hundred
            // cells and 4 MHz, because abc's mapping is a heuristic over the netlist it is
            // given; keeping the text identical keeps the baseline identical.
            // Multiply and accumulate in one clock, on one enable. Fastest possible
            // throughput, and the reason the mesh is the binding block: the multiply
            // sits on the accumulate path.
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    a_out <= {W{1'b0}};
                    b_out <= {W{1'b0}};
                    acc   <= {ACCW{1'b0}};
                end else if (en) begin
                    a_out <= a_in;                        // 1-cycle hop east
                    b_out <= b_in;                        // 1-cycle hop south
                    if (acc_en)
                        acc <= clear ? (a_in * b_in)               // frame start seeds
                                     : (acc + a_in * b_in);        // accumulate
                end
            end
        end else begin : g_two_stage
            // Full precision signed product: widening it into the accumulator is a sign
            // extension and nothing else, so the arithmetic is identical.
            wire signed [2*W-1:0] prod = a_in * b_in;
            // Two stages: the multiplier owns a clock, the accumulator path is one 32-bit
            // add. Taps still stream one per cycle, so throughput is unchanged; the cost is
            // one extra cycle per tile, not per tap.
            //
            // The forwarding enable and the accumulate enable are separate on purpose. The
            // wavefront must keep moving on the old window -- forwarding one cycle too long
            // walks the operand stream through the mesh an extra hop and misaligns every
            // downstream PE -- while the accumulator needs exactly one more cycle to absorb
            // the product registered on the last tap.
            reg signed [2*W-1:0] prod_q;
            reg                  seed_q;

            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    a_out  <= {W{1'b0}};
                    b_out  <= {W{1'b0}};
                    acc    <= {ACCW{1'b0}};
                    prod_q <= {(2*W){1'b0}};
                    seed_q <= 1'b0;
                end else begin
                    if (en) begin
                        a_out  <= a_in;                   // forwarding is unchanged
                        b_out  <= b_in;
                        prod_q <= prod;                   // stage 1: multiply only
                        seed_q <= clear;                  // was this the seed tap?
                    end
                    if (acc_en)
                        acc <= seed_q ? prod_q            // stage 2: add only
                                     : (acc + prod_q);
                end
            end
        end
    endgenerate
endmodule
