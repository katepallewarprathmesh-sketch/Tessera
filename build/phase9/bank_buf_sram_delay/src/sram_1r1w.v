`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// sram_1r1w.v -- one bank of single port SRAM, written as a memory compiler macro.
//
// Everything the buffers store goes through this module, so the buffers are
// memory-compiler shaped rather than synthesised out of flip flops.
//
// The interface is the standard one, and it is worth naming the pins against the
// bank diagram it corresponds to, because that is the thing that decides whether a
// real macro can be dropped in:
//
//   clk            the macro clock. Address, write data and control are sampled on
//                  the rising edge; there is no latch and no asynchronous path in.
//   we             write enable             -> write driver + column mux
//   waddr[AW-1:0]  write address            -> address MS-flops, then row/column
//                                             predecoder and decoder
//   wdata[DW-1:0]  write data               -> input data MS-flops
//   wmask[DB-1:0]  per byte write mask      -> column mux select
//   re             read enable              -> sense amp enable and tri gate drive
//   raddr[AW-1:0]  read address             -> a second address MS-flop bank
//   rdata[DW-1:0]  read data, registered    -> sense amp outputs through the tri
//                                             gate array onto the data bus
//
// What is modelled and what is abstracted:
//
//   modelled      one access a cycle, and only one. A read and a write to the same
//                 bank in the same cycle is not allowed and is not resolved for you:
//                 the caller has to guarantee it, which is why bank_buf_sram.v has
//                 no read-while-write path and the fill engine only ever touches the
//                 back buffer.
//   modelled      registered read data, one cycle from address to data, which is
//                 what a synchronous macro with sense amplifiers gives you.
//   modelled      byte write mask, here and in the macro, because the dense layer
//                 writes eight lanes into a line that is not always aligned.
//   abstracted    precharge, sense amplifier timing, bit line equalisation. A macro
//                 does that internally and its datasheet gives one access time; this
//                 model gives one cycle, and the number that matters is what the
//                 timing pass says about the logic around the macro, not inside it.
//   abstracted    the physical bit cell. There is no SRAM compiler in this
//                 environment, so there is no extracted macro area, no access time in
//                 picoseconds, and no power. reports/phase8_sram.json carries the
//                 macro list and bit counts, and says plainly that the silicon side
//                 of that needs a memory compiler.
//
// Under SYNTHESIS the module is a blackbox: Yosys keeps the instance, does not build
// flip flops for the array, and reports the instance so the macro count is visible.
// -----------------------------------------------------------------------------
module sram_1r1w #(
    parameter integer DW = 64,      // data width, one bank access
    parameter integer AW = 4,       // words per bank, log2
    parameter integer DB = 8        // write mask is per byte
) (
    input  wire          clk,
    input  wire          we,
    input  wire [AW-1:0] waddr,
    input  wire [DW-1:0] wdata,
    input  wire [DB-1:0] wmask,
    input  wire          re,
    input  wire [AW-1:0] raddr,
    output reg  [DW-1:0] rdata
);

`ifdef SYNTHESIS
    // the compiler's macro stands here
`else
    localparam integer DEPTH = (1 << AW);
    reg [DW-1:0] mem [0:DEPTH-1];
    integer k;

    initial begin
        for (k = 0; k < DEPTH; k = k + 1) mem[k] = {DW{1'b0}};
    end

    // address and write data are sampled on the edge; the read data bus is driven
    // one cycle later, like a macro with a registered output
    always @(posedge clk) begin
        if (we) begin
            for (k = 0; k < DW; k = k + 8) begin
                if (wmask[k/8]) mem[waddr][k +: 8] <= wdata[k +: 8];
            end
        end
        if (re) rdata <= mem[raddr];
    end
`endif

endmodule
