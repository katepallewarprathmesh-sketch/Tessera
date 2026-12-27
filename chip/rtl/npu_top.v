`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// npu_top.v -- the whole datapath: sequencer, activation store, fetch, mesh,
//              requantisation, and the classifier readout.
//
// What changed from the tile engine this replaces, and why
// ------------------------------------------------------
// The previous top could run one tile per start pulse and nothing else. Three
// problems made a full network run impossible:
//
//   1. the A operand path fed tap i of the current pixel to lane i. The mesh does
//      its own skewing internally, so it needs the same tap for every lane, one
//      pixel per lane. The old front end could not present a matrix column.
//   2. the timer and the mesh disagreed about how long a tile takes, so a tile
//      would have been cut short and the accumulators read while still moving.
//   3. the activation buffers were write only, so layer n+1 had nothing to read.
//
// The fetch below issues a whole A column per cycle out of the activation store
// and reads the matching weight row. Both are synchronous, so the address for tap
// k is issued one cycle before the mesh consumes it, which is what an SRAM needs
// and what the memory model in MEMORY.md charges for.
//
// Layer geometry, all runtime values of the sequencer:
//
//   conv1  A[i][k] = image[i/36][ (k/3), (k%3) ] shifted to pixel i       K = 9
//   conv2  A[i][k] = conv1out[ i/16 ][ (k%9)/3, (k%9)%3 ][ k/9 ]          K = 72
//   dense  A[i][k] = conv2out[ i ][ k ]                                  K = 128
//
// The classifier's ten logits are kept in a separate file at full fixed point
// width, because rounding them to whole numbers creates ties between classes.
// -----------------------------------------------------------------------------
module npu_top #(
    parameter integer N     = 8,
    parameter integer W     = 8,
    parameter integer ACCW  = 32,
    parameter integer IMG   = 8,
    parameter integer MAP   = 6,           // conv1 output map is MAP x MAP
    parameter integer MAP2  = 4,           // conv2 output map is MAP2 x MAP2
    parameter integer CH    = 8,           // channels, also the filter count
    parameter integer NC    = 10,          // classes
    parameter integer OW    = 48,          // classifier fixed point width
    parameter integer BIASW = 32,
    parameter integer SCW   = 20,
    parameter integer WMEM  = 4096,
    parameter integer AMEM  = 4096,
    // ---- memory subsystem ---------------------------------------------------
    // BANKED = 1 routes the mesh's operand fetch through the banked streaming
    // buffers instead of the multi port register file. DBUF selects ping pong:
    // with one buffer the fill and the compute cannot overlap at all, which is
    // the point of building both and measuring both.
    parameter integer BANKED = 0,
    parameter integer DBUF   = 1,
    parameter integer BANKS  = 16,
    parameter integer WRES   = 0,
    // ---- arithmetic pipeline ------------------------------------------------
    // PIPE = 1 gives every processing element a registered product, so the
    // multiplier and the accumulator each own a clock instead of sharing one.
    // Throughput is unchanged (taps still stream one per cycle); the cost is one
    // extra cycle per tile, and the win is whatever the timing pass measures.
    parameter integer PIPE   = 0,
    // SRAM=1 builds the two streaming buffers out of sram_1r1w macro instances
    // instead of behavioural arrays. The cycle behaviour is identical -- the
    // equivalence bench pins that down -- so nothing else in this file changes: the
    // difference is that the storage is memory and not sixteen thousand flip flops.
    parameter integer SRAM   = 0,
    parameter integer BUFLINES = 128,
    // ACTSRAM = 1 puts the activation store on sixteen single ported macro banks
    // (act_store_any.v, act_mem_sram.v). The read is then registered, so the fill
    // strobe moves a cycle later; that latency is measured, not absorbed for free.
    parameter integer ACTSRAM = 0,
    // FILL2 = 1 issues two activation lines a cycle (phase 13A): a second read lane
    // on the store, a second write port on the buffer, and the pair (line, line + 8)
    // chosen so the two lines are always in different banks.
    parameter integer FILL2 = 0
) (
    input  wire                     clk,
    input  wire                     rst_n,
    // ---- host: weight store -------------------------------------------------
    input  wire                     w_load,
    input  wire signed [W-1:0]      w_din,
    input  wire [15:0]              w_addr,
    // ---- host: activation store --------------------------------------------
    input  wire                     a_load,
    input  wire signed [W-1:0]      a_din,
    input  wire [15:0]              a_addr,
    // ---- host: requantisation parameters, 3 layers x 16 channels -----------
    input  wire                     p_load,
    input  wire [5:0]               p_addr,
    input  wire signed [BIASW-1:0]  p_bias,
    input  wire [SCW-1:0]           p_scale,
    input  wire [5:0]               p_shift,
    input  wire                     p_relu,
    input  wire                     p_noshift,
    input  wire signed [OW-1:0]     p_sat,
    // ---- run ----------------------------------------------------------------
    input  wire                     run,        // pulse: execute the network
    output wire                     busy,
    output wire                     done,       // pulse: all three layers done
    // ---- readout ------------------------------------------------------------
    input  wire [5:0]               lo_addr,    // classifier logit file, 80 entries
    output wire signed [OW-1:0]     lo_data,
    input  wire [11:0]              ba_addr,    // activation store inspection
    output wire signed [W-1:0]      ba_data,
    output wire [15:0]              ba_debug,
    // ---- counters -----------------------------------------------------------
    output wire [31:0]              cyc_total,
    output wire [15:0]              tiles_done,
    output wire [31:0]              zero_ops,
    output wire [15:0]              tile_cycles,
    output wire [95:0]              layer_cycles,   // one 32 bit counter per layer
    output wire [31:0]              requant_cycles,
    // ---- memory subsystem counters (zero when BANKED = 0) -------------------
    output wire [31:0]              mem_starve,     // mesh waiting for a buffer
    output wire [31:0]              mem_fill,       // cycles with a fill in flight
    output wire [31:0]              mem_overlap,    // fill in flight while mesh busy
    output wire [31:0]              mem_conflicts,  // fetch lanes that collided
    output wire [31:0]              mem_oob,        // reads outside the filled window
    output wire [31:0]              mem_prime,      // start up fill, first tile
    output wire [31:0]              mem_defer,      // waiting on the previous layer
    output wire [15:0]              buf_occupancy,
    // the banked activation store's own counters: a bank conflict and a dropped write
    // are reported, never silent. Both are zero on the register file build.
    output wire [31:0]              act_conflicts,
    output wire [31:0]              act_drops,
    // phase 13A: cycles where two activation lines went out together
    output wire [31:0]              mem_fill2
);
    localparam integer PIX_CONV1 = 8 * MAP * MAP;
    localparam integer PIX_CONV2 = 8 * MAP2 * MAP2;

    // ------------------------------------------------------------ weight store
    reg signed [W-1:0] wbuf [0:WMEM-1];
    always @(posedge clk) if (w_load) wbuf[w_addr] <= w_din;

    // -------------------------------------------------------- sequencer outputs
    wire [N*12-1:0] a_ro, a_wo;
    wire [15:0]     rows, cols, klen, w_base;
    wire [1:0]      layer_id, mode;
    wire [3:0]      class_base;
    wire            t_start, tile_done;
    wire [15:0]     win_base, win_len, w_len;
    wire [15:0]     nxt_win_base, nxt_win_len, nxt_w_base, nxt_w_len;
    wire            nxt_valid, nxt_dep;

    // ------------------------------------------------- banked path declarations
    // Declared here, ahead of every use: Icarus binds names at first mention and
    // will not see a wire declared further down the file.
    wire [N*16-1:0] a_buf_addr, w_buf_addr;
    wire [N*W-1:0]  abuf_data, wbuf_data;
    wire [N-1:0]    abuf_valid, wbuf_valid;
    // shift 0 for the convolutions, whose lanes are one word apart, and shift 3 for
    // the dense layer, whose lanes are sixteen lines apart. Shift 4 would separate the
    // dense lanes too, but its granule of 16 exceeds the 8 lines per bank that sixteen
    // banks of 128 lines give, and granules wider than a bank alias. See bank_buf.v.
    wire [2:0]      a_shift = (mode == 2'd2) ? 3'd3 : 3'd0;
    wire [2:0]      w_shift = 3'd0;

    wire        a_swap_s, w_swap_s, a_prime_s, w_prime_s;
    wire        a_fill_we_s, w_fill_we_s, a_fill_done_s, w_fill_done_s;
    wire [15:0] a_fill_line_s, w_fill_line_s;
    wire        a_fill_we_s2, a_fill_we2_s, a_fast_ok;
    wire [15:0] a_fill_line_s2, dma_a_addr2;
    // The banked activation store registers its wide read, so the data for the line
    // the DMA named arrives one cycle after it named it. The fill strobe, its line
    // index and the done pulse all move a cycle later to meet that data, and nothing
    // else changes. One cycle of fill latency per tile goes out and the run says what
    // came back: 400 images came back at 3,406 cycles a batch, the same count as the
    // register file store, because a fill was already hidden behind the mesh.
    reg         a_fill_we_q, a_fill_done_q, a_fill_we_q2;
    reg  [15:0] a_fill_line_q, a_fill_line_q2;
    always @(posedge clk) begin
        a_fill_we_q   <= (ACTSRAM != 0) ? a_fill_we_s    : 1'b0;
        a_fill_we_q2  <= (ACTSRAM != 0) ? a_fill_we_s2   : 1'b0;
        a_fill_line_q  <= a_fill_line_s;
        a_fill_line_q2 <= a_fill_line_s2;
        a_fill_done_q <= (ACTSRAM != 0) ? a_fill_done_s : 1'b0;
    end
    wire        a_fill_we_buf    = (ACTSRAM != 0) ? a_fill_we_q    : a_fill_we_s;
    wire        a_fill_we_buf2   = (ACTSRAM != 0) ? a_fill_we_q2   : a_fill_we_s2;
    wire [15:0] a_fill_line_buf  = (ACTSRAM != 0) ? a_fill_line_q  : a_fill_line_s;
    wire [15:0] a_fill_line_buf2 = (ACTSRAM != 0) ? a_fill_line_q2 : a_fill_line_s2;
    wire        a_fill_done_buf  = (ACTSRAM != 0) ? a_fill_done_q  : a_fill_done_s;
    wire        a_ready_s, w_ready_s, a_front_s, w_front_s, have_data;
    wire [15:0] a_filled_s, w_filled_s;
    wire [31:0] a_conf_s, w_conf_s, a_oob_s, w_oob_s;
    wire [31:0] c_starve, c_fill, c_overlap, c_prime, c_defer, c_fill2;
    wire        promote, wait_prime, fill_settled;

    layer_seq #(.N(N), .IMG(IMG), .MAP(MAP), .MAP2(MAP2), .CH(CH), .NC(NC)) u_seq (
        .clk(clk), .rst_n(rst_n), .run(run), .tile_done(tile_done),
        .t_start(t_start), .layer_id(layer_id), .rows(rows), .cols(cols), .klen(klen),
        .w_base(w_base), .a_ro(a_ro), .a_wo(a_wo), .class_base(class_base), .mode(mode),
        .busy(busy), .done(done), .tile_count(tiles_done),
        .win_base(win_base), .win_len(win_len), .w_len(w_len),
        .nxt_win_base(nxt_win_base), .nxt_win_len(nxt_win_len),
        .nxt_w_base(nxt_w_base), .nxt_w_len(nxt_w_len),
        .nxt_valid(nxt_valid), .nxt_dep(nxt_dep)
    );

    // ---------------------------------------------------- mesh launch and clocks
    // The sequencer announces a tile; the memory subsystem decides when the mesh
    // may start on it. Unbanked, that is the announcement itself and nothing is
    // ever waited for. Banked, it is the DMA controller saying the operands are
    // in the buffer, and every cycle spent waiting there is counted.
    wire        mesh_start;
    wire        run_start;
    wire        mesh_valid;      // forward declared: the tile live flag reads it

    // a tile is being fetched: set at launch, cleared at the frame end. Declared here
    // because Icarus binds a name at its first mention, and the buffers' counter
    // enable is the first mention in the file.
    reg  tile_live;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)             tile_live <= 1'b0;
        else if (run_start)     tile_live <= 1'b1;
        else if (mesh_valid)    tile_live <= 1'b0;
    end

    wire [15:0] cyc_i;
    wire        mesh_busy, mesh_done;
    // The mesh retires at 2N + klen - 2 whatever the live tile shape is, so the
    // timer must count to the same place or the tile is cut short. This was the
    // second defect found in the old top.
    deep_acc #(.N(N), .PIPE(PIPE)) u_timer (
        .clk(clk), .rst_n(rst_n), .start(run_start),
        .rows(rows), .cols(cols), .klen(klen),
        .cyc(cyc_i), .busy(mesh_busy), .done(mesh_done), .total_len(tile_cycles)
    );

    // ------------------------------------------------------------- tap address
    // Combinational, not registered: the store samples its address on the clock
    // edge, so the address for tap k has to be on the wires during the cycle that
    // ends one before the mesh consumes tap k. Registering it here instead puts
    // the whole fetch one cycle late, which is the mistake this comment marks.
    wire [15:0] tap_issue = run_start ? 16'd0
                          : ((cyc_i + 16'd1 < klen) ? (cyc_i + 16'd1) : (klen - 16'd1));

    // window offset of the tap, per layer geometry
    reg [11:0] tap_off;
    always @(*) begin
        case (mode)
            2'd0:    tap_off = (tap_issue / 3) * IMG + (tap_issue % 3);
            // conv2's tap order is the one the weights were trained in: ky major,
            // then kx, then channel. index = ky*24 + kx*8 + c, not c*9 + ky*3 + kx.
            2'd1:    tap_off = (tap_issue / (3 * CH)) * (MAP * CH)
                               + ((tap_issue % (3 * CH)) / CH) * CH
                               + (tap_issue % CH);
            default: tap_off = tap_issue[11:0];
        endcase
    end

    wire [N*12-1:0] a_raddr;
    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_raddr
            assign a_raddr[i*12 +: 12] = a_ro[i*12 +: 12] + tap_off;
        end
    endgenerate

    wire [N*W-1:0] a_col;                       // registered out of the store
    wire [N-1:0]   a_we;
    wire [N*12-1:0] a_waddr;
    wire [N*W-1:0] a_wdata;

    // The global activation store keeps its eight write ports: the requantiser
    // produces a whole output row per cycle and serialising that would cost eight
    // cycles a row. Its read side is now one wide port used only by the DMA, so
    // the mesh never reads this store directly when BANKED = 1.
    wire [15:0]          dma_a_addr;            // line aligned, LINE words at a time
    wire [N*W-1:0]       dma_a_data;
    wire [N*W-1:0]       dma_a_data2;           // second line, FILL2 only
    wire [N*W-1:0]       act_fetch;
    wire [N*12-1:0]      act_raddr;
    wire                 banked = (BANKED != 0);

    // Inspection taps borrow the store's own port when the datapath is idle. During a
    // run the DMA owns that port, which is the same rule silicon would live under.
    wire act_idle = !busy && !a_load;

    wire [31:0] act_conf, act_drop;
    act_store_any #(.W(W), .AW(12), .DEPTH(AMEM), .LANES(N), .BANKS(BANKS),
                    .ACTSRAM(ACTSRAM)) u_act (
        .clk(clk),
        .h_load(a_load), .h_addr(a_addr[11:0]), .h_data(a_din),
        .we(a_we), .w_addr(a_waddr), .w_data(a_wdata),
        .r_addr(act_raddr), .r_data(act_fetch),
        .d_addr(dma_a_addr[11:0]), .d_ren(a_fill_we_s), .d_data(dma_a_data),
        .d_addr2(dma_a_addr2[11:0]), .d_ren2(a_fill_we_s2), .d_data2(dma_a_data2),
        .ins_sel(act_idle), .ba_addr(ba_addr[11:0]), .ba_data(ba_data),
        .conflicts(act_conf), .drops(act_drop)
    );
    assign act_conflicts = act_conf;
    assign act_drops     = act_drop;

    // ------------------------------------------------------------ weight column
    // One weight row per cycle, registered so it lands with the activation column.
    reg signed [W-1:0] b_row_q [0:N-1];
    integer j;
    always @(posedge clk) begin
        for (j = 0; j < N; j = j + 1)
            b_row_q[j] <= wbuf[w_base + tap_issue * N + j];
    end
    wire [N*W-1:0] b_row;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_brow
            assign b_row[i*W +: W] = banked ? wbuf_data[i*W +: W] : b_row_q[i];
        end
    endgenerate

    // the weight store's wide read side, for the DMA
    wire [15:0]     dma_w_addr;
    reg  [N*W-1:0]  dma_w_q;
    always @(*) begin
        for (j = 0; j < N; j = j + 1)
            dma_w_q[j*W +: W] = wbuf[dma_w_addr + j];
    end
    wire [N*W-1:0] dma_w_data = dma_w_q;

    // ------------------------------------------------- banked streaming path
    // Two banked buffers, two DMA streams, one launch gate. When BANKED = 0 the
    // mesh reads the register file directly and every wire below is tied off, so
    // the two architectures are the same datapath with a different operand source
    // and nothing else can differ between them.
    generate
        if (BANKED != 0) begin : g_banked
            for (i = 0; i < N; i = i + 1) begin : g_baddr
                // window relative: the buffer holds exactly the tile's footprint
                assign a_buf_addr[i*16 +: 16] =
                    {4'b0, a_raddr[i*12 +: 12]} - win_base;
                assign w_buf_addr[i*16 +: 16] = (tap_issue * N) + i[15:0];
            end

            bank_buf_any #(.W(W), .LINE(N), .BANKS(BANKS), .LINES(BUFLINES),
                           .LANES(N), .DBUF(DBUF), .SRAM(SRAM)) u_abuf (
                .clk(clk), .rst_n(rst_n),
                .f_we(a_fill_we_buf), .f_line(a_fill_line_buf), .f_data(dma_a_data),
                .f2_we(a_fill_we_buf2), .f2_line(a_fill_line_buf2), .f2_data(dma_a_data2),
                .f2_ok(a_fast_ok),
                .f_done(a_fill_done_buf),
                .r_en(1'b1), .cnt_en(tile_live), .r_addr(a_buf_addr), .r_data(abuf_data),
                .r_valid(abuf_valid),
                .shift_sel(a_shift), .swap(a_swap_s), .prime(a_prime_s),
                .front(a_front_s), .fill_lines(a_filled_s), .ready(a_ready_s),
                .conflicts(a_conf_s), .oob(a_oob_s), .reads()
            );

            // with weight residency the weight buffer is a single buffer: the block
            // stays put for the whole layer, so there is nothing to ping pong
            bank_buf_any #(.W(W), .LINE(N), .BANKS(BANKS), .LINES(BUFLINES),
                           .LANES(N), .DBUF((WRES != 0) ? 0 : DBUF), .SRAM(SRAM)) u_wbuf (
                .clk(clk), .rst_n(rst_n),
                .f_we(w_fill_we_s), .f_line(w_fill_line_s), .f_data(dma_w_data),
                // the weight stream keeps one line a cycle in phase 13A
                .f2_we(1'b0), .f2_line({16{1'b0}}), .f2_data({N*W{1'b0}}), .f2_ok(),
                .f_done(w_fill_done_s),
                .r_en(1'b1), .cnt_en(tile_live), .r_addr(w_buf_addr), .r_data(wbuf_data),
                .r_valid(wbuf_valid),
                .shift_sel(w_shift), .swap(w_swap_s), .prime(w_prime_s),
                .front(w_front_s), .fill_lines(w_filled_s), .ready(w_ready_s),
                .conflicts(w_conf_s), .oob(w_oob_s), .reads()
            );

            dma_ctrl #(.DBUF(DBUF), .WRES(WRES), .FILL2(FILL2)) u_dma (
                .clk(clk), .rst_n(rst_n), .a_shift(a_shift),
                .seq_start(t_start), .seq_tile_done(tile_done),
                .win_base(win_base), .win_len(win_len), .w_base(w_base), .w_len(w_len),
                .nxt_win_base(nxt_win_base), .nxt_win_len(nxt_win_len),
                .nxt_w_base(nxt_w_base), .nxt_w_len(nxt_w_len),
                .nxt_valid(nxt_valid), .nxt_dep(nxt_dep),
                .have_data(have_data),
                .a_swap(a_swap_s), .w_swap(w_swap_s),
                .a_prime(a_prime_s), .w_prime(w_prime_s),
                .a_fill_we(a_fill_we_s), .w_fill_we(w_fill_we_s),
                .a_fill_line(a_fill_line_s), .w_fill_line(w_fill_line_s),
                .a_fill_we2(a_fill_we_s2), .a_fill_line2(a_fill_line_s2),
                .a_fill_done(a_fill_done_s), .w_fill_done(w_fill_done_s),
                .g_addr(dma_a_addr[15:0]), .gw_addr(dma_w_addr),
                .g_addr2(dma_a_addr2[15:0]), .fill2_cycles(c_fill2),
                .mesh_start(mesh_start),
                .starve_cycles(c_starve), .prime_cycles(c_prime),
                .fill_cycles(c_fill), .overlap_cycles(c_overlap),
                .defer_cycles(c_defer), .mesh_busy(mesh_busy),
                .promote(promote), .fill_settled(fill_settled),
                .wait_prime_o(wait_prime)
            );

            // The launch is combinational from the promotion, not the registered
            // copy, so the mesh starts in the same cycle the sequencer announced the
            // tile, exactly as it does on the register file path. Registering it cost
            // one cycle per tile: 54 cycles over the network, which is most of what
            // separated the two architectures before this.
            assign run_start = mesh_start | promote | (wait_prime && fill_settled);
            assign a_col     = abuf_data;
            assign act_raddr = {N*12{1'b0}};
        end else begin : g_flat
            for (i = 0; i < N; i = i + 1) begin : g_baddr0
                assign a_buf_addr[i*16 +: 16] = 16'd0;
                assign w_buf_addr[i*16 +: 16] = 16'd0;
            end
            assign abuf_data  = {N*W{1'b0}};
            assign wbuf_data  = {N*W{1'b0}};
            assign abuf_valid = {N{1'b0}};
            assign wbuf_valid = {N{1'b0}};
            assign a_ready_s  = 1'b0;
            assign w_ready_s  = 1'b0;
            assign a_filled_s = 16'd0;
            assign w_filled_s = 16'd0;
            assign a_conf_s   = 32'd0;
            assign w_conf_s   = 32'd0;
            assign a_oob_s    = 32'd0;
            assign w_oob_s    = 32'd0;
            assign c_starve   = 32'd0;
            assign c_fill     = 32'd0;
            assign c_overlap  = 32'd0;
            assign c_prime    = 32'd0;
            assign c_defer    = 32'd0;
            assign c_fill2    = 32'd0;
            assign a_swap_s   = 1'b0;
            assign w_swap_s   = 1'b0;
            assign a_prime_s  = 1'b0;
            assign w_prime_s  = 1'b0;
            assign a_fill_line_s = 16'd0;
            assign w_fill_line_s = 16'd0;
            assign a_fill_done_s = 1'b0;
            assign w_fill_done_s = 1'b0;
            assign mesh_start = 1'b0;
            assign promote    = 1'b0;
            assign fill_settled = 1'b0;
            assign wait_prime = 1'b0;
            assign dma_a_addr = 16'd0;
            assign dma_w_addr = 16'd0;
            assign run_start  = t_start;
            assign a_col      = act_fetch;
            assign act_raddr  = a_raddr;
        end
    endgenerate

    assign mem_starve    = c_starve;
    assign mem_fill      = c_fill;
    assign mem_overlap   = c_overlap;
    assign mem_conflicts = a_conf_s + w_conf_s;
    assign mem_oob       = a_oob_s + w_oob_s;
    assign mem_prime     = c_prime;
    assign mem_defer     = c_defer;
    assign buf_occupancy = a_filled_s;
    assign mem_fill2     = c_fill2;

    // --------------------------------------------------------------- the mesh
    wire [N*N*ACCW-1:0] c_flat;
    // The mesh raises out_valid when its own counter reaches the tile latency, and
    // that counter runs on until the next start. With a gap between tiles, as the
    // banked path inserts, the counter walks through the *next* tile's latency and
    // raises out_valid a second time: a tile retires that never ran, and every tile
    // after it is one behind. The tile timer is the authority on when a tile ended,
    // so a frame is only taken when both agree.
    // The mesh raises out_valid when its own counter reaches the tile latency, and
    // that counter runs on until the next start. The banked path leaves a gap of a
    // few tens of cycles between tiles, long enough for the counter to walk through
    // the *next* tile's larger latency and raise out_valid again: a tile retires that
    // never ran and the schedule falls one behind. One frame per start is the fix,
    // and it does not move the accepted edge: the first out_valid after a start is
    // still taken in the same cycle it always was.
    wire                frame_valid = mesh_valid & tile_live;
    wire                in_valid = mesh_busy && (cyc_i < klen) && !run_start;

    // The mesh keeps its shift registers moving through the drain, so anything left
    // on the operand bus after the last tap is still multiplied and accumulated.
    // Outside the tap window the bus has to be zero, which is exactly what the tile
    // testbench does and what the RTL sweep in HARDWARE.md validated.
    wire [N*W-1:0] a_col_m = in_valid ? a_col : {N*W{1'b0}};
    wire [N*W-1:0] b_row_m = in_valid ? b_row : {N*W{1'b0}};

    systolic_array #(.N(N), .W(W), .ACCW(ACCW), .PIPE(PIPE)) u_mesh (
        .clk(clk), .rst_n(rst_n), .start(run_start), .in_valid(in_valid), .klen(klen),
        .a_col(a_col_m), .b_row(b_row_m), .c_flat(c_flat), .out_valid(mesh_valid)
    );

    // ------------------------------------------------------- requant parameters
    reg signed [BIASW-1:0] pq_bias  [0:63];
    reg        [SCW-1:0]   pq_scale [0:63];
    reg        [5:0]       pq_shift [0:63];
    reg                    pq_relu  [0:2];
    reg                    pq_nosh  [0:2];
    reg signed [OW-1:0]    pq_sat   [0:2];
    always @(posedge clk) if (p_load) begin
        pq_bias[p_addr]  <= p_bias;
        pq_scale[p_addr] <= p_scale;
        pq_shift[p_addr] <= p_shift;
        if (p_addr[3:0] == 4'd0) begin
            pq_relu[p_addr[5:4]] <= p_relu;
            pq_nosh[p_addr[5:4]] <= p_noshift;
            pq_sat [p_addr[5:4]] <= p_sat;
        end
    end

    // ----------------------------------------------------------- requant stage
    // Eight lanes wide, one mesh row per cycle, so a tile costs N cycles here.
    reg        rq_run;
    reg [3:0]  rq_row;
    reg [N*N*ACCW-1:0] acc_hold;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rq_run   <= 1'b0;
            rq_row   <= 4'd0;
            acc_hold <= 0;
        end else if (frame_valid) begin
            acc_hold <= c_flat;                 // freeze the frame before it clears
            rq_run   <= 1'b1;
            rq_row   <= 4'd0;
        end else if (rq_run) begin
            rq_row <= rq_row + 4'd1;
            if (rq_row == N - 1) rq_run <= 1'b0;
        end
    end

    wire rq_en = rq_run;
    wire [N*OW-1:0] rq_q;                        // one row of wide results

    generate
        for (i = 0; i < N; i = i + 1) begin : g_rq
            wire [3:0] chan = class_base + i[3:0];
            requant_unit #(.ACCW(ACCW), .W(W), .BIASW(BIASW), .SCW(SCW), .OW(OW)) u_rq (
                .clk(clk), .rst_n(rst_n), .en(rq_en),
                .relu(pq_relu[layer_id]), .no_shift(pq_nosh[layer_id]),
                .acc(acc_hold[(rq_row*N + i)*ACCW +: ACCW]),
                .bias(pq_bias[layer_id*16 + chan]),
                .scale_q(pq_scale[layer_id*16 + chan]),
                .scale_shift(pq_shift[layer_id*16 + chan]),
                .sat(pq_sat[layer_id]), .q(rq_q[i*OW +: OW])
            );
        end
    endgenerate

    // ------------------------------------------------------- write back results
    // The requantiser has a pipeline register, so the values on rq_q belong to the
    // row presented in the previous cycle, not the one rq_row now points at. The
    // write stage therefore carries the row index along with the data. Without it
    // every tile is written back one pixel late, which shows up as pixel p holding
    // pixel p-1 and the first pixel of each tile being zero.
    // Only the row index and the enable are delayed. The data is taken from rq_q
    // directly, because the requant unit's own output register has already delayed
    // it by a cycle: at cycle t the accumulator offered is row rq_row(t) and the
    // result appears on rq_q at t+1. Delaying the data as well would shift the write
    // by two rows; not delaying the index shifts it by one. Both were tried; the
    // pixel-by-pixel diff against the reference is what settled it.
    reg              wr_en;
    reg [3:0]        wr_row;
    reg [1:0]        wr_lay;
    reg [3:0]        wr_cbase;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_en <= 1'b0;
            wr_row <= 4'd0;
            wr_lay <= 2'd0;
            wr_cbase <= 4'd0;
        end else begin
            wr_en    <= rq_en;
            wr_row   <= rq_row;
            wr_lay   <= layer_id;
            wr_cbase <= class_base;
        end
    end

    generate
        for (i = 0; i < N; i = i + 1) begin : g_wr
            assign a_we[i]    = wr_en && (wr_lay != 2'd2) && (i < cols);
            assign a_waddr[i*12 +: 12] = a_wo[wr_row*12 +: 12] + i[11:0];
            assign a_wdata[i*W +: W]   = rq_q[i*OW +: W];
        end
    endgenerate

    reg signed [OW-1:0] logit [0:8*NC-1];
    assign lo_data = logit[lo_addr];
    integer wl;
    always @(posedge clk) begin
        if (wr_en && (wr_lay == 2'd2)) begin
            for (wl = 0; wl < N; wl = wl + 1)
                if (wr_cbase + wl < NC)
                    logit[wr_row*NC + wr_cbase + wl] <= rq_q[wl*OW +: OW];
        end
    end

    // ------------------------------------------------------------- tile handoff
    // The frame is consumed when the last requant row has been written back.
    reg rq_last;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) rq_last <= 1'b0;
        else        rq_last <= rq_en && (rq_row == N - 1);
    end
    assign tile_done = rq_last;

    // ------------------------------------------------------------- cycle count
    reg [31:0] cyc_cnt;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     cyc_cnt <= 32'd0;
        else if (busy)  cyc_cnt <= cyc_cnt + 32'd1;
    end
    assign cyc_total = cyc_cnt;

    // Cycles spent with each layer owning the machine, and cycles spent in the
    // requantisation pipeline. These are measured counters, not estimates: the
    // corrected cycle report is built from them, and they are what shows that the
    // analytical model never charged for requantisation at all.
    reg [31:0] cyc_lay0, cyc_lay1, cyc_lay2, cyc_rq;
    assign layer_cycles   = {cyc_lay2, cyc_lay1, cyc_lay0};
    assign requant_cycles = cyc_rq;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cyc_lay0 <= 32'd0; cyc_lay1 <= 32'd0;
            cyc_lay2 <= 32'd0; cyc_rq   <= 32'd0;
        end else begin
            if (busy) begin
                if (layer_id == 2'd0) cyc_lay0 <= cyc_lay0 + 32'd1;
                if (layer_id == 2'd1) cyc_lay1 <= cyc_lay1 + 32'd1;
                if (layer_id == 2'd2) cyc_lay2 <= cyc_lay2 + 32'd1;
            end
            if (rq_en) cyc_rq <= cyc_rq + 32'd1;
        end
    end

    // multiplies whose activation or weight is zero. This is what a zero gate
    // would suppress, not a cycle saving, and it is labelled that way.
    reg [31:0] zcnt;
    integer zz;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) zcnt <= 32'd0;
        else if (in_valid) begin
            for (zz = 0; zz < N; zz = zz + 1)
                if (a_col[zz*W +: W] == 0 || b_row[zz*W +: W] == 0)
                    zcnt <= zcnt + 32'd1;
        end
    end
    assign zero_ops = zcnt;
endmodule
