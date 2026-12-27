`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// bank_buf.v -- banked streaming buffer with ping pong, occupancy and conflicts.
//
// This is the store the mesh actually reads from. It replaces the eight read port
// register file with BANKS banks of LINE words each, which is what an SRAM array
// looks like: one access per bank per cycle, so a fetch of eight lanes retires in
// one cycle only if the eight lanes are in eight different banks, or in the same
// bank but the same line, where the line read serves all of them.
//
// Why the interleave is a runtime input
// -------------------------------------
// The three layers fetch at three different strides, and this is the whole reason
// a fixed bank function is not enough:
//
//   conv1   lane addresses differ by 1     (an 8 by 8 image is pixel major)
//   conv2   lane addresses differ by 8     (channel interleaved, 8 channels)
//   dense   lane addresses differ by 128   (eight 128 word rows)
//
// There is a second condition, and it is not optional: the interleave granularity
// GRAN = 1 << shift_sel must not exceed the lines per bank, LINES/BANKS. If it does,
// two different lines inside one granule map to the same physical slot and the fill
// silently overwrites data the reader wants. That is not a conflict, so no counter
// sees it; it just quietly corrupts the layer. Dense reads lanes sixteen lines apart,
// so it wants a coarser granule than conv1, and the granule it can have is bounded by
// the bank count. shift 3 with sixteen banks and 128 lines is the geometry that
// satisfies both: GRAN 8, lines per bank 8.
//
// bank = (line / GRAN) % BANKS with GRAN = 1 << shift_sel:
//
//   conv1   shift 0   eight lanes are bytes of one line   -> one bank, one line
//   conv2   shift 0   eight lanes are eight consecutive lines -> eight banks
//   dense   shift 4   eight lanes are sixteen lines apart -> (line/16) % 8 differs
//
// With shift 0 alone, dense would fold all eight lanes into one bank and take
// eight cycles per fetch. With shift 4 alone, conv1 would too. So the sequencer
// sets shift_sel per layer and the cost of a fetch is a property of the layer,
// measured rather than assumed.
//
// A lane asking for a line that another lane already asked for, in a different
// bank's line, is a conflict: it is not served this cycle and the count goes up.
// Same line is not a conflict, because one line read returns all LINE bytes.
// -----------------------------------------------------------------------------
module bank_buf #(
    parameter integer DBG_READ = 0,
    parameter integer W     = 8,        // bits per word
    parameter integer LINE  = 8,        // words per line, one bank access
    parameter integer BANKS = 8,
    parameter integer LINES = 128,      // lines per buffer (window capacity)
    parameter integer LANES = 8,
    parameter integer DBUF  = 1,        // 1 = ping pong, 0 = one buffer
    parameter integer AB    = 16
) (
    input  wire                    clk,
    input  wire                    rst_n,
    // ---- fill side: one line per cycle into the write buffer ----------------
    input  wire                    f_we,
    input  wire [AB-1:0]           f_line,      // line index within the window
    input  wire [LINE*W-1:0]       f_data,
    // second fill port: phase 13A fills two lines a cycle. A buffer bank has one
    // write port, so the two lines may only go in together when they land in
    // different banks; f2_ok says whether the pair the caller is presenting does.
    // The caller holds the second line for a later cycle when it does not.
    input  wire                    f2_we,
    input  wire [AB-1:0]           f2_line,
    input  wire [LINE*W-1:0]       f2_data,
    output wire                    f2_ok,
    input  wire                    f_done,      // pulse: window complete
    // ---- read side: LANES lanes, one word each ------------------------------
    input  wire                    r_en,
    // counters are only meaningful while a tile is being fetched. Between tiles the
    // read addresses are stale and every lane lands outside the window, which says
    // nothing about the design.
    input  wire                    cnt_en,
    input  wire [LANES*AB-1:0]     r_addr,      // word address within the window
    output reg  [LANES*W-1:0]      r_data,
    output reg  [LANES-1:0]        r_valid,
    // ---- configuration and control ------------------------------------------
    input  wire [2:0]              shift_sel,   // bank interleave, 0 or 4
    input  wire                    swap,        // promote the write buffer
    input  wire                    prime,       // fill the front buffer directly
    output wire                    front,
    output wire [AB-1:0]           fill_lines,  // occupancy of the buffer being filled
    output wire                    ready,
    // ---- counters ------------------------------------------------------------
    output reg  [31:0]             conflicts,
    output reg  [31:0]             oob,         // reads outside the filled window
    output reg  [31:0]             reads
);

    localparam integer LPB = LINES / BANKS;         // lines per bank
    localparam integer DEPTH = (DBUF == 1) ? 2 * LINES : LINES;

    reg [LINE*W-1:0] mem [0:DEPTH-1];

    reg              front_q;
    reg              ready_q;
    reg [AB-1:0]     filled_q;      // lines written into the buffer being filled
    reg [AB-1:0]     occ_q;         // lines resident in the front buffer

    assign front      = front_q;
    assign ready      = ready_q;
    // occupancy of the buffer the mesh is reading, which is what a reader cares
    // about. The fill counter alone would describe the other buffer.
    assign fill_lines = occ_q;

    // The buffer being written: the back one, unless this is the priming fill. With a
    // single buffer there is only one, index 0, and the physical address must not
    // carry a buffer bit at all: DEPTH is LINES, so a stray high bit lands outside the
    // array and reads back as unknown.
    wire wr_buf  = (DBUF == 1) ? (prime ? front_q : ~front_q) : 1'b0;
    wire rd_buf  = (DBUF == 1) ? front_q : 1'b0;

    // ------------------------------------------------------------------ mapping
    // bank = (line >> shift) % BANKS
    // slot = (line / (GRAN*BANKS)) * GRAN + (line % GRAN),  GRAN = 1 << shift
    // the usual tiled interleave, written with shifts so the runtime shift costs
    // a barrel shifter and not a divider. Worked out inline rather than in a
    // function: this Icarus build rejects more than one integer function port.
    // --------------------------------------------------------------------- fill
    // BANKS and LINES are powers of two, so the bank is a mask and the slot is a
    // shift and a mask. Written as division and modulo, which is the obvious way,
    // Yosys instantiates variable dividers and the area triples; the equivalence is
    // exact for powers of two and is checked by the bench.
    localparam integer SHB = (BANKS == 1) ? 0 : (BANKS == 2) ? 1 : (BANKS == 4) ? 2 :
                             (BANKS == 8) ? 3 : (BANKS == 16) ? 4 : (BANKS == 32) ? 5 : 6;
    integer f_bank, f_slot, f_phys, f_addr, f_gran;
    always @(*) begin
        f_gran = (1 << shift_sel);
        f_addr = f_line;
        f_bank = (f_addr >> shift_sel) & (BANKS - 1);
        f_slot = ((f_addr >> (shift_sel + SHB)) << shift_sel)
                 + (f_addr & (f_gran - 1));
        f_phys = wr_buf * LINES + f_bank * LPB + f_slot;
    end

    // the second line's address, evaluated with the same tiled interleave
    integer f2_bank, f2_slot, f2_phys;
    always @(*) begin
        f2_bank = (f2_line >> shift_sel) & (BANKS - 1);
        f2_slot = ((f2_line >> (shift_sel + SHB)) << shift_sel)
                  + (f2_line & (f_gran - 1));
        f2_phys = wr_buf * LINES + f2_bank * LPB + f2_slot;
    end
    assign f2_ok = (f2_bank != f_bank);

    always @(posedge clk) begin
        if (f_we)  mem[f_phys]  <= f_data;
        if (f2_we) mem[f2_phys] <= f2_data;
    end

    // --------------------------------------------------------------------- read
    integer l, r_line, r_bank, r_shift;
    reg [LANES-1:0]      grant;
    reg [BANKS-1:0]      bank_used;
    reg [31:0]           bank_line_sel [0:BANKS-1];
    reg [31:0]           this_line;
    integer              n_conf, n_oob;
    reg [31:0]           r_phys;
    integer              b, r_gran, r_slot;
    reg                  same_line;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            r_data    <= 0;
            r_valid   <= 0;
            front_q   <= 1'b0;
            ready_q   <= 1'b0;
            filled_q  <= 0;
            occ_q     <= 0;
            conflicts <= 32'd0;
            oob       <= 32'd0;
            reads     <= 32'd0;
        end else begin
            if (f_done) begin
                ready_q  <= 1'b1;
                // the priming fill writes the front buffer directly, so its line
                // count becomes resident occupancy at once
                if (prime || DBUF == 0)
                    occ_q <= (f_line + 1 > filled_q) ? f_line + 1 : filled_q;
            end
            if (f_we) begin
                if (f_line + 1 > filled_q) filled_q <= f_line + 1;
            end
            if (f2_we) begin
                if (f2_line + 1 > filled_q) filled_q <= f2_line + 1;
            end
            if (swap && DBUF == 1) begin
                front_q  <= ~front_q;
                ready_q  <= 1'b0;
                occ_q    <= (f_line + 1 > filled_q) ? f_line + 1 : filled_q;
                filled_q <= 0;
            end

            r_valid <= {LANES{1'b0}};
            if (r_en) begin
                if (cnt_en) reads <= reads + 1;
                // decide, for this cycle, which lanes an SRAM could serve
                bank_used = {BANKS{1'b0}};
                // conflicts are accumulated in a variable and committed once: two
                // lanes colliding in the same cycle used to issue two non blocking
                // increments to the same register, so the second overwrote the first
                // and the counter reported one conflict where there were two
                n_conf = 0;
                n_oob  = 0;
                for (l = 0; l < LANES; l = l + 1) begin
                    this_line = r_addr[l*AB +: AB] >> 3;
                    r_bank    = (this_line >> shift_sel) & (BANKS - 1);
                    same_line = 1'b0;
                    if (bank_used[r_bank] && bank_line_sel[r_bank] == this_line)
                        same_line = 1'b1;
                    if (!bank_used[r_bank] || same_line) begin
                        bank_used[r_bank]      = 1'b1;
                        bank_line_sel[r_bank]  = this_line;
                        r_gran = (1 << shift_sel);
                        r_slot = ((this_line >> (shift_sel + SHB)) << shift_sel)
                                 + (this_line & (r_gran - 1));
                        r_phys = rd_buf * LINES + r_bank * LPB + r_slot;
                        r_data[l*W +: W] <=
                            mem[r_phys][(r_addr[l*AB +: AB] & 7) * W +: W];
                        r_valid[l] <= 1'b1;
                        if (DBG_READ)
                            $display("  rd l%0d addr %0d line %0d bank %0d slot %0d phys %0d",
                                     l, r_addr[l*AB +: AB], this_line, r_bank, r_slot, r_phys);
                        // idle reads are not out of bounds, they are just reads of a
                        // buffer that nobody has filled yet
                        if (cnt_en && this_line >= occ_q) n_oob = n_oob + 1;
                    end else begin
                        // another lane holds this bank for a different line
                        if (cnt_en) n_conf = n_conf + 1;
                    end
                end
                if (n_conf != 0) conflicts <= conflicts + n_conf;
                if (n_oob  != 0) oob       <= oob + n_oob;
            end
        end
    end

endmodule
