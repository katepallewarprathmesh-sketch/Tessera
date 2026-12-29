`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// systolic_n4.v -- the product's own block at a size that fits this machine.
//
// `systolic_array` is the thing the product is made of, and it has never had a routed DEF: at
// N = 8 the route is killed by the kernel on this 1 GB workspace (rc = -9 at 57 s) and that has
// stood as gate PHY-1 since the physical work started. The block is parameterised, so the honest
// way to get a real DEF out of it here is to ask for a smaller instance of the *same file* rather
// than to write a different design: this wrapper is the array at N = 4, W = 8, ACCW = 32, with
// ports so that it can be placed at all.
//
// What a DEF at N = 4 buys, and what it does not:
//
//   buys    a routed, timed, equivalence-checked instance of the product's own block, at the
//           same generator, with the same boundary law (2N + klen - 2), so the floorplan and the
//           clock figures are measurements of the array rather than of a stand-in
//   does not the N = 8 floorplan. Area and wire length at N = 8 are not four times these: the
//           mesh's operand forwarding grows as N^2 and the klen sweep changes the duty cycle.
//           The gap stays written down; it is smaller now, and it is not closed.
//
// The port list is the array's own, unchanged. Nothing here reimplements it.
// -----------------------------------------------------------------------------
module systolic_n4 (
    input  wire                clk,
    input  wire                rst_n,
    input  wire                start,
    input  wire [15:0]         klen,
    input  wire                in_valid,
    input  wire [4*8-1:0]      a_col,
    input  wire [4*8-1:0]      b_row,
    output wire [4*4*32-1:0]   c_flat,
    output wire                out_valid
);
    systolic_array #(
        .N(4), .W(8), .ACCW(32), .PIPE(0)
    ) dut (
        .clk(clk), .rst_n(rst_n), .start(start), .klen(klen), .in_valid(in_valid),
        .a_col(a_col), .b_row(b_row), .c_flat(c_flat), .out_valid(out_valid)
    );
endmodule
