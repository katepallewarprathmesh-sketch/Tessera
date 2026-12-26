`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// skew_fifo.v -- operand queue that aligns one row or column of a tile.
//
// A systolic array needs A[i][k] and B[k][j] to arrive at PE(i,j) on the same
// cycle, so row i has to be delayed by i cycles and column j by j cycles. This
// module is that delay line, built as a small FIFO so the loader can run ahead of
// the mesh and queue operands instead of stalling it.
//
//   depth is a power of two; push/pop are independent, so the loader can stay
//   one tile ahead and the mesh never waits for memory.
// -----------------------------------------------------------------------------
module skew_fifo #(
    parameter integer W     = 8,
    parameter integer DEPTH = 8,          // power of two
    parameter integer PTRW  = 3           // log2(DEPTH)
) (
    input  wire              clk,
    input  wire              rst_n,
    input  wire              flush,       // drop everything (new tile or new layer)
    input  wire              push,        // write one operand
    input  wire              pop,         // read one operand
    input  wire signed [W-1:0] din,
    output wire signed [W-1:0] dout,      // head of queue
    output wire              empty,
    output wire              full,
    output wire [PTRW:0]     level        // occupancy, for the dashboard
);
    reg signed [W-1:0] mem [0:DEPTH-1];
    reg [PTRW:0] wp, rp;                  // one extra bit: wrap detection

    assign empty = (wp == rp);
    assign full  = (wp[PTRW] != rp[PTRW]) && (wp[PTRW-1:0] == rp[PTRW-1:0]);
    assign dout  = mem[rp[PTRW-1:0]];
    assign level = wp - rp;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wp <= 0;
            rp <= 0;
        end else if (flush) begin
            wp <= 0;
            rp <= 0;
        end else begin
            if (push && !full) begin
                mem[wp[PTRW-1:0]] <= din;
                wp <= wp + 1'b1;
            end
            if (pop && !empty) rp <= rp + 1'b1;
        end
    end
endmodule
