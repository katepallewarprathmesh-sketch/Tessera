`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// act_mem.v -- activation store, LANES read ports and LANES write ports.
//
// The fetch needs a whole A column in one cycle and the requantiser produces a
// whole output row per cycle, so the store is accessed LANES ways on both sides.
// That is eight independent read ports and eight independent write ports, which
// is a register file, not an SRAM.
//
// This is a deliberate choice and it is stated plainly: the point of this module
// is to make the network runnable and verifiable end to end, with no tolerance
// anywhere. The banked replacement is act_mem_sram.v: sixteen single ported macro
// banks, one line a cycle on each side, priced on a recorded trace by
// hardware/act_store.py and proven equivalent to this module by
// chip/tb/tb_act_sram.v. bank_mem.v is the older standalone banked experiment and
// hardware/memory_arch.py is the cost model behind the memory search.
// -----------------------------------------------------------------------------
module act_mem #(
    parameter integer W     = 8,
    parameter integer AW    = 12,
    parameter integer DEPTH = 4096,
    parameter integer LANES = 8
) (
    input  wire                        clk,
    // host load port: one word per cycle, used to preload images and results
    input  wire                        h_load,
    input  wire [AW-1:0]               h_addr,
    input  wire signed [W-1:0]         h_data,
    input  wire [LANES-1:0]            we,           // one write enable per lane
    input  wire [LANES*AW-1:0]         w_addr,       // packed
    input  wire [LANES*W-1:0]          w_data,
    input  wire [LANES*AW-1:0]         r_addr,
    output reg  [LANES*W-1:0]          r_data,       // registered, one cycle later
    // wide read port for the DMA: LANES words starting at d_addr, one per bank.
    // This is the read side that a banked store would have anyway; it is what
    // lets the streaming buffers be filled in one cycle per line.
    input  wire [AW-1:0]               d_addr,
    output wire [LANES*W-1:0]          d_data
);
    reg signed [W-1:0] mem [0:DEPTH-1];
    integer i;
    integer k;
    reg [LANES*W-1:0] d_q;
    // wide read for the DMA, moved below the declaration of mem because Icarus
    // binds names at first use
    always @(*) begin
        for (k = 0; k < LANES; k = k + 1)
            d_q[k*W +: W] = mem[d_addr + k];
    end
    assign d_data = d_q;
    always @(posedge clk) begin
        if (h_load) mem[h_addr] <= h_data;
        for (i = 0; i < LANES; i = i + 1)
            if (we[i]) mem[w_addr[i*AW +: AW]] <= w_data[i*W +: W];
        for (i = 0; i < LANES; i = i + 1)
            r_data[i*W +: W] <= mem[r_addr[i*AW +: AW]];
    end
endmodule
