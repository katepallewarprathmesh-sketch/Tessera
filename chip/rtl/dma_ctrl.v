`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// dma_ctrl.v -- tile launcher, prefetch engine, and the counters that say what
//               the compute and the memory actually did.
//
// The sequencer announces a tile; this module decides when the mesh may start on
// it. That gate is the point of the phase. A tile can only start when its operands
// are in a buffer, and the buffer is only worth having if the fill for the next
// tile runs while the current one computes. Whether that ever happens is measured
// here and not assumed: fill, overlap, starvation, start up and deferral cycles are
// counters, and the tile schedule is accounted for between them.
//
// Three rules, each of which cost a redesign to find
//
//   Tile identity, not just validity. "The buffer is ready" is not enough, because
//   readiness of tile j is not readiness of tile j+1. Every fill carries the id of
//   the tile it is filling and promotion waits for the front to hold the tile the
//   sequencer just asked for. Without the id, a fill that is one tile behind
//   silently starts the mesh on the wrong operands.
//
//   A swap may not happen while a fill is in flight. The buffer being written is
//   `not front`, so flipping `front` mid fill sends the remaining lines into the
//   buffer the mesh is reading. Promotion waits for the fill to land, and that wait
//   is exactly the starvation this phase exists to measure.
//
//   A layer opening tile waits for its producer. Its inputs are the previous layer's
//   outputs, still being written back, so its fill is held until the previous tile
//   retires. The hold is counted as deferral, separately from starvation, because
//   it is a property of the layer schedule and not of the memory system.
//
// Schedule
//   tile 0                    nothing to prefetch. Fill it, hold the mesh, and call
//                             the wait start up rather than starvation.
//   tile at a layer boundary   fill held until the previous tile retires.
//   every other tile           prefetched while its predecessor computed.
//
// The two operand streams fill in parallel from two separate stores. Serialising
// them would be pointless: conv2's weights alone are 72 lines against 88 cycles of
// compute, so the fill would never hide behind anything.
// -----------------------------------------------------------------------------
module dma_ctrl #(
    parameter integer LINE = 8,
    parameter integer W    = 8,
    parameter integer AB   = 16,
    parameter integer DBUF = 1,
    // Weight residency. Every tile of a layer reads the same weight block, so with a
    // single weight buffer the block can be loaded once and left in place: the fill
    // for a tile then moves activations only. This is a hardware decision the policy
    // is allowed to make, so it is a parameter and not a rewrite.
    parameter integer WRES = 0,
    parameter integer STARVE_DBG = 0,
    // Phase 13A: two activation lines a cycle. The pair is (line, line + PAIRSTRIDE)
    // and not (line, line + 1), because a buffer bank has one write port and the two
    // lines must land in different banks. With the buffer's tiled interleave the bank
    // is (line >> shift) & (BANKS - 1), so a stride of 8 lines is 8 >> shift apart for
    // shift 0 (conv1, conv2) and 1 apart for shift 3 (dense): different banks either
    // way, with no arbitration in the fill path.
    parameter integer FILL2 = 0,
    parameter integer PAIRSTRIDE = 8
) (
    // the buffer's bank interleave shift: with shift 0 consecutive lines are in
    // different banks, so pairs are adjacent; with shift 3 lines 0..7 share a bank,
    // so the pair stride is PAIRSTRIDE instead
    input  wire [2:0]        a_shift,
    input  wire              clk,
    input  wire              rst_n,
    // ---- from the sequencer --------------------------------------------------
    input  wire              seq_start,        // tile announced
    input  wire              seq_tile_done,    // previous tile fully retired
    input  wire [15:0]       win_base, win_len, w_base, w_len,
    input  wire [15:0]       nxt_win_base, nxt_win_len, nxt_w_base, nxt_w_len,
    input  wire              nxt_valid, nxt_dep,
    // ---- buffer control ------------------------------------------------------
    output wire              a_swap, w_swap,
    output wire              a_prime, w_prime,
    output reg               a_fill_we, w_fill_we,
    output reg  [AB-1:0]     a_fill_line, w_fill_line,
    output reg               a_fill_we2,
    output reg  [AB-1:0]     a_fill_line2,
    output reg               a_fill_done, w_fill_done,
    // ---- read side of the global stores --------------------------------------
    output reg  [15:0]       g_addr,            // activation store, LINE words
    output reg  [15:0]       g_addr2,           // second lane, FILL2 only
    output reg  [15:0]       gw_addr,           // weight store, LINE words
    // ---- mesh ----------------------------------------------------------------
    output reg               mesh_start,
    output reg               have_data,         // the front buffer serves the tile
    // exported so the mesh launch can be combinational with the promotion
    output wire              promote,
    output wire              fill_settled,
    output wire              wait_prime_o,
    // ---- counters ------------------------------------------------------------
    output reg  [31:0]       starve_cycles,     // mesh waiting on a prefetch
    output reg  [31:0]       prime_cycles,      // start up, first tile only
    output reg  [31:0]       fill_cycles,       // cycles with a fill in flight
    output reg  [31:0]       fill2_cycles,      // cycles where two lines went out
    output reg  [31:0]       overlap_cycles,    // fill in flight AND mesh busy
    output reg  [31:0]       defer_cycles,      // held for the previous layer
    input  wire              mesh_busy
);

    // ---- fill engine ---------------------------------------------------------
    reg        a_act, w_act;
    reg [15:0] a_base_s, w_base_s, a_lines, w_lines, a_cnt, w_cnt;

    // ---- tile identity -------------------------------------------------------
    reg [15:0] tile_no;                // tiles announced so far
    reg [15:0] want_id;                // id of the tile being asked for now
    reg [15:0] fill_id;                // tile the in flight fill is building
    reg [15:0] ready_id;               // tile the settled fill built
    reg        ready_v;                // a fill has settled and nobody consumed it

    // ---- descriptor queue ----------------------------------------------------
    // One slot is not enough. A layer opening tile cannot be prefetched until its
    // producer retires, and its successor is announced one cycle later, so with a
    // single slot the successor overwrites a descriptor that has not been filled
    // yet and the schedule deadlocks waiting for a tile nobody will fetch. Four
    // entries absorb that, and more than four can never be outstanding.
    localparam integer QD = 4;
    // tiles retired so far: a layer opening tile with id k may be fetched once
    // tiles 0..k-1 have all retired, i.e. once retired_cnt reaches k. Counting
    // retirements is exact; a "somebody finished" flag is not, because the tile that
    // finished is not necessarily the one this descriptor is waiting for.
    reg [15:0] retired_cnt;
    reg [15:0] w_res_base, w_res_len;   // weight block currently held
    reg [15:0] front_id;               // tile resident in the front buffer
    reg        hold_dep;
    reg [1:0]  q_head, q_tail;
    reg [2:0]  q_cnt;
    reg [15:0] q_id   [0:QD-1];
    reg [15:0] q_a_base [0:QD-1];
    reg [15:0] q_a_len  [0:QD-1];
    reg [15:0] q_w_base [0:QD-1];
    reg [15:0] q_w_len  [0:QD-1];
    reg [QD-1:0] q_dep;

    // ---- schedule state ------------------------------------------------------
    reg        primed, priming, a_filled, w_filled;
    reg        need_swap, wait_prime;
    assign wait_prime_o = wait_prime;

    wire fill_busy = a_act || w_act;
    // fill_settled is declared as a port: it is exported for the launch gate

    // a descriptor may be consumed only when no fill is in flight, no promotion is
    // waiting (the buffer it would write is still the one being read), and no new
    // descriptor is arriving this cycle
    // Promotion: the buffer holds the tile the sequencer asked for, by id. promote is
    // a port, so the launch can be combinational with it.
    assign promote      = need_swap && ready_v && (ready_id == want_id);
    assign fill_settled = a_filled && w_filled;
    wire dep_ok  = (retired_cnt >= q_id[q_head]);
    // Only ever one tile ahead. A double buffer has room for the tile being read and
    // the tile being filled, and no more. Allowing the queue to run further ahead
    // brings back the failure this id tracking exists to prevent: a fill settles for
    // tile k+1 while the mesh is still owed tile k, the single ready slot is
    // overwritten by the later id, and the promotion for k can never be satisfied.
    // With one buffer there is no sense in prefetching at all: the fill would
    // overwrite the tile being read, so it waits for the retirement instead. That is
    // the single buffer case the phase has to report on, not an accident.
    // The block below is on the swap cycle itself, not on the whole promotion wait.
    // A buffer being filled is `not front`, so a fill and a promotion cannot collide
    // unless they happen in the same cycle; blocking for the whole wait is what
    // deadlocked the schedule, because the tile the mesh was waiting for could then
    // never be fetched.
    wire q_pop  = (q_cnt != 0) && !fill_busy && !promote && !seq_start &&
                  (q_id[q_head] == front_id + 16'd1) &&
                  (!q_dep[q_head] || dep_ok) &&
                  ((DBUF == 1) || (retired_cnt >= q_id[q_head]));
    wire q_push = seq_start && nxt_valid;

    // Pairs are (cnt, cnt + ps) with ps = 1 for shift 0 and ps = PAIRSTRIDE for shift
    // 3, so the two lines always land in different banks. The counter walks the first
    // half of a 2*ps block and jumps out of the second half when the block is done,
    // which is what makes the coverage a perfect pairing instead of writing lines
    // twice: a block of 2*ps lines costs ps cycles, so a window of n lines costs
    // ceil(n / 2) cycles and not n.
    wire [15:0] ps      = (a_shift == 3'd0) ? 16'd1 : PAIRSTRIDE[15:0];
    wire [15:0] blk     = a_cnt & ((ps << 1) - 16'd1);
    wire        pair_ok = ((a_cnt + ps) < a_lines);
    wire        pair_last = (blk == (ps - 16'd1));

    assign a_prime = priming;
    assign w_prime = priming;

    // Promotion: the buffer holds the tile the sequencer asked for.
    assign a_swap = promote;
    assign w_swap = promote;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            a_act <= 0; w_act <= 0;
            a_base_s <= 0; w_base_s <= 0; a_lines <= 0; w_lines <= 0;
            a_cnt <= 0; w_cnt <= 0;
            a_fill_we <= 0; w_fill_we <= 0;
            a_fill_we2 <= 0; a_fill_line2 <= 0;
            a_fill_line <= 0; w_fill_line <= 0;
            a_fill_done <= 0; w_fill_done <= 0;
            g_addr <= 0; gw_addr <= 0; g_addr2 <= 0;
            tile_no <= 0; want_id <= 0;
            fill_id <= 0; ready_id <= 0; ready_v <= 0;
            retired_cnt <= 0; hold_dep <= 0;
            w_res_base <= 16'hFFFF; w_res_len <= 16'd0;
            front_id <= 16'd0;
            q_head <= 0; q_tail <= 0; q_cnt <= 0;
            primed <= 0; priming <= 0; a_filled <= 0; w_filled <= 0;
            need_swap <= 0; wait_prime <= 0;
            mesh_start <= 0; have_data <= 0;
            starve_cycles <= 0; prime_cycles <= 0; fill_cycles <= 0; fill2_cycles <= 0;
            overlap_cycles <= 0; defer_cycles <= 0;
        end else begin
            a_fill_done <= 1'b0;
            w_fill_done <= 1'b0;
            mesh_start  <= 1'b0;

            // ------------------------------------------------------ fill engine
            // one line per cycle per stream, address and line index registered
            // together so the line written is the line the address named
            if (a_act) begin
                if (a_cnt < a_lines) begin
                    a_fill_we   <= 1'b1;
                    a_fill_line <= a_cnt;
                    g_addr      <= a_base_s + (a_cnt << 3);
                    // A second line rides along while the pairing phase lasts: the
                    // pair is (cnt, cnt + PAIRSTRIDE), which the stride argument above
                    // makes bank disjoint. After cnt reaches PAIRSTRIDE every line the
                    // pairing phase covered is already in the buffer, so the counter
                    // jumps over that range instead of writing it twice.
                    if ((FILL2 != 0) && pair_ok && (blk < ps)) begin
                        a_fill_we2   <= 1'b1;
                        a_fill_line2 <= a_cnt + ps;
                        g_addr2      <= a_base_s + ((a_cnt + ps) << 3);
                        a_cnt        <= pair_last ? (a_cnt + 16'd1 + ps) : (a_cnt + 16'd1);
                        fill2_cycles <= fill2_cycles + 32'd1;
                    end else begin
                        a_fill_we2 <= 1'b0;
                        a_cnt      <= a_cnt + 16'd1;
                    end
                end else begin
                    a_act       <= 1'b0;
                    a_fill_we   <= 1'b0;
                    a_fill_we2  <= 1'b0;
                    a_fill_done <= 1'b1;
                    a_filled    <= 1'b1;
                end
            end
            if (w_act) begin
                if (w_cnt < w_lines) begin
                    w_fill_we   <= 1'b1;
                    w_fill_line <= w_cnt;
                    gw_addr     <= w_base_s + (w_cnt << 3);
                    w_cnt       <= w_cnt + 16'd1;
                end else begin
                    w_act       <= 1'b0;
                    w_fill_we   <= 1'b0;
                    w_fill_done <= 1'b1;
                    w_filled    <= 1'b1;
                end
            end

            // a fill settles when both streams are done: that is readiness for
            // the id it was building, and for no other
            if (fill_settled && !ready_v) begin
                ready_id <= fill_id;
                ready_v  <= 1'b1;
            end
            if (a_act || w_act || q_cnt != 0) fill_cycles <= fill_cycles + 32'd1;
            if (fill_busy && mesh_busy)       overlap_cycles <= overlap_cycles + 32'd1;

            // ------------------------------------------------- tile announcement
            if (seq_start) begin
                // ids are assigned before the increment: the tile being announced
                // is tile_no, and the one after it is tile_no + 1
                want_id   <= tile_no;
                tile_no   <= tile_no + 16'd1;
                if (!primed) begin
                    // tile 0: fill it and hold the mesh behind the fill
                    primed     <= 1'b1;
                    priming    <= 1'b1;
                    wait_prime <= 1'b1;
                    a_filled   <= 1'b0;
                    w_filled   <= 1'b0;
                    fill_id    <= tile_no;
                    a_base_s   <= win_base;
                    a_lines    <= win_len >> 3;
                    w_base_s   <= w_base;
                    w_lines    <= w_len >> 3;
                    a_cnt      <= 16'd0;
                    w_cnt      <= 16'd0;
                    a_act      <= (win_len != 0);
                    w_act      <= (w_len != 0);
                    a_fill_we  <= 1'b1;
                    w_fill_we  <= 1'b1;
                    a_fill_line<= 16'd0;
                    w_fill_line<= 16'd0;
                    g_addr     <= win_base;
                    gw_addr    <= w_base;
                    a_fill_we2 <= 1'b0;
                    w_res_base <= w_base;
                    w_res_len  <= w_len;
                end else begin
                    need_swap <= 1'b1;
                end
                // the next tile joins the queue, valid from this moment
                if (nxt_valid) begin
                    q_id[q_tail]     <= tile_no + 16'd1;
                    q_a_base[q_tail] <= nxt_win_base;
                    q_a_len[q_tail]  <= nxt_win_len;
                    q_w_base[q_tail] <= nxt_w_base;
                    q_w_len[q_tail]  <= nxt_w_len;
                    q_dep[q_tail]    <= nxt_dep;
                    q_tail <= q_tail + 2'd1;
                end
                hold_dep <= nxt_dep && nxt_valid;
            end

            // ------------------------------------------------ promotion and start
            if (promote) begin
                need_swap <= 1'b0;
                ready_v   <= 1'b0;
                mesh_start<= 1'b1;
                have_data <= 1'b1;
                front_id  <= want_id;
            end

            // ------------------------------------------------------- the counters
            if (wait_prime && !fill_settled) begin
                prime_cycles <= prime_cycles + 32'd1;
            end else if (wait_prime && fill_settled) begin
                wait_prime <= 1'b0;
                priming    <= 1'b0;
                mesh_start <= 1'b1;
                have_data  <= 1'b1;
                front_id   <= 16'd0;       // the priming fill lands in the front
            end
            if (need_swap && !(ready_v && ready_id == want_id)) begin
                starve_cycles <= starve_cycles + 32'd1;
                if (STARVE_DBG) begin
                    $display("STARVE want %0d ready_v %b ready_id %0d a_filled %b w_filled %b",
                             want_id, ready_v, ready_id, a_filled, w_filled);
                end
            end
            if (hold_dep) defer_cycles <= defer_cycles + 32'd1;

            // ----------------------------------------------- prefetch the next tile
            if (seq_tile_done) retired_cnt <= retired_cnt + 16'd1;

            if (q_pop) begin
                a_base_s <= q_a_base[q_head];
                a_lines  <= q_a_len[q_head] >> 3;
                w_base_s <= q_w_base[q_head];
                w_lines  <= q_w_len[q_head] >> 3;
                a_cnt    <= 16'd0;
                w_cnt    <= 16'd0;
                a_act    <= (q_a_len[q_head] != 0);
                a_fill_we<= 1'b1;
                a_fill_line <= 16'd0;
                g_addr   <= q_a_base[q_head];
                a_filled <= 1'b0;
                if ((WRES != 0) && (q_w_base[q_head] == w_res_base) &&
                    (q_w_len[q_head] == w_res_len)) begin
                    // the weights are already in the buffer and the buffer is not
                    // ping ponged, so this tile moves activations only
                    w_act     <= 1'b0;
                    w_fill_we <= 1'b0;
                    w_filled  <= 1'b1;
                end else begin
                    w_act     <= (q_w_len[q_head] != 0);
                    w_fill_we <= 1'b1;
                    w_fill_line <= 16'd0;
                    gw_addr   <= q_w_base[q_head];
                    w_filled  <= 1'b0;
                    w_res_base <= q_w_base[q_head];
                    w_res_len  <= q_w_len[q_head];
                end
                fill_id  <= q_id[q_head];
                // the previous readiness is spent: a new fill is the next tile
                ready_v  <= 1'b0;
                q_head   <= q_head + 2'd1;
                hold_dep <= 1'b0;
            end

            // queue occupancy, with push and pop mutually exclusive by construction
            if (q_push && !q_pop)      q_cnt <= q_cnt + 3'd1;
            else if (q_pop && !q_push) q_cnt <= q_cnt - 3'd1;
        end
    end

endmodule
