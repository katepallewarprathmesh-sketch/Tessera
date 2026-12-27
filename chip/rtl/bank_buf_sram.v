`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bank_buf_sram.v -- the streaming buffer built out of macro instances.
//
// Same ports, same mapping, same counters, same cycle behaviour as bank_buf.v, and
// that is the point: this file exists so the buffer that is simulated is the buffer
// that would be built. bank_buf.v infers no memory at all -- its read is a byte
// select out of a line, which no memory pattern matches, so Yosys built sixteen
// thousand bits of storage out of flip flops and the area figure was an upper bound
// that meant nothing. Here every bit lives in an sram_1r1w instance and nothing in
// this file is a storage register:
//
//   storage      BANKS x NCOPY macro instances of LPB lines each, one access a cycle
//   fill         one line a cycle into one bank: one write port, no arbitration
//   read         up to LANES lanes a cycle, arbitrated so that no two lanes take the
//                same bank for different lines, one read port per bank
//   output       the macro's registered data, then a byte select, which is the
//                column mux in front of the tri gate array
//
// The read latency is unchanged from bank_buf.v: the address is presented in cycle t,
// the macro samples it on the edge, and lane data is valid during t+1. bank_buf.v
// does the same thing by reading the array combinationally and registering it, so
// the two modules are cycle compatible and the network does not have to change its
// schedule to use this one. chip/tb/tb_sram_equiv.v drives both with the same
// stimulus -- the three real fetch patterns, fills, swaps, all four granules -- and
// compares every lane every cycle.
//
// One rule that a single port bank imposes and a register array does not: a bank may
// not be read and written in the same cycle. The fill engine only ever writes the
// back buffer and the reader only ever reads the front one, so with two buffers the
// rule holds by construction. With one buffer (DBUF=0) the front and back are the
// same, and the design relies on the DMA never filling while the mesh reads -- which
// is exactly what single buffering means, and what its 1,882 cycles of starvation
// pay for. It is stated here because a shadowed read-modify-write would be silent.
// -----------------------------------------------------------------------------
module bank_buf_sram #(
    parameter integer DBG_READ = 0,
    parameter integer W     = 8,
    parameter integer LINE  = 8,
    parameter integer BANKS = 16,
    parameter integer LINES = 128,
    parameter integer LANES = 8,
    parameter integer DBUF  = 1,
    parameter integer AB    = 16
) (
    input  wire                    clk,
    input  wire                    rst_n,
    // ---- fill side ----------------------------------------------------------
    input  wire                    f_we,
    input  wire [AB-1:0]           f_line,
    input  wire [LINE*W-1:0]       f_data,
    // second fill port, see bank_buf.v: a bank has one write port, so two lines go
    // in together only when they map to different banks, and f2_ok says so
    input  wire                    f2_we,
    input  wire [AB-1:0]           f2_line,
    input  wire [LINE*W-1:0]       f2_data,
    output wire                    f2_ok,
    input  wire                    f_done,
    // ---- read side ----------------------------------------------------------
    input  wire                    r_en,
    input  wire                    cnt_en,
    input  wire [LANES*AB-1:0]     r_addr,
    output wire [LANES*W-1:0]      r_data,
    output reg  [LANES-1:0]        r_valid,
    // ---- control ------------------------------------------------------------
    input  wire [2:0]              shift_sel,
    input  wire                    swap,
    input  wire                    prime,
    output wire                    front,
    output wire [AB-1:0]           fill_lines,
    output wire                    ready,
    // ---- counters -----------------------------------------------------------
    output reg  [31:0]             conflicts,
    output reg  [31:0]             oob,
    output reg  [31:0]             reads
);

    localparam integer LPB  = LINES / BANKS;
    localparam integer NCOPY = (DBUF == 1) ? 2 : 1;
    localparam integer DWB  = LINE * W;
    localparam integer AWB  = (LPB == 1) ? 1 : (LPB == 2) ? 1 : (LPB == 4) ? 2 :
                              (LPB == 8) ? 3 : (LPB == 16) ? 4 : 5;
    localparam integer SHB  = (BANKS == 1) ? 0 : (BANKS == 2) ? 1 : (BANKS == 4) ? 2 :
                              (BANKS == 8) ? 3 : (BANKS == 16) ? 4 : 5;

    reg              front_q;
    reg              ready_q;
    reg [AB-1:0]     filled_q;
    reg [AB-1:0]     occ_q;

    assign front      = front_q;
    assign ready      = ready_q;
    assign fill_lines = occ_q;

    wire wr_buf = (DBUF == 1) ? (prime ? front_q : ~front_q) : 1'b0;
    wire rd_buf = (DBUF == 1) ? front_q : 1'b0;

    // ------------------------------------------------------------------ mapping
    // Continuous assignments, not a combinational always block. A combinational
    // block whose inputs have not changed since time zero may never be evaluated, so
    // the first fill of a run could present an unknown address to the macro and be
    // written nowhere -- which is exactly what the equivalence bench caught. An
    // assign cannot have that problem.
    wire [31:0] f_gran = (1 << shift_sel);
    wire [31:0] f_bank = (f_line >> shift_sel) & (BANKS - 1);
    wire [31:0] f_slot = ((f_line >> (shift_sel + SHB)) << shift_sel)
                         + (f_line & (f_gran - 1));
    wire [31:0] f2_bank = (f2_line >> shift_sel) & (BANKS - 1);
    wire [31:0] f2_slot = ((f2_line >> (shift_sel + SHB)) << shift_sel)
                          + (f2_line & (f_gran - 1));
    assign f2_ok = (f2_bank != f_bank);

    // -------------------------------------------------------------------- read
    // Arbitration with no priority chain and no variable index in the path.
    //
    // The obvious implementation walks the lanes in order and lets the first one win,
    // which is a serial chain eight comparators deep with a running table of which
    // banks are taken. Measured, that chain was the worst path in the whole memory
    // system: the timing pass put this file at 84 MHz with the arbitration in the
    // loop. The same rule can be written with pairwise comparisons only, so every
    // index is a constant, nothing is a mux, and the depth is a comparator plus a
    // three level OR tree:
    //
    //   first[l]      no lower numbered lane wants lane l's bank
    //   same_line[l]  some winning lane wants lane l's bank and the same line
    //   grant[l]      r_en and (first[l] or same_line[l])
    //   bank_raddr[b] OR of the slots of the lanes that won bank b
    //   bank_re[b]    OR of r_en and the lanes that want bank b
    //
    // The grant rule is exactly the one bank_buf.v implements -- a lane is served if
    // it is first to want its bank, or if the lane that won its bank wanted the same
    // line, in which case one line read serves both -- which is what makes the
    // equivalence bench meaningful.
    reg [31:0] this_line [0:LANES-1];
    reg [3:0]  this_bank [0:LANES-1];
    reg [31:0] this_slot [0:LANES-1];
    reg [3:0]  this_sel  [0:LANES-1];
    reg        first     [0:LANES-1];
    reg        same      [0:LANES-1];
    reg        granted   [0:LANES-1];
    reg [31:0] bank_raddr [0:BANKS-1];
    reg        bank_re   [0:BANKS-1];
    integer l, m, b, n_conf, n_oob;
    reg [2:0] rsh;
    reg [31:0] gran;

    always @(*) begin
        rsh  = shift_sel;
        gran = (1 << rsh);

        for (l = 0; l < LANES; l = l + 1) begin
            this_line[l] = r_addr[l*AB +: AB] >> 3;
            this_bank[l] = (this_line[l] >> rsh) & (BANKS - 1);
            this_slot[l] = ((this_line[l] >> (rsh + SHB)) << rsh)
                           + (this_line[l] & (gran - 1));
            this_sel[l]  = r_addr[l*AB +: AB] & 7;
        end

        // first and same, as pairwise comparisons with constant indices
        for (l = 0; l < LANES; l = l + 1) begin
            first[l] = 1'b1;
            same[l]  = 1'b0;
            for (m = 0; m < LANES; m = m + 1) begin
                if (m < l && this_bank[m] == this_bank[l])
                    first[l] = 1'b0;
                if (first[m] && this_bank[m] == this_bank[l] &&
                    this_line[m] == this_line[l])
                    same[l] = 1'b1;
            end
        end

        n_conf = 0;
        n_oob  = 0;
        for (b = 0; b < BANKS; b = b + 1) begin
            bank_re[b]    = 1'b0;
            bank_raddr[b] = 32'd0;
        end
        for (l = 0; l < LANES; l = l + 1) begin
            granted[l] = r_en && (first[l] || same[l]);
            if (granted[l]) begin
                if (cnt_en && this_line[l] >= occ_q) n_oob = n_oob + 1;
            end else if (r_en && cnt_en) begin
                n_conf = n_conf + 1;
            end
            for (b = 0; b < BANKS; b = b + 1) begin
                if (r_en && this_bank[l] == b) begin
                    bank_re[b] = 1'b1;
                    if (first[l]) bank_raddr[b] = this_slot[l];
                end
            end
        end
    end

    // ------------------------------------------------------------------ macros
    // flattened rather than a nested unpacked array: nested arrays of wires are
    // handled inconsistently by the simulators here, and an index of copy*BANKS +
    // bank is no harder to read
    wire [DWB-1:0] bank_rdata [0:NCOPY*BANKS-1];

    genvar gi, gj;
    generate
        for (gi = 0; gi < NCOPY; gi = gi + 1) begin : g_copy
            for (gj = 0; gj < BANKS; gj = gj + 1) begin : g_bank
                // with one copy there is no index to compare, with two the copy
                // select decides which macro instance is touched
                wire this_write_copy = (NCOPY == 1) ? 1'b1 : (wr_buf == gi);
                wire this_read_copy  = (NCOPY == 1) ? 1'b1 : (rd_buf == gi);
                // a fill always writes a whole line, so the byte mask is all ones;
                // it is a port because a real macro has one and a partial line write
                // is the thing that would need it
                sram_1r1w #(.DW(DWB), .AW(AWB), .DB(DWB/8)) u_ram (
                    .clk    (clk),
                    // the fill engine writes one line a cycle into one bank; the read
                    // port of that same bank is idle then, because it is the back
                    // buffer, except with a single buffer where the schedule
                    // guarantees no overlap
                    .we     ((f_we && this_write_copy && (f_bank == gj)) ||
                             (f2_we && this_write_copy && (f2_bank == gj))),
                    .waddr  ((f2_we && (f2_bank == gj)) ? f2_slot[AWB-1:0]
                                                        : f_slot[AWB-1:0]),
                    .wdata  ((f2_we && (f2_bank == gj)) ? f2_data : f_data),
                    .wmask  ({(DWB/8){1'b1}}),
                    .re     (this_read_copy && bank_re[gj]),
                    .raddr  (bank_raddr[gj][AWB-1:0]),
                    .rdata  (bank_rdata[gi*BANKS + gj])
                );
            end
        end
    endgenerate

    // ------------------------------------------------------------------ outputs
    // The macro output is registered, so what a lane gets this cycle was asked for
    // last cycle. The bank and the byte offset travel with it.
    reg [3:0]  lane_bank_q [0:LANES-1];
    reg [3:0]  lane_sel_q  [0:LANES-1];
    reg        rd_buf_q;

    // Column mux and tri gate: pick the copy, then the bank the lane was granted,
    // then the byte inside the line.
    //
    // This was one always @(*) block over an unpacked array of wires, and it was the
    // bug that made the whole SRAM build read back unknown: bank_rdata is driven by
    // the macro instances inside a generate, the block was only sensitive to the two
    // index registers, and the simulator never re-evaluated it when the macro output
    // changed, so r_data stayed x for the life of the run while every bank read was
    // correct. A continuous assign per lane has no sensitivity list to get wrong, and
    // that is why it is written this way.
    genvar gq;
    generate
        for (gq = 0; gq < LANES; gq = gq + 1) begin : g_mux
            if (NCOPY == 1) begin : g_one
                assign r_data[gq*W +: W] =
                    bank_rdata[lane_bank_q[gq]][lane_sel_q[gq]*W +: W];
            end else begin : g_two
                assign r_data[gq*W +: W] =
                    bank_rdata[rd_buf_q ? (BANKS + lane_bank_q[gq]) : lane_bank_q[gq]]
                              [lane_sel_q[gq]*W +: W];
            end
        end
    endgenerate

    // ----------------------------------------------------------------- counters
    integer k;
    always @(posedge clk) begin
        if (!rst_n) begin
            front_q  <= 1'b0;
            ready_q  <= 1'b0;
            filled_q <= 0;
            occ_q    <= 0;
            conflicts <= 0;
            oob       <= 0;
            reads     <= 0;
            r_valid   <= {LANES{1'b0}};
            rd_buf_q  <= 1'b0;
            for (k = 0; k < LANES; k = k + 1) begin
                lane_bank_q[k] <= 0;
                lane_sel_q[k]  <= 0;
            end
        end else begin
            if (f_done) begin
                ready_q <= 1'b1;
                if (prime || DBUF == 0)
                    occ_q <= (f_line + 1 > filled_q) ? f_line + 1 : filled_q;
            end
            if (f_we && (f_line + 1 > filled_q)) filled_q <= f_line + 1;
            if (f2_we && (f2_line + 1 > filled_q)) filled_q <= f2_line + 1;
            if (swap && DBUF == 1) begin
                front_q  <= ~front_q;
                ready_q  <= 1'b0;
                occ_q    <= (f_line + 1 > filled_q) ? f_line + 1 : filled_q;
                filled_q <= 0;
            end

            rd_buf_q <= rd_buf;
            r_valid  <= {LANES{1'b0}};
            for (k = 0; k < LANES; k = k + 1) begin
                if (granted[k]) begin
                    lane_bank_q[k] <= this_bank[k];
                    lane_sel_q[k]  <= this_sel[k];
                    r_valid[k]     <= 1'b1;
                end
            end
            if (r_en && cnt_en) reads <= reads + 1;
            if (n_conf != 0) conflicts <= conflicts + n_conf;
            if (n_oob  != 0) oob       <= oob + n_oob;
        end
    end

endmodule
