`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// deep_acc.v -- a K-deep accumulator frame around the mesh.
//
// The first version of this chip broke every GEMM into K = 8 chunks because that
// is the width of one tile. That pays the mesh fill and drain cost (2N-2 = 14
// cycles) once per chunk, which for a 9 tap convolution meant 44 cycles of mesh
// time to do 8 useful cycles of work.
//
// A real accelerator keeps the accumulator live and streams all K behind it:
//
//     cycles = (rows - 1) + (K - 1) + (cols - 1) + 1
//
// so fill and drain are paid once per output block, not once per 8 taps. For the
// dense layer of this network (K = 288) that is 302 cycles for 18,432 multiplies,
// which is 95% of the 64 lanes every cycle. This module owns that frame: it counts
// the wavefront, drives the skew buffers, and raises done exactly once.
// -----------------------------------------------------------------------------
module deep_acc #(
    parameter integer N    = 8,
    parameter integer KMAX = 512
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        start,          // begin a tile
    input  wire [15:0] rows,           // live rows of this tile, 1..N
    input  wire [15:0] cols,           // live columns of this tile, 1..N
    input  wire [15:0] klen,           // taps to stream, 1..KMAX
    output reg  [15:0] cyc,            // cycle inside the tile
    output reg         busy,
    output reg         done,           // one cycle pulse: tile finished
    output reg  [15:0] total_len
);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cyc       <= 16'd0;
            busy      <= 1'b0;
            done      <= 1'b0;
            total_len <= 16'd0;
        end else if (start) begin
            // fill of the first row/column, then K taps, then the drain
            total_len <= (rows - 16'd1) + (klen - 16'd1) + (cols - 16'd1) + 16'd1;
            cyc       <= 16'd0;
            busy      <= 1'b1;
            done      <= 1'b0;
        end else if (busy) begin
            if (cyc + 16'd1 >= total_len) begin
                busy <= 1'b0;
                done <= 1'b1;
                cyc  <= 16'd0;
            end else begin
                cyc <= cyc + 16'd1;
            end
        end else begin
            done <= 1'b0;
        end
    end
endmodule
