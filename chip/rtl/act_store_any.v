`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// act_store_any.v -- one activation store interface, two builds behind it.
//
//   ACTSRAM = 0   act_mem.v, the register file: eight read and eight write ports of
//                 flops, which is what the network has been validated on
//   ACTSRAM = 1   act_mem_sram.v, sixteen single ported macro banks, one line read
//                 and one line write a cycle
//
// The point of the wrapper is that everything above it is identical in both builds:
// the sequencer's write lanes, the host preload and the DMA's wide read are the same
// ports with the same timing, so a difference in cycles can only come from the store.
//
// Two things a banked store cannot do, handled here rather than pretended away:
//
//   the wide read is registered   d_ren tells the store a line is actually wanted, and
//                                 the fill engine in npu_top moves its write strobe a
//                                 cycle later to meet the registered data
//   there is no lane read port    the banked datapath feeds the mesh from the stream
//                                 buffer, so the lane read port is unused there and a
//                                 non zero lane address is counted, not ignored
//
// and one thing it needs: an inspection path. Reading a word out of a macro needs the
// macro's own port, so when the datapath is idle (ins_sel) the DMA's address and read
// enable are borrowed, the word arrives two cycles later, and nothing is disturbed
// because nothing else is using the store. During a run ins_sel is low and the store
// belongs to the DMA, exactly as it would in silicon.
// -----------------------------------------------------------------------------
module act_store_any #(
    parameter integer W       = 8,
    parameter integer AW      = 12,
    parameter integer DEPTH   = 4096,
    parameter integer LANES   = 8,
    parameter integer BANKS   = 16,
    parameter integer ACTSRAM = 0
) (
    input  wire                        clk,
    // host preload
    input  wire                        h_load,
    input  wire [AW-1:0]               h_addr,
    input  wire signed [W-1:0]         h_data,
    // requantiser write lanes
    input  wire [LANES-1:0]            we,
    input  wire [LANES*AW-1:0]         w_addr,
    input  wire [LANES*W-1:0]          w_data,
    // lane read port: the register file's mesh feed, unused in the banked datapath
    input  wire [LANES*AW-1:0]         r_addr,
    output wire [LANES*W-1:0]          r_data,
    // wide read for the DMA
    input  wire [AW-1:0]               d_addr,
    input  wire                        d_ren,
    output wire [LANES*W-1:0]          d_data,
    // second wide read lane: phase 13A, two lines a cycle. Consecutive lines are in
    // different banks, so a bank only ever serves one of the lanes in a cycle.
    input  wire [AW-1:0]               d_addr2,
    input  wire                        d_ren2,
    output wire [LANES*W-1:0]          d_data2,
    // inspection, for a testbench only: valid while ins_sel is high
    input  wire                        ins_sel,
    input  wire [AW-1:0]               ba_addr,
    output wire signed [W-1:0]         ba_data,
    // what the banked store had to absorb, so a run reports it instead of assuming it
    output wire [31:0]                 conflicts,
    output wire [31:0]                 drops
);
    generate
        if (ACTSRAM != 0) begin : g_banked_store
            wire [AW-1:0] sel_addr = ins_sel ? {ba_addr[AW-1:3], 3'b000} : d_addr;
            wire          sel_ren  = ins_sel ? 1'b1 : d_ren;
            wire          sel_ren2 = ins_sel ? 1'b0 : d_ren2;
            wire [LANES*W-1:0] wide, wide2;
            wire [31:0] n_read, n_write, n_defer, n_fwd, n_split, n_stall, n_block, n_lane;
            wire [31:0] n_clash;

            act_mem_sram #(.W(W), .AW(AW), .DEPTH(DEPTH), .LANES(LANES), .BANKS(BANKS))
                u_sram (
                    .clk(clk),
                    .h_load(h_load), .h_addr(h_addr), .h_data(h_data),
                    .we(we), .w_addr(w_addr), .w_data(w_data),
                    .r_addr(r_addr), .r_data(),
                    .d_addr(sel_addr), .d_ren(sel_ren), .d_data(wide),
                    .d_addr2(d_addr2), .d_ren2(sel_ren2), .d_data2(wide2),
                    .d_addr_q(), .d_valid(),
                    .cyc_read(n_read), .cyc_write(n_write), .defer_write(n_defer),
                    .fwd_read(n_fwd), .split_write(n_split), .stalled_write(n_stall),
                    .blocked_write(n_block), .lane_read_unsupported(n_lane),
                    .port_collision(n_clash));

            // the word arrives one cycle after the line address, which is what the
            // macro's sense amps give; a testbench holds the address and waits
            reg signed [W-1:0] ba_q;
            always @(posedge clk) ba_q <= wide[ba_addr[2:0]*W +: W];

            assign d_data    = wide;
            assign d_data2   = wide2;
            assign r_data    = {LANES*W{1'b0}};
            assign ba_data   = ba_q;
            assign conflicts = n_block + n_defer;
            assign drops     = n_stall + n_split + n_clash;
        end else begin : g_flat_store
            act_mem #(.W(W), .AW(AW), .DEPTH(DEPTH), .LANES(LANES)) u_flat (
                .clk(clk),
                .h_load(h_load), .h_addr(h_addr), .h_data(h_data),
                .we(we), .w_addr(w_addr), .w_data(w_data),
                .r_addr(r_addr), .r_data(r_data),
                .d_addr(d_addr), .d_data(d_data));

            // the register file has no second wide port: FILL2 is a banked store feature
            assign d_data2 = {LANES*W{1'b0}};

            // A word read out of a flop array, through the same inspection path as the
            // banked build so a testbench can walk both the same way. It is clocked on
            // purpose: a continuous assign from a memory word is not reliably
            // re-evaluated when only the address changes.
            reg signed [W-1:0] ba_q1, ba_q2;
            always @(posedge clk) begin
                ba_q1 <= u_flat.mem[ba_addr];
                ba_q2 <= ba_q1;
            end
            assign ba_data   = ba_q2;
            assign conflicts = 32'd0;
            assign drops     = 32'd0;
        end
    endgenerate
endmodule
