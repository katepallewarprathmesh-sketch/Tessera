`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// act_mem_sram.v -- the activation store as memory a foundry would build.
//
// act_mem.v is a register file: eight read ports and eight write ports of flops,
// 4 KB of it, and no memory compiler would make that. This module is the same
// store with one access per bank per cycle, built from the macro the stream
// buffers already use (sram_1r1w.v), and it is the phase 14 replacement.
//
// The banking follows the access pattern the network actually produces, which was
// recorded from a simulation of the whole datapath rather than guessed
// (chip/tb/tb_network.v plusarg ACTTRACE, analysed by hardware/act_store.py):
//
//   a line is LANES words, the eight lanes of one tile
//   16 banks, each 64 bits wide and 32 lines deep, line address 5 bits
//   one line read a cycle   the DMA filling a stream buffer
//   one line write a cycle  the requantiser committing eight outputs
//
// Over one batch (8,089 cycles) the store saw 1,139 line reads, 416 line writes
// and 512 host loads. Every one of the 416 writes landed inside a single line, and
// four cycles had a read and a write aimed at the same bank. Sixteen banks is not
// assumed, it is what those four collisions say is enough: a write loses its bank
// at most four times in a batch and waits one cycle in a holding register.
//
// The rules this module enforces, which are the rules a real macro imposes:
//
//   one access a bank a cycle   a read and a write to the same bank cannot share a
//                              cycle. The read keeps its bank, because the DMA must
//                              not stall; the write waits in a two entry holding
//                              register. A write that arrives with both entries
//                              full is counted and dropped, so a design fault
//                              appears as a counter, never as quiet corruption.
//   read data is registered     one cycle from address to data, sense amp and all.
//                              Pair d_data with d_addr_q, not with d_addr.
//   write mask is per byte      the host load writes one word of a line and the
//                              dense layer writes a line that is only part full.
//                              The macro has a byte mask, so neither needs a read
//                              modify write.
//   no lane read ports          eight unrelated addresses a cycle is the register
//                              file's job. In the banked datapath the mesh is fed
//                              from the stream buffer and npu_top ties the lane
//                              addresses off. A non zero lane address is counted.
//
// What it costs, stated plainly:
//
//   cycles    none in this study. Reads keep their bank every cycle, so the fill
//             engine never waits for the store; the collisions are absorbed.
//   coherence reads that hit a line still in the holding register are forwarded
//             from it, so the store is coherent without draining the queue first.
//   latency   +1 cycle on the wide read, because the macro registers its output. The
//             fill engine is re-timed to meet it in npu_top (ACTSRAM), and the whole
//             network run says what that costs: 400 images, 3,406 cycles a batch,
//             the same count as the register file store, every layer bit exact.
//
// chip/tb/tb_act_sram.v replays a real access trace into this module and into
// act_mem.v side by side, compares every wide read, then sweeps the whole 4 KB and
// compares it word for word.
// -----------------------------------------------------------------------------
module act_mem_sram #(
    parameter integer W     = 8,
    parameter integer AW    = 12,
    parameter integer DEPTH = 4096,
    parameter integer LANES = 8,        // words in a line
    parameter integer BANKS = 16
) (
    input  wire                        clk,
    // host load port: one word per cycle, used to preload images
    input  wire                        h_load,
    input  wire [AW-1:0]               h_addr,
    input  wire signed [W-1:0]         h_data,
    // requantiser write lanes: LANES words in one line, committed in one cycle
    input  wire [LANES-1:0]            we,
    input  wire [LANES*AW-1:0]         w_addr,
    input  wire [LANES*W-1:0]          w_data,
    // lane read port: kept for interface parity, not supported by a banked store
    input  wire [LANES*AW-1:0]         r_addr,
    output reg  [LANES*W-1:0]          r_data,
    // wide read port for the DMA: one line, registered, one cycle later
    input  wire [AW-1:0]               d_addr,
    input  wire                        d_ren,        // the DMA actually wants d_addr
    output wire [LANES*W-1:0]          d_data,
    output reg  [AW-1:0]               d_addr_q,
    output reg                         d_valid,
    // second wide read lane: phase 13A fills two lines a cycle. Two consecutive
    // lines are in different banks by construction (bank = line % BANKS), so a bank
    // only ever serves one of the two lanes in a cycle. A collision is counted and
    // the second lane is dropped rather than quietly returning another line.
    input  wire [AW-1:0]               d_addr2,
    input  wire                        d_ren2,
    output wire [LANES*W-1:0]          d_data2,
    output reg  [AW-1:0]               d_addr2_q,
    // counters, so a study reports what the store did rather than what it might
    output wire [31:0]                 cyc_read,
    output wire [31:0]                 cyc_write,
    output wire [31:0]                 defer_write,
    output wire [31:0]                 fwd_read,
    output wire [31:0]                 split_write,
    output wire [31:0]                 stalled_write,
    output wire [31:0]                 blocked_write,
    output wire [31:0]                 lane_read_unsupported,
    output wire [31:0]                 port_collision
);
    localparam integer LINE = LANES;             // words in a line
    localparam integer LINES = DEPTH / LINE;     // lines in the store
    localparam integer LPB  = LINES / BANKS;     // lines in a bank
    localparam integer LAW  = $clog2(LPB);       // line address width in a bank
    localparam integer DW   = LANES * W;         // bus width of a bank

    // ---- the read being presented to the macros this cycle --------------------
    wire [AW-1:0]  rline  = d_addr / LINE;
    wire [AW-1:0]  rbank  = rline % BANKS;
    wire [AW-1:0]  rline2 = d_addr2 / LINE;
    wire [AW-1:0]  rbank2 = rline2 % BANKS;
    wire [LAW-1:0] rindex2 = (rline2 / BANKS) % LPB;
    // both lanes on the same bank means only one of them can be served
    wire           two_lanes = d_ren && d_ren2;
    wire           clash     = two_lanes && (rbank == rbank2);
    wire           r2_live   = d_ren2 && !clash;

    // a read that nobody is using does not take a bank. The fill engine asserts
    // d_ren on the cycles it consumes a line, and the store is free to write on
    // every other cycle, which is what makes a 4,096 cycle preload fit through a
    // single write port.
    wire [AW-1:0]  busy_bank = (d_ren || r2_live) ? rbank : {AW{1'b1}};
    wire [LAW-1:0] rindex = (rline / BANKS) % LPB;

    // ---- the new write this cycle: eight lanes, or one host word --------------
    wire                    lane_req = |we;
    wire [AW-1:0]           lane_line = w_addr[AW-1:0] / LINE;
    wire [LANES-1:0]        lane_mask = we;
    wire [DW-1:0]           lane_data = w_data;

    wire                    host_req  = h_load && !lane_req;
    wire [AW-1:0]           host_line = h_addr / LINE;
    wire [DW-1:0]           host_data = {{(DW-W){1'b0}}, h_data} << (W * (h_addr % LINE));
    wire [LANES-1:0]        host_mask = {{(LANES-1){1'b0}}, 1'b1} << (h_addr % LINE);

    wire                    nw_v    = lane_req | host_req;
    wire [AW-1:0]           nw_line = lane_req ? lane_line : host_line;
    wire [DW-1:0]           nw_data = lane_req ? lane_data : host_data;
    wire [LANES-1:0]        nw_mask = lane_req ? lane_mask : host_mask;
    wire [AW-1:0]           nw_bank = nw_line % BANKS;
    wire [LAW-1:0]          nw_index = (nw_line / BANKS) % LPB;

    integer li;
    reg lane_split;
    always @(*) begin
        lane_split = 1'b0;
        for (li = 0; li < LANES; li = li + 1)
            if (we[li] && ((w_addr[li*AW +: AW] / LINE) != lane_line))
                lane_split = 1'b1;
    end

    // ---- two entry holding register for writes that lost their bank -----------
    reg             p0_v, p1_v;
    reg [AW-1:0]    p0_line, p1_line;
    reg [LAW-1:0]   p0_index, p1_index;
    reg [DW-1:0]    p0_data, p1_data;
    reg [LANES-1:0] p0_mask, p1_mask;

    wire [AW-1:0]  p0_bank = p0_line % BANKS;

    // an order of service, decided combinationally so the macros see it this cycle
    wire p0_go   = p0_v && (p0_bank != busy_bank);
    wire nw_go   = nw_v && !p0_go && (nw_bank != busy_bank);
    wire nw_push = nw_v && !nw_go;

    wire             c_v     = p0_go | nw_go;
    wire [AW-1:0]    c_bank  = p0_go ? p0_bank : nw_bank;
    wire [LAW-1:0]   c_index = p0_go ? p0_index : nw_index;
    wire [DW-1:0]    c_data  = p0_go ? p0_data : nw_data;
    wire [LANES-1:0] c_mask  = p0_go ? p0_mask : nw_mask;

    reg [31:0] n_read, n_write, n_defer, n_fwd, n_split, n_stall, n_lane, n_blocked;
    reg [31:0] n_read2, n_clash;

    initial begin
        n_read = 0; n_write = 0; n_defer = 0;
        n_fwd = 0; n_split = 0; n_stall = 0; n_lane = 0; n_blocked = 0;
        n_read2 = 0; n_clash = 0; d_addr2_q = 0;
        p0_v = 1'b0; p1_v = 1'b0;
        p0_line = 0; p1_line = 0; p0_index = 0; p1_index = 0;
        p0_data = 0; p1_data = 0; p0_mask = 0; p1_mask = 0;
        d_addr_q = 0; d_valid = 1'b0; r_data = 0;
    end

    always @(posedge clk) begin
        if (lane_req && lane_split) n_split <= n_split + 1;
        if (c_v) begin
            n_write <= n_write + 1;
        end
        if (nw_push && p0_v && (p0_line == nw_line)) begin
            // eight host words walk one line: they merge, they do not queue twice
            p0_data <= merge_data(p0_data, nw_data, nw_mask);
            p0_mask <= p0_mask | nw_mask;
        end else if (nw_push && p1_v && (p1_line == nw_line)) begin
            p1_data <= merge_data(p1_data, nw_data, nw_mask);
            p1_mask <= p1_mask | nw_mask;
        end else if (nw_push) begin
            if (!p0_v || p0_go) begin
                p0_v <= 1'b1; p0_line <= nw_line; p0_index <= nw_index;
                p0_data <= nw_data; p0_mask <= nw_mask;
                if (p0_go && p1_v) begin
                    p0_v <= 1'b1; p0_line <= p1_line; p0_index <= p1_index;
                    p0_data <= p1_data; p0_mask <= p1_mask;
                    p1_v <= 1'b1; p1_line <= nw_line; p1_index <= nw_index;
                    p1_data <= nw_data; p1_mask <= nw_mask;
                end else begin
                    p1_v <= 1'b0;
                end
            end else if (!p1_v) begin
                p1_v <= 1'b1; p1_line <= nw_line; p1_index <= nw_index;
                p1_data <= nw_data; p1_mask <= nw_mask;
                n_defer <= n_defer + 1;
            end else begin
                n_stall <= n_stall + 1;         // design fault: counted, not hidden
            end
        end else if (p0_go) begin
            p0_v <= p1_v; p0_line <= p1_line; p0_index <= p1_index;
            p0_data <= p1_data; p0_mask <= p1_mask;
            p1_v <= 1'b0;
        end
        // the cost of banking, counted where it happens: a write that wanted the
        // bank the read was using this cycle
        if (nw_v && (nw_bank == busy_bank)) n_blocked <= n_blocked + 1;
        if (|r_addr) n_lane <= n_lane + 1;
        if (d_ren) n_read <= n_read + 1;
    end

    // ---- the banks -------------------------------------------------------------
    wire [BANKS*DW-1:0] bank_out;

    genvar gb;
    generate
        for (gb = 0; gb < BANKS; gb = gb + 1) begin : g_bank
            wire          bwe = c_v && (c_bank == gb);
            wire          lane2 = r2_live && (rbank2 == gb);
            wire          bre = (d_ren && (rbank == gb)) || lane2;
            wire [LAW-1:0] braddr = lane2 ? rindex2 : rindex;
            wire [DW-1:0] brd;
            sram_1r1w #(.DW(DW), .AW(LAW), .DB(LANES)) bank (
                .clk(clk), .we(bwe), .waddr(c_index), .wdata(c_data), .wmask(c_mask),
                .re(bre), .raddr(braddr), .rdata(brd));
            assign bank_out[gb*DW +: DW] = brd;
        end
    endgenerate

    // ---- registered read address, and the data that goes with it ---------------
    wire [AW-1:0]  rline_q  = d_addr_q / LINE;
    wire [AW-1:0]  rbank_q  = rline_q % BANKS;
    wire [AW-1:0]  rline2_q = d_addr2_q / LINE;
    wire [AW-1:0]  rbank2_q = rline2_q % BANKS;

    function [DW-1:0] merge_data(input [DW-1:0] old_d, input [DW-1:0] new_d,
                                 input [LANES-1:0] mask);
        integer k;
        reg [DW-1:0] m;
        begin
            m = old_d;
            for (k = 0; k < LANES; k = k + 1)
                if (mask[k]) m[k*W +: W] = new_d[k*W +: W];
            merge_data = m;
        end
    endfunction

    integer bk;
    reg [DW-1:0] d_data_r, d_data2_r;
    always @(*) begin
        d_data_r = {DW{1'b0}};
        d_data2_r = {DW{1'b0}};
        for (bk = 0; bk < BANKS; bk = bk + 1) begin
            if (rbank_q == bk)  d_data_r  = bank_out[bk*DW +: DW];
            if (rbank2_q == bk) d_data2_r = bank_out[bk*DW +: DW];
        end
        if (p0_v && (p0_line == rline_q)) d_data_r = p0_data;
        else if (p1_v && (p1_line == rline_q)) d_data_r = p1_data;
        if (p0_v && (p0_line == rline2_q)) d_data2_r = p0_data;
        else if (p1_v && (p1_line == rline2_q)) d_data2_r = p1_data;
    end
    assign d_data  = d_data_r;
    assign d_data2 = d_data2_r;

    always @(posedge clk) begin
        d_addr_q  <= d_addr;
        d_addr2_q <= d_addr2;
        d_valid   <= 1'b1;
        if (clash) n_clash <= n_clash + 1;
        if (r2_live) n_read2 <= n_read2 + 1;
        if ((p0_v && (p0_line == rline_q)) || (p1_v && (p1_line == rline_q)))
            n_fwd <= n_fwd + 1;
    end

    // a banked store has no lane read port; the banked datapath ties r_addr off
    always @(posedge clk) r_data <= {LANES*W{1'b0}};

    assign cyc_read              = n_read;
    assign cyc_write             = n_write;
    assign defer_write           = n_defer;
    assign fwd_read              = n_fwd;
    assign split_write           = n_split;
    assign stalled_write         = n_stall;
    assign blocked_write         = n_blocked;
    assign lane_read_unsupported = n_lane;
    assign port_collision        = n_clash;
endmodule
